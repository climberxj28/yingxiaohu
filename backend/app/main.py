import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .auth import (
    accessible_patients,
    create_access_token,
    ensure_patient_access,
    get_current_user,
    hash_password,
    require_roles,
    verify_password,
)
from .config import get_settings
from .database import Base, SessionLocal, engine, get_db
from .models import (
    FamilyAuthorization,
    Finding,
    FindingLink,
    FollowUpTask,
    LesionTrack,
    Patient,
    Report,
    Review,
    UserAccount,
)
from .schemas import (
    AssociationCreate,
    AssociationOut,
    AuthResponse,
    FindingOut,
    FindingUpdate,
    LoginRequest,
    ManualReportCreate,
    PatientOut,
    RegisterRequest,
    ReportOut,
    ReviewCreate,
    ReviewOut,
    TaskOut,
    TrackCreate,
    UserOut,
)
from .seed import seed_demo
from .services.manual_workflow import (
    MATCHER_VERSION,
    NOTICE,
    association_candidates,
    confirm_association,
    create_manual_report,
    create_track_for_finding,
    update_finding_by_nurse,
)
from .services.ocr_service import FIGURE_FILENAME_RE, FIGURES_DIR, OcrInputError, extract_document_text
from .services.report_parser import OcrScanDraft, build_ocr_scan_draft
from .services.rule_catalog import load_catalog


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    if os.getenv("YXH_SEED_DEMO", "1") == "1":
        with SessionLocal() as db:
            seed_demo(db)
    yield


app = FastAPI(
    title="影小护 · 三端随访管理 API",
    version="0.2.0",
    lifespan=lifespan,
    description="支持患者端 OCR 上传、子女端授权查看、护士端信息核对与跨年轨迹管理；医学规则仍为未审核状态。",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    ],
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(_request, exc: RequestValidationError):
    # 不回显报告原文/input/ctx；NaN/Infinity也不能进入错误响应再次触发JSON序列化异常。
    errors = [{"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]} for error in exc.errors()]
    detail = "输入校验失败，请核对：" + "；".join(error["msg"] for error in errors[:3])
    return JSONResponse(status_code=422, content={"detail": detail, "errors": errors})


def _to_user_out(db: Session, user: UserAccount) -> UserOut:
    patient_code = None
    if user.patient_id is not None:
        patient = db.get(Patient, user.patient_id)
        patient_code = patient.patient_code if patient else None
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,  # type: ignore[arg-type]
        patient_id=user.patient_id,
        patient_code=patient_code,
    )


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    settings = get_settings()
    return {
        "status": "ok",
        "database": "connected",
        "stage": 2,
        "auth_mode": "token_auth",
        "medical_rules": "unreviewed",
        "model_api_enabled": settings.model_api_enabled,
        "llm_provider": settings.llm_provider,
        "vlm_enabled": settings.vlm_enabled,
        "ocr_enabled": True,
    }


@app.post("/api/auth/register", response_model=AuthResponse, status_code=201)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    if db.scalar(select(UserAccount.id).where(UserAccount.username == payload.username)) is not None:
        raise HTTPException(409, "该账号已被注册，请更换账号或直接登录")

    patient_id: int | None = None
    if payload.role == "patient":
        code = f"PT-{secrets.token_hex(3).upper()}"
        while db.scalar(select(Patient.id).where(Patient.patient_code == code)) is not None:
            code = f"PT-{secrets.token_hex(3).upper()}"
        patient = Patient(
            display_name=payload.display_name,
            patient_code=code,
            birth_year=payload.birth_year or 1980,
            sex=payload.sex or "其他",
            is_synthetic=False,
        )
        db.add(patient)
        db.flush()
        patient_id = patient.id
        db.add(
            FollowUpTask(
                patient_id=patient.id,
                title="上传首份检查报告",
                description="请先在「上传报告」中扫描或上传检查报告，护士核对后将为您建立跨年观察时间轴。",
                evidence={"onboarding": True, "clinical_schedule_created": False},
                source_text="新患者建档引导",
            )
        )
    elif payload.role == "family":
        target = db.scalar(select(Patient).where(Patient.patient_code == (payload.patient_code or "").upper()))
        if target is None:
            target = db.scalar(select(Patient).where(Patient.patient_code == payload.patient_code))
        if target is None:
            raise HTTPException(404, f"未找到档案编号为「{payload.patient_code}」的患者，请核对后重试")

    user = UserAccount(
        username=payload.username,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        role=payload.role,
        patient_id=patient_id,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "该账号已被注册，请更换账号")

    if payload.role == "family":
        db.add(
            FamilyAuthorization(
                patient_id=target.id,  # type: ignore[possibly-undefined]
                grantee_id=user.id,
                relation=payload.relation or "子女",
                scopes=["reports:read", "timeline:read", "tasks:read"],
                status="active",
                granted_at=datetime.now(timezone.utc),
            )
        )

    db.commit()
    db.refresh(user)
    return AuthResponse(access_token=create_access_token(user), user=_to_user_out(db, user))


@app.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(UserAccount).where(UserAccount.username == payload.username))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "账号或密码错误")
    if payload.role is not None and user.role != payload.role:
        role_cn = {"patient": "患者端", "family": "子女端", "nurse": "护士端"}[user.role]
        raise HTTPException(403, f"该账号属于{role_cn}，请切换至对应入口登录")
    return AuthResponse(access_token=create_access_token(user), user=_to_user_out(db, user))


