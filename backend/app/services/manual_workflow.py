"""报告上传、护士审核修正、保守关联候选与新建观察轨迹服务。"""
import re
import secrets
import unicodedata

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..models import Finding, FindingLink, LesionTrack, Patient, Report, Review, UserAccount
from ..organs import ORGAN_LABELS
from ..followup_scope import is_target_finding, SCOPE_VERSION
from ..schemas import AssociationCreate, FindingUpdate, ManualReportCreate, TrackCreate

MATCHER_VERSION = "text-exact-candidate-v1"
NOTICE = "以下为跨年信息关联候选及未归轨观察；需先由护士完成报告信息核对，再人工确认关联或新建观察轨迹，不代表医学诊断。"


def require_patient_record(db: Session, patient_id: int) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(404, "未找到患者")
    return patient


def create_manual_report(
    db: Session,
    patient_id: int,
    payload: ManualReportCreate,
    submitter: UserAccount,
    *, commit: bool = True,
) -> Report:
    require_patient_record(db, patient_id)
    report_code = payload.report_code or f"RPT-{payload.exam_date.strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    if db.scalar(select(Report.id).where(Report.report_code == report_code)) is not None:
        raise HTTPException(409, "报告编号已存在；未覆盖原报告")

    is_ocr = payload.entry_method == "ocr_assisted" and payload.ocr_metadata is not None
    ocr_meta = payload.ocr_metadata
    parser_version = ocr_meta.parser_version if is_ocr and ocr_meta else "manual-entry-v1"
    report_evidence = {
        "dataset": payload.dataset,
        "scope_version": SCOPE_VERSION,
        "excluded_finding_count": sum(not is_target_finding(item) for item in payload.findings),
        "source_kind": ocr_meta.source_kind if is_ocr and ocr_meta else "patient_manual_text",
        "entry_method": "ocr_assisted" if is_ocr else "manual_entry",
        "ocr_executed": is_ocr,
        "llm_executed": bool(ocr_meta.llm_executed) if is_ocr and ocr_meta else False,
        "medical_assessment_executed": False,
        "submitted_by_role": submitter.role,
    }
    if is_ocr and ocr_meta:
        report_evidence.update(
            {
                "ocr_engine": ocr_meta.ocr_engine,
                "ocr_filename": ocr_meta.filename,
                "ocr_min_confidence": ocr_meta.min_confidence,
                "ocr_page_count": ocr_meta.page_count,
                "figures": [fig.model_dump() for fig in ocr_meta.figures],
            }
        )
        if ocr_meta.original_file is not None:
            report_evidence["original_file"] = ocr_meta.original_file.model_dump()

    report = Report(
        patient_id=patient_id,
        uploaded_by_id=submitter.id,
        report_code=report_code,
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
        if not is_target_finding(item):
            continue
        db.add(
            Finding(
                report_id=report.id,
                organ=item.organ,
                location=item.location,
                finding_type=item.finding_type,
                size_mm=item.size_mm,
                source_text=item.source_text,
                review_status="pending",
                evidence={
                    "report_code": report_code,
                    "quote": item.source_text,
                    "locator": item.evidence_locator,
                    "source_kind": ocr_meta.source_kind if is_ocr and ocr_meta else "patient_manual_text",
                    "extraction": "ocr_assisted_human_verified" if is_ocr else "manual_entry",
                    "measurement_kind": item.measurement_kind,
                    "source_unit": item.source_unit,
                    "measurement_value_mm": item.size_mm,
                    "verification_status": "pending",
                },
            )
        )

    action = "patient_submitted" if submitter.role == "patient" else "manual_entered"
    intake_note = (
        "患者已通过 OCR 扫描上传报告，等待护士核对原文与病灶字段。"
        if submitter.role == "patient" and is_ocr
        else "患者已上传文字报告，等待护士核对原文与病灶字段。"
        if submitter.role == "patient"
        else "报告经 OCR 扫描与人工核对录入，等待独立信息核对。"
        if is_ocr
        else "报告已录入，等待独立信息核对。"
    )
    db.add(
        Review(
            report_id=report.id,
            reviewer_id=submitter.id,
            action=action,
            note=intake_note,
            source_text=payload.source_text,
            review_status="pending",
            evidence={
                "scope": "report_intake_only",
                "medical_approval": False,
                "ocr_assisted": is_ocr,
                "submitted_by_role": submitter.role,
            },
        )
    )
    try:
        if commit:db.commit()
        else:db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "报告编号冲突，未保存或覆盖任何报告")

    return db.scalar(
        select(Report)
        .where(Report.id == report.id)
        .options(
            selectinload(Report.patient),
            selectinload(Report.findings).selectinload(Finding.assessments),
            selectinload(Report.reviews).selectinload(Review.reviewer),
        )
    )  # type: ignore[return-value]


