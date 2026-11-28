import sqlite3
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.database import Base, ensure_schema_migrations, make_engine
from app.models import (
    Assessment,
    ChatMessage,
    ChatSession,
    ClarificationTicket,
    Finding,
    FindingLink,
    LesionTrack,
    Patient,
    Report,
    Review,
    UserAccount,
)


def _seed_minimal_rows(factory):
    with factory() as db:
        patient = Patient(
            display_name="测试患者",
            patient_code="P-MIG-01",
            birth_year=1970,
            sex="女",
            is_synthetic=True,
        )
        nurse = UserAccount(
            username="nurse_mig",
            password_hash="hash",
            display_name="核对护士",
            role="nurse",
        )
        db.add_all([patient, nurse])
        db.flush()

        report = Report(
            patient_id=patient.id,
            report_code="R-MIG-01",
            title="胸部CT",
            exam_date=date(2026, 11, 16),
            modality="CT",
            institution="测试医院",
            source_text="右肺中叶实性结节4mm",
        )
        db.add(report)
        db.flush()

        finding = Finding(
            report_id=report.id,
            organ="lung",
            location="右肺中叶",
            finding_type="实性结节",
            size_mm=4.0,
        )
        track = LesionTrack(
            patient_id=patient.id,
            label="右肺中叶结节",
            organ="lung",
            location="右肺中叶",
        )
        session = ChatSession(
            patient_id=patient.id,
            user_id=nurse.id,
            role="nurse",
        )
        ticket = ClarificationTicket(
            patient_id=patient.id,
            report_id=report.id,
            ticket_type="knowledge_gap",
            organ="lung",
            question_for_nurse="测试工单",
        )
        db.add_all([finding, track, session, ticket])
        db.flush()

        db.add_all(
            [
                FindingLink(track_id=track.id, finding_id=finding.id),
                Assessment(finding_id=finding.id, summary="待评估"),
                ChatMessage(session_id=session.id, sender="user", content="你好", ticket_id=ticket.id),
            ]
        )
        db.commit()
        return report.id, finding.id, nurse.id, session.id, ticket.id


def test_migration_repairs_broken_migrating_foreign_keys(tmp_path):
    db_path = tmp_path / "corrupted.db"
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    report_id, finding_id, nurse_id, session_id, ticket_id = _seed_minimal_rows(factory)
    engine.dispose()

    # 复现历史缺陷：在未开启 legacy_alter_table 时重命名父表，导致子表外键永久指向 *__migrating
    raw = sqlite3.connect(db_path)
    raw.execute("PRAGMA foreign_keys=OFF")
    for tbl in ("findings", "clarification_tickets"):
        ddl = raw.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone()[0]
        cols = [r[1] for r in raw.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
        col_list = ", ".join(f'"{c}"' for c in cols)
        raw.execute(f'ALTER TABLE "{tbl}" RENAME TO "{tbl}__migrating"')
        raw.execute(ddl)
        raw.execute(f'INSERT INTO "{tbl}" ({col_list}) SELECT {col_list} FROM "{tbl}__migrating"')
        raw.execute(f'DROP TABLE "{tbl}__migrating"')
    raw.commit()
    broken_ddls = [
        r[0]
        for r in raw.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND sql LIKE '%__migrating%'"
        ).fetchall()
    ]
    raw.close()
    assert len(broken_ddls) >= 4

    # 运行迁移修复
    repaired_engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    ensure_schema_migrations(repaired_engine)
    # 再次运行验证幂等性
    ensure_schema_migrations(repaired_engine)

    with repaired_engine.connect() as conn:
        remaining = conn.execute(
            text("SELECT name, sql FROM sqlite_master WHERE sql LIKE '%__migrating%'")
        ).fetchall()
        assert remaining == []
        fk_violations = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
        assert fk_violations == []

    # 验证修复后向 reviews / chat_messages / assessments 写入均正常，且原有数据无损
    repaired_factory = sessionmaker(bind=repaired_engine, expire_on_commit=False)
    with repaired_factory() as db:
        assert db.query(FindingLink).count() == 1
        assert db.query(Assessment).count() == 1
        assert db.query(ChatMessage).count() == 1

        review = Review(
            report_id=report_id,
            finding_id=None,
            reviewer_id=nurse_id,
            action="information_checked",
            note="信息已核实",
            review_status="information_checked",
        )
        db.add(review)
        db.add(ChatMessage(session_id=session_id, sender="assistant", content="已回复", ticket_id=ticket_id))
        db.commit()
        assert review.id is not None

        review_with_finding = Review(
            report_id=report_id,
            finding_id=finding_id,
            reviewer_id=nurse_id,
            action="information_checked",
            note="核实病灶",
            review_status="information_checked",
        )
        db.add(review_with_finding)
        db.commit()
        assert review_with_finding.id is not None

    repaired_engine.dispose()


def test_migration_upgrades_legacy_organ_check_without_breaking_fks(tmp_path):
    db_path = tmp_path / "legacy_organ.db"
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    report_id, _finding_id, nurse_id, _session_id, _ticket_id = _seed_minimal_rows(factory)
    engine.dispose()

    # 将 findings 改为旧版 4 器官 CHECK 约束
    raw = sqlite3.connect(db_path)
    raw.execute("PRAGMA foreign_keys=OFF")
    raw.execute("PRAGMA legacy_alter_table=ON")
    ddl = raw.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='findings'").fetchone()[0]
    legacy_ddl = ddl.replace("length(trim(organ)) > 0", "organ IN ('lung','liver','breast','thyroid')")
    cols = [r[1] for r in raw.execute('PRAGMA table_info("findings")').fetchall()]
    col_list = ", ".join(f'"{c}"' for c in cols)
    raw.execute('CREATE TABLE "findings__legacy_tmp" ' + legacy_ddl[legacy_ddl.index("(") :])
    raw.execute(f'INSERT INTO "findings__legacy_tmp" ({col_list}) SELECT {col_list} FROM "findings"')
    raw.execute('DROP TABLE "findings"')
    raw.execute('ALTER TABLE "findings__legacy_tmp" RENAME TO "findings"')
    raw.commit()
    raw.close()

    upgraded_engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    ensure_schema_migrations(upgraded_engine)

    with upgraded_engine.connect() as conn:
        remaining = conn.execute(
            text("SELECT name, sql FROM sqlite_master WHERE sql LIKE '%__migrating%' OR sql LIKE '%__rebuild%'")
        ).fetchall()
        assert remaining == []
        fk_violations = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
        assert fk_violations == []

    upgraded_factory = sessionmaker(bind=upgraded_engine, expire_on_commit=False)
    with upgraded_factory() as db:
        # 解除 4 器官限制后可写入 gallbladder 等任意非空器官，且 reviews 写入不报错
        new_finding = Finding(
            report_id=report_id,
            organ="gallbladder",
            location="胆囊",
            finding_type="多发小结石",
            size_mm=3.5,
        )
        db.add(new_finding)
        db.flush()
        db.add(
            Review(
                report_id=report_id,
                finding_id=new_finding.id,
                reviewer_id=nurse_id,
                action="information_checked",
                note="新器官核实",
                review_status="information_checked",
            )
        )
        db.commit()

    upgraded_engine.dispose()