@app.get("/api/auth/me", response_model=UserOut)
def auth_me(user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    return _to_user_out(db, user)


@app.post("/api/reports/ocr-scan", response_model=OcrScanDraft)
async def ocr_scan_report(
    file: UploadFile = File(...),
    _user: UserAccount = Depends(require_roles("patient", "nurse")),
):
    """扫描 PDF/图片报告，返回 OCR 原文、自动截取的报告附图与经防幻觉校验的预填草稿（不直接写入数据库）。"""
    settings = get_settings()
    t0 = time.perf_counter()
    fname = file.filename or "upload"
    content = await file.read(settings.max_upload_bytes + 1)
    logging.getLogger("uvicorn.error").info(
        "[OCR] 收到扫描请求 file=%s size=%dB provider=%s model=%s",
        fname,
        len(content),
        settings.llm_provider,
        settings.llm_model,
    )
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, f"上传文件超过 {settings.max_upload_bytes // (1024 * 1024)} MB 限制")
    try:
        ocr_result = await run_in_threadpool(extract_document_text, fname, content, settings)
    except OcrInputError as exc:
        raise HTTPException(422, str(exc)) from exc
    t1 = time.perf_counter()
    draft = await run_in_threadpool(build_ocr_scan_draft, ocr_result, settings)
    t2 = time.perf_counter()
    logging.getLogger("uvicorn.error").info(
        "[OCR] 扫描完成 file=%s kind=%s figs=%d llm=%s ocr=%.2fs llm=%.2fs",
        fname,
        draft.source_kind,
        len(draft.extracted_figures),
        draft.llm_executed,
        t1 - t0,
        t2 - t1,
    )
    return draft


@app.get("/api/report-figures/{filename}")
def get_report_figure(filename: str):
    """安全读取经 OCR/PDF 自动截取并保存的报告附图（仅供展示参考，不构成 AI 影像诊断）。"""
    if not FIGURE_FILENAME_RE.fullmatch(filename):
        raise HTTPException(400, "非法附图文件名")
    target = (FIGURES_DIR / filename).resolve()
    if target.parent != FIGURES_DIR.resolve() or not target.is_file():
        raise HTTPException(404, "未找到报告附图")
    return FileResponse(target, media_type="image/png")


