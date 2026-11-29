import logging
from dataclasses import replace
import asyncio
from contextlib import suppress
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .followup_scope import is_target_finding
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
from .database import Base, SessionLocal, engine, ensure_schema_migrations, get_db
from .models import (
    ChatMessage,
    ChatSession,
    ClarificationTicket,
    FamilyAuthorization,
    Finding,
    FindingLink,
    FollowUpTask,
    KnowledgeEntry,
    LesionTrack,
    MemoryLink,
    Patient,
    PatientMemory,
    Report,
    Review,
    UserAccount,
)
from .schemas import (
    AgentChatRequest,
    AgentChatResponse,
    AgentHistoryOut,
    AssociationCreate,
    AssociationOut,
    AuthResponse,
    ChatMessageOut,
    ClarificationTicketOut,
    EscalateMessageRequest,
    FindingOut,
    FindingUpdate,
    FollowUpAssessmentOut,
    KnowledgeEntryCreate,
    KnowledgeEntryOut,
    KnowledgeEntryUpdate,
    L4StudyRequest,
    L4StudyResponse,
    L4StudySummaryOut,
    LoginRequest,
    ManualReportCreate,
    MemoryLinkOut,
    PatientMemoryOut,
    PatientMemoryUpdate,
    PatientOut,
    RegisterRequest,
    ReportAskNurseRequest,
    ReportExplanationOut,
    ReportMetaUpdate,
    ReportOut,
    ReviewCreate,
    ReviewOut,
    TaskOut,
    TicketBriefOut,
    TicketResolveRequest,
    TicketResolveResponse,
    TrackCreate,
    UserOut,
)
from .seed import seed_default_nurse, seed_demo, seed_knowledge
from .agent.graph import run_agent_turn
from .services.learning_service import (
    escalate_message_to_nurse,
    get_or_create_chat_session,
    record_assistant_message_and_links,
    resolve_ticket_and_learn,
)
from .services.retrieval_service import add_memory_link, get_provenance_links, maybe_compute_embedding
from .services.manual_workflow import (
    MATCHER_VERSION,
    NOTICE,
    association_candidates,
    confirm_association,
    review_existing_association,
    create_manual_report,
    create_track_for_finding,
    update_finding_by_nurse,
)
from .services.ocr_service import (
    FIGURE_FILENAME_RE,
    FIGURES_DIR,
    MEDIA_TYPES_BY_EXT,
    ORIGINAL_FILENAME_RE,
    ORIGINALS_DIR,
    OcrInputError,
    extract_document_text,
)
from .services.report_parser import OcrScanDraft, build_ocr_scan_draft
from .services.report_explainer_service import (
    create_report_nurse_question,
    get_or_create_report_explanation,
)
from .services.followup_triage_service import (
    evaluate_patient_followup,
    get_latest_followup_assessment,
)
from .followup_routes import router as followup_router, reminder_loop
from .advice_routes import router as advice_router
from .examination_routes import router as examination_router
from .examination_models import ReportPage, UploadAsset
from .services.auto_association import prepare_associations, confirm_report_associations
from .services.followup_workflow import task_dict, generate_reminders, build_candidate
from .services.l4_study_service import get_l4_study_summary, run_l4_study_cycle, run_report_driven_learning
from .services.knowledge_rules_v11 import to_review_catalog_payload


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    ensure_schema_migrations(engine)
    with SessionLocal() as db:
        if os.getenv("YXH_SEED_DEMO", "0") == "1":
            seed_demo(db)
        else:
            seed_default_nurse(db)
    reminder_worker = asyncio.create_task(reminder_loop())
    try:
        yield
    finally:
        reminder_worker.cancel()
        with suppress(asyncio.CancelledError):
            await reminder_worker


