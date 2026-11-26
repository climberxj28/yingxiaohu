import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from .config import get_settings
from .database import Base, SessionLocal, engine, get_db
from .models import FamilyAuthorization, FindingLink, FollowUpTask, LesionTrack, Patient, Report, Review, UserAccount
from .schemas import AssociationCreate, AssociationOut, ManualReportCreate, PatientOut, ReportOut, ReviewCreate, ReviewOut, TaskOut
from .seed import seed_demo
from .services.manual_workflow import MATCHER_VERSION, NOTICE, association_candidates, confirm_association, create_manual_report
from .services.ocr_service import OcrInputError, extract_document_text
from .services.report_parser import OcrScanDraft, build_ocr_scan_draft
from .services.rule_catalog import load_catalog


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    if os.getenv("YXH_SEED_DEMO", "1") == "1":
        with SessionLocal() as db:
            seed_demo(db)
    yield


app = FastAPI(title="影小护 · 第一阶段演示 API", version="0.1.0", lifespan=lifespan, description="仅供本机合成数据演示；无真实身份鉴权，无医学判断。")
app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4173", "http://localhost:4173"], allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


@app.exception_handler(RequestValidationError)
async def safe_validation_error(_request, exc: RequestValidationError):
    # 不回显报告原文/input/ctx；NaN/Infinity也不能进入错误响应再次触发JSON序列化异常。
    errors = [{"loc":list(error["loc"]),"msg":error["msg"],"type":error["type"]} for error in exc.errors()]
    detail = "输入校验失败，请核对：" + "；".join(error["msg"] for error in errors[:3])
    return JSONResponse(status_code=422, content={"detail":detail,"errors":errors})


def require_patient(patient_id: int, db: Session) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(404, "未找到患者")
    return patient


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    settings = get_settings()
    return {
        "status": "ok",
        "database": "connected",
        "stage": 1,
        "auth_mode": "demo_role_switch",
        "medical_rules": "unreviewed",
        "model_api_enabled": settings.model_api_enabled,
        "llm_provider": settings.llm_provider,
        "vlm_enabled": settings.vlm_enabled,
        "ocr_enabled": True,
    }


@app.post("/api/reports/ocr-scan", response_model=OcrScanDraft)
async def ocr_scan_report(file: UploadFile = File(...)):
    """扫描 PDF/图片报告，返回 OCR 原文与经防幻觉校验的预填草稿（不直接写入数据库）。"""
    settings = get_settings()
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, f"上传文件超过 {settings.max_upload_bytes // (1024 * 1024)} MB 限制")
    try:
        ocr_result = extract_document_text(file.filename or "upload", content, settings=settings)
    except OcrInputError as exc:
        raise HTTPException(422, str(exc)) from exc
    return build_ocr_scan_draft(ocr_result, settings=settings)


@app.get("/api/patients", response_model=list[PatientOut])
def patients(db: Session = Depends(get_db)):
    return db.scalars(select(Patient).order_by(Patient.id)).all()


@app.get("/api/patients/{patient_id}/reports", response_model=list[ReportOut])
def reports(patient_id: int, db: Session = Depends(get_db)):
    require_patient(patient_id, db)
    return db.scalars(select(Report).where(Report.patient_id == patient_id).options(selectinload(Report.findings), selectinload(Report.reviews)).order_by(Report.exam_date.desc(), Report.id.desc())).all()


@app.post("/api/patients/{patient_id}/reports", response_model=ReportOut, status_code=201)
def enter_report(patient_id: int, payload: ManualReportCreate, db: Session = Depends(get_db)):
    return create_manual_report(db, patient_id, payload)


@app.get("/api/patients/{patient_id}/association-candidates")
def get_association_candidates(patient_id: int, db: Session = Depends(get_db)):
    return {"patient_id":patient_id,"demo_only":True,"matcher_version":MATCHER_VERSION,
            "notice":NOTICE,"items":association_candidates(db, patient_id)}


@app.post("/api/findings/{finding_id}/associations", response_model=AssociationOut, status_code=201)
def associate_finding(finding_id: int, payload: AssociationCreate, db: Session = Depends(get_db)):
    return confirm_association(db, finding_id, payload)