@app.get("/api/patients", response_model=list[PatientOut])
def patients(user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    return accessible_patients(db, user)


@app.get("/api/patients/{patient_id}/reports", response_model=list[ReportOut])
def reports(
    patient_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_patient_access(db, user, patient_id)
    return db.scalars(
        select(Report)
        .where(Report.patient_id == patient_id)
        .options(
            selectinload(Report.patient),
            selectinload(Report.findings).selectinload(Finding.assessments),
            selectinload(Report.reviews).selectinload(Review.reviewer),
        )
        .order_by(Report.exam_date.desc(), Report.id.desc())
    ).all()


@app.post("/api/patients/{patient_id}/reports", response_model=ReportOut, status_code=201)
def enter_report(
    patient_id: int,
    payload: ManualReportCreate,
    user: UserAccount = Depends(require_roles("patient", "nurse")),
    db: Session = Depends(get_db),
):
    ensure_patient_access(db, user, patient_id, allow_family=False)
    return create_manual_report(db, patient_id, payload, submitter=user)


@app.patch("/api/findings/{finding_id}", response_model=FindingOut)
def patch_finding(
    finding_id: int,
    payload: FindingUpdate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    return update_finding_by_nurse(db, finding_id, payload, nurse=nurse)


@app.get("/api/patients/{patient_id}/association-candidates")
def get_association_candidates(
    patient_id: int,
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    items, unlinked = association_candidates(db, patient_id)
    return {
        "patient_id": patient_id,
        "demo_only": False,
        "matcher_version": MATCHER_VERSION,
        "notice": NOTICE,
        "items": items,
        "unlinked_findings": unlinked,
    }


@app.post("/api/findings/{finding_id}/associations", response_model=AssociationOut, status_code=201)
def associate_finding(
    finding_id: int,
    payload: AssociationCreate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    return confirm_association(db, finding_id, payload, nurse=nurse)


@app.post("/api/findings/{finding_id}/tracks", response_model=AssociationOut, status_code=201)
def create_finding_track(
    finding_id: int,
    payload: TrackCreate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    return create_track_for_finding(db, finding_id, payload, nurse=nurse)


@app.get("/api/rules/review-catalog")
def review_rule_catalog(_nurse: UserAccount = Depends(require_roles("nurse"))):
    # 不提供启用、审批或患者评估接口；loader对任何启用/伪审批标志均拒绝加载。
    catalog = load_catalog()
    return {
        **catalog.model_dump(),
        "demo_only": True,
        "auth_enforced": True,
        "notice": "规则资料仅供审核与讨论；全部未审核、未启用，不生成患者医学判断或随访安排。",
    }


@app.get("/api/patients/{patient_id}/timeline")
def timeline(
    patient_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    patient = ensure_patient_access(db, user, patient_id)
    tracks = db.scalars(
        select(LesionTrack)
        .where(LesionTrack.patient_id == patient_id)
        .options(selectinload(LesionTrack.links).selectinload(FindingLink.finding).selectinload(Finding.report))
    ).all()
    output = []
    for track in tracks:
        points = []
        for link in track.links:
            finding = link.finding
            report = finding.report
            if report.patient_id != patient_id:
                continue
            points.append(
                {
                    "finding_id": finding.id,
                    "report_id": report.id,
                    "exam_date": report.exam_date.isoformat(),
                    "size_mm": finding.size_mm,
                    "source_text": finding.source_text,
                    "evidence": finding.evidence,
                    "review_status": finding.review_status,
                    "link_review_status": link.review_status,
                    "match_method": link.match_method,
                }
            )
        points.sort(key=lambda p: (p["exam_date"], p["finding_id"]))
        previous = None
        for point in points:
            point["delta_mm"] = round(point["size_mm"] - previous, 2) if previous is not None else None
            previous = point["size_mm"]
        output.append(
            {
                "id": track.id,
                "label": track.label,
                "organ": track.organ,
                "location": track.location,
                "review_status": track.review_status,
                "evidence": track.evidence,
                "points": points,
            }
        )
    return {
        "patient_id": patient.id,
        "is_synthetic": patient.is_synthetic,
        "disclaimer": "仅呈现报告文字中的尺寸变化。请逐点查看关联状态：pending 为初始预设待核对，association_confirmed 为护士核对的关联信息；均不代表医学诊断或规则获批。",
        "tracks": output,
    }


@app.get("/api/patients/{patient_id}/tasks", response_model=list[TaskOut])
def tasks(
    patient_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_patient_access(db, user, patient_id)
    return db.scalars(select(FollowUpTask).where(FollowUpTask.patient_id == patient_id).order_by(FollowUpTask.id)).all()


@app.get("/api/patients/{patient_id}/authorizations")
def authorizations(
    patient_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_patient_access(db, user, patient_id)
    items = db.scalars(
        select(FamilyAuthorization)
        .where(FamilyAuthorization.patient_id == patient_id)
        .options(selectinload(FamilyAuthorization.grantee))
    ).all()
    return {
        "auth_enforced": True,
        "notice": "子女端通过绑定患者档案编号获得只读查看权限，无法修改或审核报告。",
        "items": [
            {
                "id": a.id,
                "relation": a.relation,
                "grantee_name": a.grantee.display_name,
                "scopes": a.scopes,
                "status": a.status,
                "granted_at": a.granted_at,
                "expires_at": a.expires_at,
                "revoked_at": a.revoked_at,
            }
            for a in items
        ],
    }


@app.get("/api/review-queue", response_model=list[ReportOut])
def review_queue(
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(Report)
        .where(Report.review_status.in_(["pending", "needs_correction"]))
        .options(
            selectinload(Report.patient),
            selectinload(Report.findings).selectinload(Finding.assessments),
            selectinload(Report.reviews).selectinload(Review.reviewer),
        )
        .order_by(Report.exam_date.desc(), Report.id.desc())
    ).all()


@app.post("/api/reports/{report_id}/reviews", response_model=ReviewOut, status_code=201)
def create_review(
    report_id: int,
    payload: ReviewCreate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")
    record = Review(
        report_id=report.id,
        reviewer_id=nurse.id,
        action=payload.action,
        note=payload.note,
        review_status=payload.action,
        source_text=report.source_text,
        evidence={"scope": "report_information_only", "medical_approval": False},
    )
    report.review_status = payload.action
    # No assessment, finding match or follow-up schedule is approved by this action.
    db.add(record)
    db.commit()
    return db.scalar(
        select(Review).where(Review.id == record.id).options(selectinload(Review.reviewer))
    )  # type: ignore[return-value]
