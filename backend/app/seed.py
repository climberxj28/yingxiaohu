import json
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Assessment, FamilyAuthorization, Finding, FindingLink, FollowUpTask, LesionTrack, Patient, Report, Review, UserAccount


def seed_demo(db: Session) -> bool:
    """幂等初始化，不删除、不覆盖任何已有患者或审核记录。"""
    if db.scalar(select(Patient).where(Patient.patient_code == "DEMO-001")):
        return False
    data = json.loads((Path(__file__).resolve().parents[2] / "sample_data" / "patient_demo.json").read_text(encoding="utf-8"))
    patient = Patient(**data["patient"])
    db.add(patient)
    db.flush()
    accounts = [UserAccount(display_name="林安宁（演示）", role="patient", patient_id=patient.id), UserAccount(display_name="林小禾（虚构子女）", role="family"), UserAccount(display_name="演示护士", role="nurse")]
    db.add_all(accounts)
    db.flush()
    track = LesionTrack(patient_id=patient.id, label="肺部观察记录 A", organ="lung", location="右肺上叶尖段", source_text="合成样本预设为同一位置；未经真实匹配算法或人工确认。", evidence={"dataset": "synthetic-v1", "prelinked": True}, review_status="pending")
    db.add(track)
    db.flush()
    first_report = None
    for item in data["reports"]:
        report = Report(patient_id=patient.id, report_code=item["report_code"], title="胸部 CT 检查报告", exam_date=date.fromisoformat(item["exam_date"]), modality="CT", institution="虚构健康管理中心", source_text=item["source_text"], evidence={"dataset": "synthetic-v1", "file": "sample_data/patient_demo.json"})
        db.add(report)
        db.flush()
        first_report = first_report or report
        quote = f"右肺上叶尖段见一结节，直径约{item['size_mm']}mm"
        finding = Finding(report_id=report.id, organ="lung", location="右肺上叶尖段", finding_type="结节（合成文字描述）", size_mm=item["size_mm"], source_text=quote, evidence={"report_code": report.report_code, "quote": quote, "page": 1, "source_kind": "synthetic_text", "extraction": "manual_seed"})
        db.add(finding)
        db.flush()
        db.add(FindingLink(track_id=track.id, finding_id=finding.id, source_text="样本预设同一位置", evidence={"basis": "synthetic_prelinked", "clinical_identity_confirmed": False}))
        db.add(Assessment(finding_id=finding.id, source_text=quote, evidence={"assessment_executed": False}, review_status="unreviewed"))
    db.add(Review(report_id=first_report.id, reviewer_id=accounts[2].id, action="queued", note="合成数据已进入信息核对队列，尚未完成审核。", source_text="初始化流程演示", evidence={"seed": True}))
    db.add(FamilyAuthorization(patient_id=patient.id, grantee_id=accounts[1].id, relation="子女", scopes=["reports:read", "timeline:read", "tasks:read"], status="demo_only"))
    db.add(FollowUpTask(patient_id=patient.id, title="复查安排 · 等待人工确认", description="演示占位任务。复查项目与时间须在医学规则审核和人工确认后制定；当前未安排复查。", evidence={"synthetic": True, "clinical_schedule_created": False}, source_text="第一阶段流程占位"))
    db.commit()
    return True


if __name__ == "__main__":
    from .database import Base, SessionLocal, engine
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        print("Synthetic demo initialized." if seed_demo(session) else "Demo exists; nothing overwritten.")