@app.get("/api/rules/review-catalog")
def review_rule_catalog():
    # 不提供启用、审批或患者评估接口；loader对任何启用/伪审批标志均拒绝加载。
    catalog = load_catalog()
    return {**catalog.model_dump(),"demo_only":True,"auth_enforced":False,
            "notice":"规则资料仅供审核与讨论；全部未审核、未启用，不生成患者医学判断或随访安排。"}


@app.get("/api/patients/{patient_id}/timeline")
def timeline(patient_id: int, db: Session = Depends(get_db)):
    patient = require_patient(patient_id, db)
    tracks = db.scalars(select(LesionTrack).where(LesionTrack.patient_id == patient_id).options(selectinload(LesionTrack.links).selectinload(FindingLink.finding))).all()
    output = []
    for track in tracks:
        points = []
        for link in track.links:
            finding = link.finding
            report = finding.report
            # Do not expose inconsistent cross-patient associations.
            if report.patient_id != patient_id:
                continue
            points.append({"finding_id": finding.id, "report_id": report.id, "exam_date": report.exam_date.isoformat(), "size_mm": finding.size_mm, "source_text": finding.source_text, "evidence": finding.evidence, "review_status": finding.review_status, "link_review_status": link.review_status, "match_method": link.match_method})
        points.sort(key=lambda p: (p["exam_date"], p["finding_id"]))
        previous = None
        for point in points:
            point["delta_mm"] = round(point["size_mm"] - previous, 2) if previous is not None else None
            previous = point["size_mm"]
        output.append({"id": track.id, "label": track.label, "organ": track.organ, "location": track.location, "review_status": track.review_status, "evidence": track.evidence, "points": points})
    return {"patient_id": patient.id, "is_synthetic": patient.is_synthetic,
            "disclaimer": "仅呈现报告文字中的尺寸变化。请逐点查看关联状态：pending为合成预设待核对，association_confirmed为人工核对的关联信息；均不代表医学诊断或规则获批。",
            "tracks": output}


@app.get("/api/patients/{patient_id}/tasks", response_model=list[TaskOut])
def tasks(patient_id: int, db: Session = Depends(get_db)):
    require_patient(patient_id, db)
    return db.scalars(select(FollowUpTask).where(FollowUpTask.patient_id == patient_id).order_by(FollowUpTask.id)).all()


@app.get("/api/patients/{patient_id}/authorizations")
def authorizations(patient_id: int, db: Session = Depends(get_db)):
    require_patient(patient_id, db)
    items = db.scalars(select(FamilyAuthorization).where(FamilyAuthorization.patient_id == patient_id)).all()
    return {"auth_enforced": False, "notice": "仅为授权结构演示，尚未形成真实授权或访问控制。", "items": [{"id": a.id, "relation": a.relation, "grantee_name": a.grantee.display_name, "scopes": a.scopes, "status": a.status, "granted_at": a.granted_at, "expires_at": a.expires_at, "revoked_at": a.revoked_at} for a in items]}


@app.get("/api/review-queue", response_model=list[ReportOut])
def review_queue(db: Session = Depends(get_db)):
    return db.scalars(select(Report).where(Report.review_status.in_(["pending", "needs_correction"])).order_by(Report.exam_date.desc())).all()


@app.post("/api/reports/{report_id}/reviews", response_model=ReviewOut, status_code=201)
def create_review(report_id: int, payload: ReviewCreate, db: Session = Depends(get_db)):
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")
    patient = require_patient(report.patient_id, db)
    if not patient.is_synthetic:
        raise HTTPException(403, "演示核对接口仅支持合成数据")
    reviewer = db.scalar(select(UserAccount).where(UserAccount.role == "nurse").order_by(UserAccount.id))
    if reviewer is None:
        raise HTTPException(409, "缺少演示护士账户，请初始化演示数据")
    record = Review(report_id=report.id, reviewer_id=reviewer.id, action=payload.action, note=payload.note, review_status=payload.action, source_text=report.source_text, evidence={"scope": "report_information_only", "synthetic": True, "medical_approval": False})
    report.review_status = payload.action
    # No assessment, finding match or follow-up schedule is approved by this action.
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