def update_finding_by_nurse(
    db: Session,
    finding_id: int,
    payload: FindingUpdate,
    nurse: UserAccount,
) -> Finding:
    finding = db.scalar(
        select(Finding)
        .where(Finding.id == finding_id)
        .options(selectinload(Finding.report), selectinload(Finding.assessments))
    )
    if finding is None:
        raise HTTPException(404, "未找到病灶观察")
    report = finding.report
    if payload.source_text not in report.source_text:
        raise HTTPException(422, "修正后的病灶引文必须逐字出现在报告原文中")

    before = {
        "organ": finding.organ,
        "location": finding.location,
        "finding_type": finding.finding_type,
        "size_mm": finding.size_mm,
        "source_text": finding.source_text,
    }
    finding.organ = payload.organ
    finding.location = payload.location
    finding.finding_type = payload.finding_type
    finding.size_mm = payload.size_mm
    finding.source_text = payload.source_text
    finding.evidence = {
        **(finding.evidence or {}),
        "quote": payload.source_text,
        "measurement_value_mm": payload.size_mm,
        "corrected_by_nurse_id": nurse.id,
    }
    db.add(
        Review(
            report_id=report.id,
            finding_id=finding.id,
            reviewer_id=nurse.id,
            action="finding_corrected",
            note=payload.note,
            source_text=payload.source_text,
            review_status=report.review_status,
            evidence={
                "scope": "finding_correction",
                "medical_approval": False,
                "before": before,
                "after": {
                    "organ": finding.organ,
                    "location": finding.location,
                    "finding_type": finding.finding_type,
                    "size_mm": finding.size_mm,
                    "source_text": finding.source_text,
                },
            },
        )
    )
    db.commit()
    db.refresh(finding)
    return finding


def normalized(value: str) -> str:
    # 不做位置包含/近似匹配；避免把“上叶”与“上叶尖段”或左右侧合并。
    return re.sub(r"[\s，,。.;；:：]+", "", unicodedata.normalize("NFKC", value)).casefold()


