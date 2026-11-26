"""仅合成报告的人工作业和保守关联候选；与未启用的AI/医学服务分离。"""
import re
import unicodedata

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..models import Finding, FindingLink, LesionTrack, Patient, Report, Review, UserAccount
from ..schemas import AssociationCreate, ManualReportCreate

MATCHER_VERSION = "text-exact-candidate-v1"
NOTICE = "仅为合成报告的信息关联候选；需先核对报告再人工确认，不代表医学判断。仅支持按晚于轨迹最新检查日期追加。"


def synthetic_patient(db: Session, patient_id: int) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(404, "未找到患者")
    if not patient.is_synthetic:
        raise HTTPException(403, "此接口仅支持合成演示数据")
    return patient


def demo_reviewer(db: Session) -> UserAccount:
    reviewer = db.scalar(select(UserAccount).where(UserAccount.role == "nurse").order_by(UserAccount.id))
    if reviewer is None:
        raise HTTPException(409, "缺少演示护士账户，请初始化演示数据")
    return reviewer


def create_manual_report(db: Session, patient_id: int, payload: ManualReportCreate) -> Report:
    synthetic_patient(db, patient_id)
    if db.scalar(select(Report.id).where(Report.report_code == payload.report_code)) is not None:
        raise HTTPException(409, "报告编号已存在；未覆盖原报告")
    reviewer = demo_reviewer(db)
    is_ocr = payload.entry_method == "ocr_assisted" and payload.ocr_metadata is not None
    ocr_meta = payload.ocr_metadata
    parser_version = ocr_meta.parser_version if is_ocr and ocr_meta else "manual-entry-v1"
    report_evidence = {
        "dataset": "synthetic",
        "source_kind": ocr_meta.source_kind if is_ocr and ocr_meta else "synthetic_manual_text",
        "entry_method": "ocr_assisted" if is_ocr else "manual_entry",
        "ocr_executed": is_ocr,
        "llm_executed": bool(ocr_meta.llm_executed) if is_ocr and ocr_meta else False,
        "medical_assessment_executed": False,
    }
    if is_ocr and ocr_meta:
        report_evidence.update(
            {
                "ocr_engine": ocr_meta.ocr_engine,
                "ocr_filename": ocr_meta.filename,
                "ocr_min_confidence": ocr_meta.min_confidence,
                "ocr_page_count": ocr_meta.page_count,
            }
        )
    report = Report(
        patient_id=patient_id,
        report_code=payload.report_code,
        title=payload.title,
        exam_date=payload.exam_date,
        modality=payload.modality,
        institution=payload.institution,
        parser_version=parser_version,
        source_text=payload.source_text,
        review_status="pending",
        evidence=report_evidence,
    )
    db.add(report)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "报告编号冲突，未保存或覆盖任何报告")
    for item in payload.findings:
        db.add(Finding(report_id=report.id, organ=item.organ, location=item.location,
                       finding_type=item.finding_type, size_mm=item.size_mm, source_text=item.source_text,
                       review_status="pending", evidence={"report_code":payload.report_code,
                           "quote":item.source_text,"locator":item.evidence_locator,
                           "source_kind":ocr_meta.source_kind if is_ocr and ocr_meta else "synthetic_manual_text",
                           "extraction":"ocr_assisted_human_verified" if is_ocr else "manual_entry",
                           "measurement_kind":item.measurement_kind,"source_unit":item.source_unit,
                           "measurement_value_mm":item.size_mm,"verification_status":"pending"}))
    intake_note = (
        "合成报告经本地 OCR 扫描与人工核对转录后已保存，原文及病灶信息等待独立核对。"
        if is_ocr
        else "合成报告人工转录已保存，原文及病灶信息等待独立核对。"
    )
    db.add(Review(report_id=report.id, reviewer_id=reviewer.id, action="manual_entered",
                  note=intake_note,
                  source_text=payload.source_text, review_status="pending",
                  evidence={"scope":"report_intake_only","synthetic":True,"medical_approval":False,"ocr_assisted":is_ocr}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "报告编号冲突，未保存或覆盖任何报告")
    db.refresh(report)
    return report


def normalized(value: str) -> str:
    # 不做位置包含/近似匹配；避免把“上叶”与“上叶尖段”或左右侧合并。
    return re.sub(r"[\s，,。.;；:：]+", "", unicodedata.normalize("NFKC", value)).casefold()


def finding_kind(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    # 仅去除已有样本的合成标签，不去除医学描述、密度或类型词。
    value = value.removesuffix("(合成文字描述)")
    return normalized(value)


def association_candidates(db: Session, patient_id: int) -> list[dict]:
    synthetic_patient(db, patient_id)
    observations = db.scalars(select(Finding).join(Report).where(Report.patient_id == patient_id)
                              .options(selectinload(Finding.report))
                              .order_by(Finding.report_id, Finding.id)).all()
    linked_ids = set(db.scalars(select(FindingLink.finding_id)))
    tracks = db.scalars(select(LesionTrack).where(LesionTrack.patient_id == patient_id)
                        .options(selectinload(LesionTrack.links).selectinload(FindingLink.finding)
                                 .selectinload(Finding.report)).order_by(LesionTrack.id)).all()
    items = []
    for finding in observations:
        if finding.id in linked_ids:
            continue
        report = finding.report
        for track in tracks:
            if track.organ != finding.organ or normalized(track.location) != normalized(finding.location):
                continue
            linked = [link.finding for link in track.links]
            # 破损/跨患者/跨器官轨迹不参与，不能用其中部分“正常”点掩盖污染。
            if not linked or any(point.report.patient_id != patient_id or point.organ != track.organ
                                 or normalized(point.location) != normalized(track.location) for point in linked):
                continue
            if len({point.report_id for point in linked}) != len(linked):
                continue
            if any(point.report_id == report.id for point in linked):
                continue
            reference = max(linked, key=lambda point: (point.report.exam_date, point.id))
            if report.exam_date <= reference.report.exam_date:
                continue
            if finding_kind(finding.finding_type) != finding_kind(reference.finding_type):
                continue
            if report.modality != reference.report.modality:
                continue
            items.append({"finding_id":finding.id,"report_id":report.id,"report_code":report.report_code,
                          "exam_date":report.exam_date.isoformat(),"organ":finding.organ,
                          "location":finding.location,"finding_type":finding.finding_type,"size_mm":finding.size_mm,
                          "track_id":track.id,"track_label":track.label,"reference_finding_id":reference.id,
                          "reference_exam_date":reference.report.exam_date.isoformat(),
                          "reference_size_mm":reference.size_mm,
                          "reasons":["同一合成患者", "器官、规范化位置及观察类型一致", "检查模态一致", "检查日期晚于轨迹最新记录"],
                          "requires_information_check":report.review_status != "information_checked"})
    return items


def confirm_association(db: Session, finding_id: int, payload: AssociationCreate) -> dict:
    # SQLite写事务先串行化检查与插入，避免两个请求将同报告多个观察并入同一轨迹。
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    finding = db.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(404, "未找到病灶观察")
    report = finding.report
    synthetic_patient(db, report.patient_id)
    if db.scalar(select(FindingLink.id).where(FindingLink.finding_id == finding_id)) is not None:
        raise HTTPException(409, "该观察已有轨迹关联，不能重复关联或重定向")
    track = db.get(LesionTrack, payload.track_id)
    if track is None:
        raise HTTPException(404, "未找到目标轨迹")
    if track.patient_id != report.patient_id:
        raise HTTPException(422, "禁止跨患者关联")
    if report.review_status != "information_checked":
        raise HTTPException(409, "请先完成报告信息核对，再确认关联")
    if db.scalar(select(FindingLink.id).join(Finding).where(
        FindingLink.track_id == track.id, Finding.report_id == report.id)) is not None:
        raise HTTPException(409, "同一报告已有观察属于此轨迹，请人工核对病灶归属")
    candidate = next((item for item in association_candidates(db, report.patient_id)
                      if item["finding_id"] == finding_id and item["track_id"] == track.id), None)
    if candidate is None:
        raise HTTPException(422, "该观察不符合当前保守候选条件；请核对日期、位置、类型、模态及轨迹信息")
    reviewer = demo_reviewer(db)
    evidence = {"scope":"association_information_only","synthetic":True,"medical_approval":False,
                "basis":"human_confirmed_text_candidate","matcher_version":MATCHER_VERSION,
                "reference_finding_id":candidate["reference_finding_id"],
                "reference_exam_date":candidate["reference_exam_date"],"reasons":candidate["reasons"],
                "reviewer_id":reviewer.id,"note":payload.note}
    link = FindingLink(track_id=track.id, finding_id=finding.id, match_method="manual_confirmed_candidate",
                       matcher_version=MATCHER_VERSION, source_text=finding.source_text,
                       evidence=evidence, review_status="association_confirmed")
    record = Review(report_id=report.id,finding_id=finding.id,reviewer_id=reviewer.id,
                    action="association_confirmed",note=payload.note,source_text=finding.source_text,
                    evidence={**evidence,"track_id":track.id},review_status="association_confirmed")
    db.add_all([link,record])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "关联发生并发冲突，未覆盖已有记录，请刷新后核对")
    db.refresh(link)
    db.refresh(record)
    return {"finding_id":finding.id,"track_id":track.id,"link_id":link.id,"review_id":record.id,
            "review_status":"association_confirmed",
            "notice":"合成报告关联信息已人工确认；报告原文、医学规则和随访安排均未因此获批。"}
