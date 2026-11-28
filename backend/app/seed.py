import json
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import hash_password
from .services.retrieval_service import maybe_compute_embedding
from .models import (
    Assessment,
    FamilyAuthorization,
    Finding,
    FindingLink,
    FollowUpTask,
    KnowledgeEntry,
    LesionTrack,
    MemoryLink,
    Patient,
    Report,
    Review,
    UserAccount,
)


def seed_default_nurse(db: Session) -> bool:
    """确保空白库至少有一个可用的内置护士工作台账号（不自动创建虚拟演示患者）。"""
    if db.scalar(select(UserAccount).where(UserAccount.role == "nurse").limit(1)):
        return False
    db.add(
        UserAccount(
            username="nurse_demo",
            password_hash=hash_password("123456"),
            display_name="值班护士",
            role="nurse",
        )
    )
    db.commit()
    return True


def seed_knowledge(db: Session) -> int:
    """幂等初始化 L3 首批已核准医学科普与护理 SOP 知识卡片，并建立显式规则关联边。"""
    seed_path = Path(__file__).resolve().parent / "seed_knowledge.json"
    if not seed_path.is_file():
        return 0
    items = json.loads(seed_path.read_text(encoding="utf-8"))
    nurse = db.scalar(select(UserAccount).where(UserAccount.role == "nurse").order_by(UserAccount.id))
    existing_codes = set(db.scalars(select(KnowledgeEntry.code).where(KnowledgeEntry.code.is_not(None))).all())
    added = 0
    for item in items:
        if item["code"] in existing_codes:
            continue
        patterns = item.get("question_patterns", [])
        emb = maybe_compute_embedding(f"{item['title']} {' '.join(patterns)} {item['content']}")
        entry = KnowledgeEntry(
            code=item["code"],
            category=item["category"],
            organ=item["organ"],
            title=item["title"],
            question_patterns=patterns,
            tags=item.get("tags", []),
            content=item["content"],
            boundaries=item.get("boundaries", "科普说明不代替临床医生诊断。"),
            related_rule_ids=item.get("related_rule_ids", []),
            status="approved",
            source_type="seed_curated",
            approved_by_id=nurse.id if nurse is not None else None,
            version=1,
            embedding=emb,
        )
        db.add(entry)
        db.flush()
        for rule_id in entry.related_rule_ids:
            db.add(
                MemoryLink(
                    patient_id=None,
                    source_type="knowledge_entry",
                    source_id=str(entry.id),
                    relation="linked_rule",
                    target_type="medical_rule",
                    target_id=str(rule_id),
                    evidence={"code": entry.code, "title": entry.title},
                )
            )
        added += 1
    if added:
        db.commit()
    return added


def seed_demo(db: Session) -> bool:
    """幂等初始化，不删除、不覆盖任何已有患者或审核记录；L3 知识库默认保持为空以支持从 L4 自学习演进。"""
    if db.scalar(select(Patient).where(Patient.patient_code == "DEMO-001")):
        return False
    data = json.loads((Path(__file__).resolve().parents[2] / "sample_data" / "patient_demo.json").read_text(encoding="utf-8"))
    patient = Patient(**data["patient"])
    db.add(patient)
    db.flush()
    demo_pw = hash_password("123456")
    accounts = [
        UserAccount(username="patient_lin", password_hash=demo_pw, display_name="林安宁", role="patient", patient_id=patient.id),
        UserAccount(username="family_lin", password_hash=demo_pw, display_name="林小禾", role="family"),
        UserAccount(username="nurse_demo", password_hash=demo_pw, display_name="演示护士", role="nurse"),
    ]
    db.add_all(accounts)
    db.flush()
    track = LesionTrack(patient_id=patient.id, label="肺部观察记录 A", organ="lung", location="右肺上叶尖段", source_text="演示样本预设为同一位置；未经真实匹配算法或人工确认。", evidence={"dataset": "demo-v1", "prelinked": True}, review_status="pending")
    db.add(track)
    db.flush()
    first_report = None
    for item in data["reports"]:
        report = Report(patient_id=patient.id, uploaded_by_id=accounts[0].id, report_code=item["report_code"], title="胸部 CT 检查报告", exam_date=date.fromisoformat(item["exam_date"]), modality="CT", institution="演示健康管理中心", source_text=item["source_text"], evidence={"dataset": "demo-v1", "file": "sample_data/patient_demo.json"})
        db.add(report)
        db.flush()
        first_report = first_report or report
        quote = f"右肺上叶尖段见一结节，直径约{item['size_mm']}mm"
        finding = Finding(report_id=report.id, organ="lung", location="右肺上叶尖段", finding_type="结节", size_mm=item["size_mm"], source_text=quote, evidence={"report_code": report.report_code, "quote": quote, "page": 1, "source_kind": "demo_seed", "extraction": "manual_seed"})
        db.add(finding)
        db.flush()
        db.add(FindingLink(track_id=track.id, finding_id=finding.id, source_text="样本预设同一位置", evidence={"basis": "synthetic_prelinked", "clinical_identity_confirmed": False}))
        db.add(Assessment(finding_id=finding.id, source_text=quote, evidence={"assessment_executed": False}, review_status="unreviewed"))
    db.add(Review(report_id=first_report.id, reviewer_id=accounts[2].id, action="queued", note="初始演示报告已进入信息核对队列，等待护士审核。", source_text="初始化流程演示", evidence={"seed": True}))
    db.add(FamilyAuthorization(patient_id=patient.id, grantee_id=accounts[1].id, relation="子女", scopes=["reports:read", "timeline:read", "tasks:read"], status="active", granted_at=datetime.now(timezone.utc)))
    db.add(FollowUpTask(patient_id=patient.id, title="复查安排 · 等待人工确认", description="演示占位任务。复查项目与时间须在医学规则审核和人工确认后制定；当前未安排复查。", evidence={"demo": True, "clinical_schedule_created": False}, source_text="第一阶段流程占位"))
    db.commit()
    return True


if __name__ == "__main__":
    from .database import Base, SessionLocal, engine
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        print("Synthetic demo initialized." if seed_demo(session) else "Demo exists; nothing overwritten.")