def finding_kind(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = value.removesuffix("(合成文字描述)")
    return normalized(value)


def association_candidates(db: Session, patient_id: int) -> tuple[list[dict], list[dict]]:
    require_patient_record(db, patient_id)
    observations = db.scalars(
        select(Finding)
        .join(Report)
        .where(Report.patient_id == patient_id)
        .options(selectinload(Finding.report))
        .order_by(Finding.report_id, Finding.id)
    ).all()
    linked_ids = set(db.scalars(select(FindingLink.finding_id)))
    tracks = db.scalars(
        select(LesionTrack)
        .where(LesionTrack.patient_id == patient_id)
        .options(selectinload(LesionTrack.links).selectinload(FindingLink.finding).selectinload(Finding.report))
        .order_by(LesionTrack.id)
    ).all()

    items: list[dict] = []
    unlinked: list[dict] = []
    for finding in observations:
        if not is_target_finding(finding) or finding.id in linked_ids:
            continue
        report = finding.report
        matched_any = False
        for track in tracks:
            if track.organ != finding.organ or normalized(track.location) != normalized(finding.location):
                continue
            linked = [link.finding for link in track.links]
            if not linked or any(
                point.report.patient_id != patient_id
                or point.organ != track.organ
                or normalized(point.location) != normalized(track.location)
                for point in linked
            ):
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
            matched_any = True
            items.append(
                {
                    "finding_id": finding.id,
                    "report_id": report.id,
                    "report_code": report.report_code,
                    "exam_date": report.exam_date.isoformat(),
                    "organ": finding.organ,
                    "location": finding.location,
                    "finding_type": finding.finding_type,
                    "size_mm": finding.size_mm,
                    "track_id": track.id,
                    "track_label": track.label,
                    "reference_finding_id": reference.id,
                    "reference_exam_date": reference.report.exam_date.isoformat(),
                    "reference_size_mm": reference.size_mm,
                    "reasons": ["同一患者", "器官、规范化位置及观察类型一致", "检查模态一致", "检查日期晚于轨迹最新记录"],
                    "requires_information_check": report.review_status != "information_checked",
                }
            )
        unlinked.append(
            {
                "finding_id": finding.id,
                "report_id": report.id,
                "report_code": report.report_code,
                "exam_date": report.exam_date.isoformat(),
                "modality": report.modality,
                "organ": finding.organ,
                "location": finding.location,
                "finding_type": finding.finding_type,
                "size_mm": finding.size_mm,
                "has_candidate_track": matched_any,
                "requires_information_check": report.review_status != "information_checked",
            }
        )
    return items, unlinked


def confirm_association(
    db: Session,
    finding_id: int,
    payload: AssociationCreate,
    nurse: UserAccount,
) -> dict:
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    finding = db.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(404, "未找到病灶观察")
    report = finding.report
    require_patient_record(db, report.patient_id)
    if db.scalar(select(FindingLink.id).where(FindingLink.finding_id == finding_id)) is not None:
        raise HTTPException(409, "该观察已有轨迹关联，不能重复关联或重定向")
    track = db.get(LesionTrack, payload.track_id)
    if track is None:
        raise HTTPException(404, "未找到目标轨迹")
    if track.patient_id != report.patient_id:
        raise HTTPException(422, "禁止跨患者关联")
    if report.review_status != "information_checked":
        raise HTTPException(409, "请先完成报告信息核对，再确认关联")
    if (
        db.scalar(
            select(FindingLink.id)
            .join(Finding)
            .where(FindingLink.track_id == track.id, Finding.report_id == report.id)
        )
        is not None
    ):
        raise HTTPException(409, "同一报告已有观察属于此轨迹，请人工核对病灶归属")
    candidates, _ = association_candidates(db, report.patient_id)
    candidate = next(
        (item for item in candidates if item["finding_id"] == finding_id and item["track_id"] == track.id),
        None,
    )
    if candidate is None:
        raise HTTPException(422, "该观察不符合当前保守候选条件；请核对日期、位置、类型、模态及轨迹信息")
    evidence = {
        "scope": "association_information_only",
        "medical_approval": False,
        "basis": "human_confirmed_text_candidate",
        "matcher_version": MATCHER_VERSION,
        "reference_finding_id": candidate["reference_finding_id"],
        "reference_exam_date": candidate["reference_exam_date"],
        "reasons": candidate["reasons"],
        "reviewer_id": nurse.id,
        "note": payload.note,
    }
    link = FindingLink(
        track_id=track.id,
        finding_id=finding.id,
        match_method="manual_confirmed_candidate",
        matcher_version=MATCHER_VERSION,
        source_text=finding.source_text,
        evidence=evidence,
        review_status="association_confirmed",
    )
    record = Review(
        report_id=report.id,
        finding_id=finding.id,
        reviewer_id=nurse.id,
        action="association_confirmed",
        note=payload.note,
        source_text=finding.source_text,
        evidence={**evidence, "track_id": track.id},
        review_status="association_confirmed",
    )
    db.add_all([link, record])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "关联发生并发冲突，未覆盖已有记录，请刷新后核对")
    db.refresh(link)
    db.refresh(record)
    return {
        "finding_id": finding.id,
        "track_id": track.id,
        "link_id": link.id,
        "review_id": record.id,
        "review_status": "association_confirmed",
        "notice": "关联信息已人工确认并加入观察轨迹；医学规则与随访安排仍未因此获批。",
    }