app = FastAPI(
    title="影小护 · 三端随访管理 API",
    version="0.2.0",
    lifespan=lifespan,
    description="支持患者端 OCR 上传、子女端授权查看、护士端信息核对与跨年轨迹管理；医学规则仍为未审核状态。",
)
app.include_router(followup_router)
app.include_router(advice_router)
app.include_router(examination_router)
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
    def field_label(loc):
        if loc and loc[-1] == "exam_date":
            if "reports" in loc:
                index = loc[loc.index("reports") + 1]
                if isinstance(index, int):
                    return f"报告{index + 1}的检查日期"
            return "体检日期" if "examinations" in _request.url.path else "检查日期"
        return ".".join(str(part) for part in loc if part != "body") or "输入"

    detail = "输入校验失败，请核对：" + "；".join(f"{field_label(error['loc'])}：{error['msg']}" for error in errors[:3])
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


@app.get("/api/report-originals/{filename}")
def get_report_original(
    filename: str,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """受保护读取用户上传的原报告（图片或 PDF），仅允许护士、患者本人及已授权家属访问。"""
    if not ORIGINAL_FILENAME_RE.fullmatch(filename):
        raise HTTPException(400, "非法原报告文件名")
    target = (ORIGINALS_DIR / filename).resolve()
    if target.parent != ORIGINALS_DIR.resolve() or not target.is_file():
        raise HTTPException(404, "未找到原始报告文件")

    expected_url = f"/api/report-originals/{filename}"
    matched_report = None
    for page in db.scalars(select(ReportPage)):
        if page.original_file.get("file_url")==expected_url:
            matched_report=db.get(Report,page.report_id)
            break
    for candidate in ([] if matched_report else db.scalars(select(Report)).all()):
        orig = (candidate.evidence or {}).get("original_file")
        if isinstance(orig, dict) and (
            orig.get("file_url") == expected_url or orig.get("stored_filename") == filename
        ):
            matched_report = candidate
            break

    if matched_report is not None:
        ensure_patient_access(db, user, matched_report.patient_id)
    elif (asset:=db.get(UploadAsset,filename.rsplit('.',1)[0])) is not None:
        if asset.uploaded_by_id!=user.id:raise HTTPException(403,"无权访问其他上传者的临时报告原件")
    elif user.role not in {"patient", "nurse"}:
        raise HTTPException(403, "无权访问尚未提交入库的临时报告原件")

    media_type = MEDIA_TYPES_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
    return FileResponse(target, media_type=media_type, content_disposition_type="inline")


@app.get("/api/reports/{report_id}", response_model=ReportOut)
def get_single_report(
    report_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按报告 ID 读取单份完整报告（含原文、原件元数据、截取附图与审核记录）。"""
    report = db.scalar(
        select(Report)
        .where(Report.id == report_id)
        .options(
            selectinload(Report.patient),
            selectinload(Report.findings).selectinload(Finding.assessments),
            selectinload(Report.reviews).selectinload(Review.reviewer),
        )
    )
    if report is None:
        raise HTTPException(404, "未找到报告")
    ensure_patient_access(db, user, report.patient_id)
    return report


@app.get("/api/patients", response_model=list[PatientOut])
def patients(
    q: str = "",
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    items = accessible_patients(db, user)
    keyword = q.strip().lower()
    if not keyword:
        return items
    return [
        p
        for p in items
        if keyword in p.display_name.lower() or keyword in p.patient_code.lower()
    ]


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


def _run_report_learning_bg(bind, report_id: int, patient_id: int) -> None:
    """后台顺序执行新报告复查评估与病例驱动自学习，确保提交秒级响应且避免 SQLite 写锁竞争。"""
    try:
        with Session(bind=bind) as bg_db:
            try:
                evaluate_patient_followup(bg_db, patient_id=patient_id, trigger_report_id=report_id)
            except Exception:
                logging.getLogger("uvicorn.error").exception(
                    "[FollowUpTriage] 新报告自动评估失败 report_id=%s", report_id
                )
            res = run_report_driven_learning(bg_db, report_id=report_id)
            if res.get("auto_learned_entry_ids"):
                evaluate_patient_followup(bg_db, patient_id=patient_id, trigger_report_id=report_id)
    except Exception:
        logging.getLogger("uvicorn.error").exception("[ReportLearning] 病例自学习后台任务失败 report_id=%s", report_id)


@app.post("/api/patients/{patient_id}/reports", response_model=ReportOut, status_code=201)
def enter_report(
    patient_id: int,
    payload: ManualReportCreate,
    background_tasks: BackgroundTasks,
    user: UserAccount = Depends(require_roles("patient", "nurse")),
    db: Session = Depends(get_db),
):
    ensure_patient_access(db, user, patient_id, allow_family=False)
    report = create_manual_report(db, patient_id, payload, submitter=user)
    prepare_associations(db, patient_id)
    db.commit()
    try:
        build_candidate(db, patient_id, user)
    except Exception:
        db.rollback()
        logging.getLogger("uvicorn.error").exception("[FollowUpCandidate] 条件候选生成失败 report_id=%s", report.id)
    # 异步顺序触发：1) 双库 Embedding + LLM 更新患者复查判定快照；2) 病例驱动三分流自学习（避免阻塞前端提交超时）
    background_tasks.add_task(_run_report_learning_bg, db.get_bind(), report.id, patient_id)
    return report


@app.patch("/api/findings/{finding_id}", response_model=FindingOut)
def patch_finding(
    finding_id: int,
    payload: FindingUpdate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    finding = update_finding_by_nurse(db, finding_id, payload, nurse=nurse)
    link = db.scalar(select(FindingLink).where(FindingLink.finding_id == finding_id))
    if link:
        link.review_status = "pending"
        if len(link.track.links) == 1 and link.match_method == "auto_signature_v1":
            link.track.organ = finding.organ
            link.track.location = finding.location
            link.track.label = f"{finding.location} · {finding.finding_type}"
        db.commit()
    return finding


@app.patch("/api/reports/{report_id}", response_model=ReportOut)
def patch_report_meta(
    report_id: int,
    payload: ReportMetaUpdate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    """允许护士核对原文后修正报告基础信息与原文，并写入不可篡改审计记录。"""
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")
    if payload.report_code is not None and payload.report_code != report.report_code:
        conflict = db.scalar(
            select(Report.id).where(Report.report_code == payload.report_code, Report.id != report.id)
        )
        if conflict is not None:
            raise HTTPException(409, "报告编号已存在，请使用其他编号")
    before = {
        "title": report.title,
        "institution": report.institution,
        "exam_date": report.exam_date.isoformat(),
        "modality": report.modality,
        "report_code": report.report_code,
        "source_text": report.source_text,
    }
    report.title = payload.title
    if payload.institution is not None:
        report.institution = payload.institution
    if payload.exam_date is not None:
        report.exam_date = payload.exam_date
    if payload.modality is not None:
        report.modality = payload.modality
    if payload.report_code is not None:
        report.report_code = payload.report_code
    if payload.source_text is not None:
        report.source_text = payload.source_text
    after = {
        "title": report.title,
        "institution": report.institution,
        "exam_date": report.exam_date.isoformat(),
        "modality": report.modality,
        "report_code": report.report_code,
        "source_text": report.source_text,
    }
    changed = [k for k in before if before[k] != after[k]]
    summary = "、".join(changed) if changed else "无变化"
    db.add(
        Review(
            report_id=report.id,
            reviewer_id=nurse.id,
            action="report_meta_corrected",
            note=f"{payload.note}（更新字段：{summary}）",
            review_status=report.review_status,
            source_text=report.source_text[:1000],
            evidence={
                "scope": "report_meta_only",
                "medical_approval": False,
                "before": before,
                "after": after,
                "old_title": before["title"],
                "new_title": after["title"],
                "old_institution": before["institution"],
                "new_institution": after["institution"],
            },
        )
    )
    db.commit()
    return db.scalar(
        select(Report)
        .where(Report.id == report.id)
        .options(
            selectinload(Report.patient),
            selectinload(Report.findings).selectinload(Finding.assessments),
            selectinload(Report.reviews).selectinload(Review.reviewer),
        )
    )  # type: ignore[return-value]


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


@app.post("/api/findings/{finding_id}/association-reviews", response_model=AssociationOut, status_code=201)
def review_finding_association(finding_id: int, payload: AssociationCreate,
                               nurse: UserAccount = Depends(require_roles("nurse")),
                               db: Session = Depends(get_db)):
    return review_existing_association(db, finding_id, payload, nurse)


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
    """返回基于 v1.1 随访规则库与四级颜色分级标准的完整 L4 规则资料库（只读）。"""
    return to_review_catalog_payload()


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
            if not is_target_finding(finding):
                continue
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
        if not points:
            continue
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
    generate_reminders(db)
    items = db.scalars(select(FollowUpTask).where(FollowUpTask.patient_id == patient_id).order_by(FollowUpTask.id)).all()
    return [task_dict(db, task) for task in items]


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
    if payload.action == "information_checked":
        confirm_report_associations(db, report, nurse, payload.note)
    # 随报告核对确认唯一的自动关联；不批准医学规则或随访建议。
    db.add(record)
    db.commit()
    return db.scalar(
        select(Review).where(Review.id == record.id).options(selectinload(Review.reviewer))
    )  # type: ignore[return-value]


def _serialize_ticket(ticket: ClarificationTicket) -> ClarificationTicketOut:
    # L4 研读反问与本院知识盲区工单均强制匿名/脱敏；绝不向医护端回传患者原始聊天历史或私密记忆 ID。
    is_l4_study = ticket.ticket_type == "l4_study_inquiry"
    is_anon = is_l4_study or ticket.ticket_type == "knowledge_gap"
    raw_ctx = dict(ticket.ai_context or {})
    safe_ctx = {
        k: v
        for k, v in raw_ctx.items()
        if k not in {"recent_history", "linked_memory_ids", "follow_up_messages"}
    }
    if is_l4_study:
        patient_name = "L4 医学规则研读（系统自学习）"
        patient_code = "L4-STUDY"
    elif is_anon:
        patient_name = "匿名咨询（隐私已脱敏）"
        patient_code = "ANONYMOUS"
    else:
        patient_name = ticket.patient.display_name if ticket.patient else None
        patient_code = ticket.patient.patient_code if ticket.patient else None

    return ClarificationTicketOut(
        id=ticket.id,
        patient_id=None if is_anon else ticket.patient_id,
        patient_name=patient_name,
        patient_code=patient_code,
        anonymized=is_anon,
        report_id=None if is_anon else ticket.report_id,
        session_id=None if is_anon else ticket.session_id,
        ticket_type=ticket.ticket_type,
        organ=ticket.organ,
        priority=ticket.priority,
        status=ticket.status,
        question_for_nurse=ticket.question_for_nurse,
        patient_original_text=ticket.patient_original_text,
        ai_context=safe_ctx,
        nurse_answer=ticket.nurse_answer or "",
        resolved_by_id=ticket.resolved_by_id,
        resolved_by_name=ticket.resolved_by.display_name if ticket.resolved_by else None,
        promoted_knowledge_id=ticket.promoted_knowledge_id,
        created_at=ticket.created_at,
        resolved_at=ticket.resolved_at,
    )


@app.get("/api/patients/{patient_id}/agent/history", response_model=AgentHistoryOut)
def get_agent_history(
    patient_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_patient_access(db, user, patient_id)
    session = get_or_create_chat_session(db, patient_id, user)
    db.commit()
    messages = list(
        db.scalars(select(ChatMessage).where(ChatMessage.session_id == session.id).order_by(ChatMessage.id)).all()
    )
    open_tickets = len(
        db.scalars(
            select(ClarificationTicket.id).where(
                ClarificationTicket.patient_id == patient_id,
                ClarificationTicket.status == "open",
            )
        ).all()
    )
    return AgentHistoryOut(
        session_id=session.id,
        patient_id=patient_id,
        role=user.role,
        messages=[ChatMessageOut.model_validate(m) for m in messages],
        open_ticket_count=open_tickets,
    )


@app.post("/api/patients/{patient_id}/agent/chat", response_model=AgentChatResponse)
async def agent_chat(
    patient_id: int,
    payload: AgentChatRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """患者端、子女端及护士端统一智能体对话入口（L1 SQL 事实 + L2/L3 混合检索 + 硬安全门禁）。"""
    ensure_patient_access(db, user, patient_id)
    settings = get_settings()
    session = get_or_create_chat_session(db, patient_id, user)
    user_msg = ChatMessage(
        session_id=session.id,
        sender="user",
        content=payload.message,
        intent="pending",
        page_context=payload.page_context,
        citations=[],
    )
    db.add(user_msg)
    db.flush()

    state = await run_in_threadpool(
        run_agent_turn,
        db,
        patient_id=patient_id,
        user=user,
        session=session,
        user_message_record=user_msg,
        page_context=payload.page_context,
        settings=settings,
    )
    user_msg.intent = state.get("intent", "general")
    created_ticket = state.get("created_ticket")
    if created_ticket:
        user_msg.ticket_id = created_ticket["id"]
    assistant_msg = record_assistant_message_and_links(db, session=session, state=state)
    db.commit()
    db.refresh(user_msg)
    db.refresh(assistant_msg)

    return AgentChatResponse(
        session_id=session.id,
        user_message=ChatMessageOut.model_validate(user_msg),
        assistant_message=ChatMessageOut.model_validate(assistant_msg),
        intent=state.get("intent", "general"),
        safety_flags=state.get("safety_flags", []),
        created_ticket=TicketBriefOut(**created_ticket) if created_ticket else None,
        llm_executed=bool(state.get("llm_executed", False)),
    )


@app.get("/api/nurse/l4-study/summary", response_model=L4StudySummaryOut)
def nurse_l4_study_summary(
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    """查询 L4 医学规则资料库（只读）向 L3 本院医学知识库的自学习消化进度。"""
    return get_l4_study_summary(db)


@app.post("/api/nurse/l4-study", response_model=L4StudyResponse)
async def trigger_nurse_l4_study(
    payload: L4StudyRequest,
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    """触发影小护元认知研读 L4：清晰条款自主生成 L3 卡片，存在实质分歧或原文受限时才向护士发起精准反问（绝不修改 L4）。"""
    settings = get_settings()
    tickets, learned_entries, llm_ok, studied_ids, direct_ids, inquiry_ids = await run_in_threadpool(
        run_l4_study_cycle,
        db,
        organ=payload.organ,
        rule_id=payload.rule_id,
        max_inquiries=payload.max_inquiries,
        settings=settings,
    )
    loaded = [
        db.scalar(
            select(ClarificationTicket)
            .where(ClarificationTicket.id == item.id)
            .options(selectinload(ClarificationTicket.patient), selectinload(ClarificationTicket.resolved_by))
        )
        or item
        for item in tickets
    ]
    if not studied_ids:
        notice = "所选范围内的 L4 规则目前均已有待确认反问或已消化沉淀至 L3 知识库。"
    else:
        parts = [f"影小护完成 {len(studied_ids)} 条 L4 规则研读（{'、'.join(studied_ids)}）："]
        if direct_ids:
            parts.append(f"其中 {len(direct_ids)} 条条款清晰无歧义，已自主提炼直接生成 L3 医学知识卡（{'、'.join(direct_ids)}，无需打扰护士）")
        if inquiry_ids:
            parts.append(f"另 {len(inquiry_ids)} 条存在待核依据或指南口径分歧，已精准向护士发起反问（{'、'.join(inquiry_ids)}）")
        notice = "；".join(parts) + "。"
    return L4StudyResponse(
        tickets=[_serialize_ticket(item) for item in loaded],
        learned_entries=[KnowledgeEntryOut.model_validate(item) for item in learned_entries],
        llm_executed=llm_ok,
        studied_rule_ids=studied_ids,
        direct_learned_rule_ids=direct_ids,
        inquiry_rule_ids=inquiry_ids,
        notice=notice,
    )


@app.get("/api/nurse/tickets", response_model=list[ClarificationTicketOut])
def list_nurse_tickets(
    status: str = "all",
    ticket_type: str | None = None,
    patient_id: int | None = None,
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    stmt = (
        select(ClarificationTicket)
        .options(selectinload(ClarificationTicket.patient), selectinload(ClarificationTicket.resolved_by))
        .order_by(ClarificationTicket.status.desc(), ClarificationTicket.priority.asc(), ClarificationTicket.id.desc())
    )
    if status != "all":
        stmt = stmt.where(ClarificationTicket.status == status)
    if ticket_type:
        stmt = stmt.where(ClarificationTicket.ticket_type == ticket_type)
    if patient_id is not None:
        stmt = stmt.where(ClarificationTicket.patient_id == patient_id)
    return [_serialize_ticket(item) for item in db.scalars(stmt).all()]


@app.post("/api/nurse/tickets/{ticket_id}/resolve", response_model=TicketResolveResponse)
def resolve_nurse_ticket(
    ticket_id: int,
    payload: TicketResolveRequest,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    """护士确认工单：同步回流患者/子女会话、核实患者记忆，并可脱敏沉淀为 L3 知识卡片。"""
    ticket, promoted = resolve_ticket_and_learn(
        db,
        ticket_id=ticket_id,
        nurse=nurse,
        status=payload.status,
        nurse_answer=payload.nurse_answer,
        promote_to_knowledge=payload.promote_to_knowledge,
        knowledge_title=payload.knowledge_title,
        knowledge_category=payload.knowledge_category,
        knowledge_organ=payload.knowledge_organ,
        knowledge_tags=payload.knowledge_tags,
        knowledge_boundaries=payload.knowledge_boundaries,
        related_rule_ids=payload.related_rule_ids,
        verify_memory_status=payload.verify_memory_status,
    )
    loaded = db.scalar(
        select(ClarificationTicket)
        .where(ClarificationTicket.id == ticket.id)
        .options(selectinload(ClarificationTicket.patient), selectinload(ClarificationTicket.resolved_by))
    )
    return TicketResolveResponse(
        ticket=_serialize_ticket(loaded or ticket),
        promoted_knowledge=KnowledgeEntryOut.model_validate(promoted) if promoted else None,
    )


@app.get("/api/patients/{patient_id}/memories", response_model=list[PatientMemoryOut])
def list_patient_memories(
    patient_id: int,
    user: UserAccount = Depends(require_roles("patient")),
    db: Session = Depends(get_db),
):
    """L2 私密对话记忆归患者本人所有，医护端与子女端不可查看。"""
    ensure_patient_access(db, user, patient_id, allow_family=False)
    items = db.scalars(
        select(PatientMemory)
        .where(PatientMemory.patient_id == patient_id)
        .order_by(PatientMemory.id.desc())
    ).all()
    return [PatientMemoryOut.model_validate(item) for item in items]


@app.delete("/api/memories/{memory_id}", status_code=204)
def delete_patient_memory(
    memory_id: int,
    user: UserAccount = Depends(require_roles("patient")),
    db: Session = Depends(get_db),
):
    """患者本人可随时删除自己的私密对话记忆。"""
    mem = db.get(PatientMemory, memory_id)
    if mem is None:
        raise HTTPException(404, "未找到记忆条目")
    ensure_patient_access(db, user, mem.patient_id, allow_family=False)
    db.delete(mem)
    db.commit()


@app.get("/api/knowledge", response_model=list[KnowledgeEntryOut])
def list_knowledge_entries(
    status: str = "all",
    organ: str = "all",
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    stmt = select(KnowledgeEntry).order_by(KnowledgeEntry.id.desc())
    if status != "all":
        stmt = stmt.where(KnowledgeEntry.status == status)
    if organ != "all":
        stmt = stmt.where(KnowledgeEntry.organ == organ)
    return [KnowledgeEntryOut.model_validate(item) for item in db.scalars(stmt).all()]


@app.post("/api/knowledge", response_model=KnowledgeEntryOut, status_code=201)
def create_knowledge_entry(
    payload: KnowledgeEntryCreate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    emb = maybe_compute_embedding(f"{payload.title} {' '.join(payload.question_patterns)} {payload.content}")
    entry = KnowledgeEntry(
        category=payload.category,
        organ=payload.organ,
        title=payload.title,
        question_patterns=payload.question_patterns,
        tags=payload.tags,
        content=payload.content,
        boundaries=payload.boundaries,
        related_rule_ids=payload.related_rule_ids,
        status=payload.status,
        source_type="manual",
        approved_by_id=nurse.id if payload.status == "approved" else None,
        version=1,
        embedding=emb,
    )
    db.add(entry)
    db.flush()
    for rule_id in payload.related_rule_ids:
        add_memory_link(
            db,
            patient_id=None,
            source_type="knowledge_entry",
            source_id=entry.id,
            relation="linked_rule",
            target_type="medical_rule",
            target_id=rule_id,
            evidence={"title": entry.title},
        )
    db.commit()
    db.refresh(entry)
    return KnowledgeEntryOut.model_validate(entry)


@app.patch("/api/knowledge/{entry_id}", response_model=KnowledgeEntryOut)
def update_knowledge_entry(
    entry_id: int,
    payload: KnowledgeEntryUpdate,
    nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    entry = db.get(KnowledgeEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "未找到知识卡片")
    if payload.status is not None:
        entry.status = payload.status
        if payload.status == "approved":
            entry.approved_by_id = nurse.id
    text_changed = False
    if payload.category is not None:
        entry.category = payload.category
    if payload.organ is not None:
        entry.organ = payload.organ
        text_changed = True
    if payload.title is not None:
        entry.title = payload.title
        text_changed = True
    if payload.content is not None:
        entry.content = payload.content
        entry.version = (entry.version or 1) + 1
        text_changed = True
    if payload.boundaries is not None:
        entry.boundaries = payload.boundaries
    if payload.tags is not None:
        entry.tags = payload.tags
        text_changed = True
    if payload.endorse:
        entry.approved_by_id = nurse.id
        entry.status = "approved"
        if entry.source_type in {"l4_ai_self_learned", "report_l4_self_learned"}:
            entry.source_type = "l4_nurse_endorsed"
    if text_changed or not entry.embedding:
        new_emb = maybe_compute_embedding(
            f"{entry.title} {' '.join(entry.question_patterns or [])} {' '.join(entry.tags or [])} {entry.content}"
        )
        if new_emb is not None:
            entry.embedding = new_emb
    entry.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(entry)
    return KnowledgeEntryOut.model_validate(entry)


@app.get("/api/memory-graph", response_model=list[MemoryLinkOut])
def get_memory_graph(
    node_type: str | None = None,
    node_id: str | None = None,
    _nurse: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    """查询脱敏后的 L3 知识治理与规则血缘关联边（严格过滤患者私密对话与 L2 记忆节点）。"""
    links = get_provenance_links(db, node_type=node_type, node_id=node_id)
    public_relations = {"report_triggers_learning", "l4_self_learned", "l4_inspires", "promoted_to", "linked_rule", "refers_to"}
    filtered = [
        item
        for item in links
        if item.relation in public_relations
        and item.source_type != "patient_memory"
        and item.target_type != "patient_memory"
        and item.source_type != "chat_message"
    ]
    return [MemoryLinkOut.model_validate(item) for item in filtered]


@app.get("/api/reports/{report_id}/patient-explanation", response_model=ReportExplanationOut)
async def get_report_patient_explanation(
    report_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """获取患者观看版通俗报告解读（对照原报告，医学知识来源于 Agent 记忆，盲区自动转护士核实）。"""
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")
    ensure_patient_access(db, user, report.patient_id)
    record = await run_in_threadpool(get_or_create_report_explanation, db, report_id=report_id, force_regenerate=False)
    return ReportExplanationOut.model_validate(record)


@app.post("/api/reports/{report_id}/patient-explanation/regenerate", response_model=ReportExplanationOut)
async def regenerate_report_patient_explanation(
    report_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """基于最新 Agent 记忆（含护士新沉淀的知识卡片）重新生成患者观看版通俗解读。"""
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")
    ensure_patient_access(db, user, report.patient_id)
    record = await run_in_threadpool(get_or_create_report_explanation, db, report_id=report_id, force_regenerate=True)
    return ReportExplanationOut.model_validate(record)


@app.post("/api/reports/{report_id}/ask-nurse", response_model=TicketBriefOut, status_code=201)
def ask_nurse_about_report(
    report_id: int,
    payload: ReportAskNurseRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """患者/家属在阅读通俗版报告时，遇到不明白的词句一键发起护士核实工单。"""
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(404, "未找到报告")
    ensure_patient_access(db, user, report.patient_id)
    ticket = create_report_nurse_question(
        db,
        report_id=report_id,
        user=user,
        question=payload.question,
        organ=payload.organ,
        excerpt=payload.excerpt,
    )
    return TicketBriefOut(
        id=ticket.id,
        ticket_type=ticket.ticket_type,
        priority=ticket.priority,
        status=ticket.status,
        is_new=True,
        question_for_nurse=ticket.question_for_nurse,
    )


@app.get("/api/patients/{patient_id}/followup-assessment", response_model=FollowUpAssessmentOut)
async def get_patient_followup_assessment(
    patient_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """加载患者首页面板的 Agent 规则库复查判定快照（若暂无快照则自动评估一次）。"""
    ensure_patient_access(db, user, patient_id)
    snap = await run_in_threadpool(get_latest_followup_assessment, db, patient_id=patient_id, auto_compute=True, settings=replace(get_settings(), llm_provider="disabled"))
    if snap is None:
        raise HTTPException(404, "暂无复查评估记录")
    out = FollowUpAssessmentOut.model_validate(snap)
    if user.role != "nurse":
        out = out.model_copy(update={"risk_tier":"uncertain", "needs_followup":"monitor_or_nurse_confirm",
            "headline":"候选评估等待护士复核", "summary":"未经复核的候选仅供护理团队参考，请查看已发布的正式随访安排。",
            "recommended_action":"在我的复查中查看护士已确认的项目、日期和办理步骤；暂无任务时请等待护士确认。",
            "matched_rules":[], "organ_statuses":{}, "unknown_gaps":[], "ticket_ids":[]})
    return out


@app.post("/api/patients/{patient_id}/followup-assessment/refresh", response_model=FollowUpAssessmentOut)
async def refresh_patient_followup_assessment(
    patient_id: int,
    user: UserAccount = Depends(require_roles("nurse")),
    db: Session = Depends(get_db),
):
    """手动触发基于规则库危险程度准则的复查评估刷新（新报告入库也会自动触发）。"""
    ensure_patient_access(db, user, patient_id)
    snap = await run_in_threadpool(evaluate_patient_followup, db, patient_id=patient_id, settings=replace(get_settings(), llm_provider="disabled"))
    return FollowUpAssessmentOut.model_validate(snap)
