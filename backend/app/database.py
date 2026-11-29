import os
import re
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DATA_DIR.mkdir(exist_ok=True)
DATABASE_URL = os.getenv("YXH_DATABASE_URL", f"sqlite:///{(DATA_DIR / 'yingxiaohu.db').as_posix()}")


def make_engine(url: str):
    db_engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    if url.startswith("sqlite"):
        @event.listens_for(db_engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=15000")
    return db_engine


LEGACY_ORGAN_CHECK_RE = re.compile(
    r"organ\s+IN\s*\(\s*'lung'\s*,\s*'liver'\s*,\s*'breast'\s*,\s*'thyroid'(?:\s*,\s*'general')?\s*\)"
)
BROKEN_MIGRATING_FK_RE = re.compile(r'REFERENCES\s+"?([A-Za-z0-9_]+)__migrating"?')


def _rebuild_sqlite_table(cur, tbl: str, new_ddl: str) -> None:
    """按 SQLite 官方安全流程重建单表（建新表→导数据→删旧表→改名），避免改写其他表外键。"""
    tmp_tbl = f"{tbl}__rebuild"
    create_tmp_ddl = re.sub(
        rf'^(\s*CREATE\s+TABLE\s+)(?:"?{re.escape(tbl)}"?)',
        rf'\1"{tmp_tbl}"',
        new_ddl,
        count=1,
        flags=re.IGNORECASE,
    )
    if create_tmp_ddl == new_ddl:
        raise RuntimeError(f"无法解析待重建表 {tbl} 的建表语句")

    cols = [r[1] for r in cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
    col_list = ", ".join(f'"{c}"' for c in cols)
    indexes = [
        r[0]
        for r in cur.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (tbl,),
        ).fetchall()
    ]
    cur.execute(f'DROP TABLE IF EXISTS "{tmp_tbl}"')
    cur.execute(create_tmp_ddl)
    cur.execute(f'INSERT INTO "{tmp_tbl}" ({col_list}) SELECT {col_list} FROM "{tbl}"')
    cur.execute(f'DROP TABLE "{tbl}"')
    cur.execute(f'ALTER TABLE "{tmp_tbl}" RENAME TO "{tbl}"')
    for idx_sql in indexes:
        cur.execute(idx_sql)


def ensure_schema_migrations(db_engine) -> None:
    """幂等升级既有 SQLite 库：补齐复查快照新列，安全解除旧版 4 器官 CHECK 约束，并修复历史误改写的外键引用。"""
    if db_engine.dialect.name != "sqlite":
        return

    need_rebuild: list[tuple[str, str]] = []
    with db_engine.begin() as conn:
        # 1. followup_assessment_snapshots 增量补列
        snap_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(followup_assessment_snapshots)")).fetchall()
        }
        if snap_cols:
            if "recommended_interval" not in snap_cols:
                conn.execute(
                    text("ALTER TABLE followup_assessment_snapshots ADD COLUMN recommended_interval VARCHAR(160) DEFAULT ''")
                )
            if "retrieval_mode" not in snap_cols:
                conn.execute(
                    text("ALTER TABLE followup_assessment_snapshots ADD COLUMN retrieval_mode VARCHAR(60) DEFAULT 'embedding_hybrid'")
                )
            if "color_level" not in snap_cols:
                conn.execute(
                    text("ALTER TABLE followup_assessment_snapshots ADD COLUMN color_level VARCHAR(20) DEFAULT 'unclassified'")
                )

        # 2. 检查旧版 4 器官 CHECK 约束，以及历史上因 RENAME 误改写指向 *__migrating 的外键引用
        all_tables = conn.execute(
            text("SELECT name, sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL")
        ).fetchall()
        for tbl, ddl in all_tables:
            new_ddl = ddl
            if LEGACY_ORGAN_CHECK_RE.search(new_ddl):
                new_ddl = LEGACY_ORGAN_CHECK_RE.sub("length(trim(organ)) > 0", new_ddl)
            if BROKEN_MIGRATING_FK_RE.search(new_ddl):
                new_ddl = BROKEN_MIGRATING_FK_RE.sub(r"REFERENCES \1", new_ddl)
            if new_ddl != ddl:
                need_rebuild.append((tbl, new_ddl))

    if need_rebuild:
        # PRAGMA foreign_keys=OFF 必须在事务外执行才会生效；配合 legacy_alter_table=ON 杜绝外键目标被改写。
        raw_conn = db_engine.raw_connection()
        driver_conn = getattr(raw_conn, "driver_connection", None) or raw_conn.connection
        orig_isolation = driver_conn.isolation_level
        try:
            if raw_conn.in_transaction:
                raw_conn.rollback()
            driver_conn.isolation_level = None
            cur = raw_conn.cursor()
            cur.execute("PRAGMA foreign_keys=OFF")
            cur.execute("PRAGMA legacy_alter_table=ON")
            cur.execute("BEGIN")
            try:
                for tbl, new_ddl in need_rebuild:
                    _rebuild_sqlite_table(cur, tbl, new_ddl)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            finally:
                cur.execute("PRAGMA legacy_alter_table=OFF")
                cur.execute("PRAGMA foreign_keys=ON")
        finally:
            driver_conn.isolation_level = orig_isolation
            raw_conn.close()

    from .examination_migration import migrate_examinations
    migrate_examinations(db_engine)


engine = make_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    with SessionLocal() as session:
        yield session