def review_existing_association(db: Session, finding_id: int, payload: AssociationCreate, nurse: UserAccount) -> dict:
    """复核已有待确认关联，保留原证据，不重定向已有关联。"""
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    finding = db.get(Finding, finding_id)
    track = db.get(LesionTrack, payload.track_id)
    if finding is None or track is None:
        raise HTTPException(404, "未找到观察记录或轨迹")
    if track.patient_id != finding.report.patient_id:
        raise HTTPException(422, "禁止跨患者关联")
    link = db.scalar(select(FindingLink).where(FindingLink.finding_id == finding_id, FindingLink.track_id == track.id))
    if link is None:
        raise HTTPException(404, "未找到待复核关联，请使用新关联流程")
    if link.review_status == "association_confirmed":
        raise HTTPException(409, "此关联已核对，请勿重复提交")
    if finding.report.review_status != "information_checked":
        raise HTTPException(409, "请先完成报告信息核对，再复核关联")
    evidence = {"prior_evidence": link.evidence, "prior_review_status": link.review_status,
                "reviewer_id": nurse.id, "note": payload.note, "medical_approval": False,
                "scope": "association_information_only", "track_id": track.id}
    link.evidence = evidence
    link.review_status = "association_confirmed"
    link.match_method = "manual_reviewed_existing"
    record = Review(report_id=finding.report_id, finding_id=finding.id, reviewer_id=nurse.id,
                    action="association_confirmed", note=payload.note, source_text=finding.source_text,
                    evidence=evidence, review_status="association_confirmed")
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"finding_id": finding.id, "track_id": track.id, "link_id": link.id, "review_id": record.id,
            "review_status": "association_confirmed", "notice": "已有信息关联已复核，原证据及审核记录已保留；不代表医学规则或随访计划获批。"}


def create_track_for_finding(
    db: Session,
    finding_id: int,
    payload: TrackCreate,
    nurse: UserAccount,
) -> dict:
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    finding = db.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(404, "未找到病灶观察")
    report = finding.report
    require_patient_record(db, report.patient_id)
    if report.review_status != "information_checked":
        raise HTTPException(409, "请先完成报告信息核对，再新建观察轨迹")
    if db.scalar(select(FindingLink.id).where(FindingLink.finding_id == finding_id)) is not None:
        raise HTTPException(409, "该观察已归属观察轨迹，不能重复建轨")

    organ_cn = ORGAN_LABELS.get(finding.organ, finding.organ)
    label = payload.label or f"{organ_cn}观察记录 · {finding.location}"
    evidence = {
        "scope": "track_creation_only",
        "medical_approval": False,
        "basis": "nurse_created_track",
        "reviewer_id": nurse.id,
        "note": payload.note,
    }
    track = LesionTrack(
        patient_id=report.patient_id,
        label=label[:100],
        organ=finding.organ,
        location=finding.location,
        source_text=finding.source_text,
        evidence=evidence,
        review_status="association_confirmed",
    )
    db.add(track)
    db.flush()
    link = FindingLink(
        track_id=track.id,
        finding_id=finding.id,
        match_method="nurse_created_track",
        matcher_version=MATCHER_VERSION,
        source_text=finding.source_text,
        evidence=evidence,
        review_status="association_confirmed",
    )
    record = Review(
        report_id=report.id,
        finding_id=finding.id,
        reviewer_id=nurse.id,
        action="track_created",
        note=payload.note,
        source_text=finding.source_text,
        evidence={**evidence, "track_id": track.id, "track_label": track.label},
        review_status="association_confirmed",
    )
    db.add_all([link, record])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "新建观察轨迹发生并发冲突，请刷新后重试")
    db.refresh(link)
    db.refresh(record)
    return {
        "finding_id": finding.id,
        "track_id": track.id,
        "link_id": link.id,
        "review_id": record.id,
        "review_status": "association_confirmed",
        "notice": f"已为该观察新建轨迹“{track.label}”，后续跨年报告可继续关联。",
    }
