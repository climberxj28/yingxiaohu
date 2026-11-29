"""体检批量入库与同一报告的连续页面扫描；不按检查方式重新分组。"""
import hashlib
from datetime import date
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, BackgroundTasks
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from .auth import get_current_user, require_roles, ensure_patient_access
from .database import get_db
from .config import get_settings
from .models import Report, UserAccount
from .schemas import ManualReportCreate, ReportOriginalFileRef
from .examination_models import Examination, ExaminationReport, ReportPage, UploadAsset, ExaminationSubmission
from .examination_service import ensure_examination_membership, examination_summary, reports_for_exam
from .services.manual_workflow import create_manual_report
from .services.ocr_service import extract_document_text, OcrExtractionResult, OcrInputError
from .services.report_parser import build_ocr_scan_draft

router=APIRouter(prefix="/api",tags=["体检与连续页报告"])

class BatchReport(BaseModel):
    model_config=ConfigDict(extra="forbid")
    report:ManualReportCreate
    original_files:list[ReportOriginalFileRef]=Field(default_factory=list,max_length=20)

class ExaminationCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    request_id:str=Field(min_length=8,max_length=64,pattern=r"^[a-zA-Z0-9_-]+$")
    exam_date:date
    reports:list[BatchReport]=Field(min_length=1,max_length=12)

    @field_validator("exam_date")
    @classmethod
    def plausible_date(cls,value):
        if value<date(1900,1,1) or value>date.today():raise ValueError("体检日期应在1900年至今天之间")
        return value

@router.post('/reports/scan-pages')
async def scan_pages(files:Annotated[list[UploadFile],File()],user:UserAccount=Depends(require_roles('patient','nurse')),db:Session=Depends(get_db)):
    if not 1<=len(files)<=20:raise HTTPException(422,'每份报告可上传1至20个连续页面文件')
    cfg=get_settings();parts=[];total=0;page_count=0
    for file in files:
        content=await file.read(cfg.max_upload_bytes+1);total+=len(content)
        if len(content)>cfg.max_upload_bytes or total>40*1024*1024:raise HTTPException(413,'单文件最多10MB，每份报告合计最多40MB')
        try:part=await run_in_threadpool(extract_document_text,file.filename or 'page.png',content,cfg)
        except OcrInputError as exc:raise HTTPException(422,str(exc)) from exc
        if page_count+part.page_count>20:raise HTTPException(422,'同一报告合计最多20页，请拆分实际报告')
        parts.append((part,page_count+1));page_count+=part.page_count
    blocks=[block.model_copy(update={"page":block.page+start-1}) for part,start in parts for block in part.blocks]
    figures=[figure.model_copy(update={"page":figure.page+start-1}) for part,start in parts for figure in part.extracted_figures][:6]
    text_content="\n\n".join(f"【第{start}页】\n{part.raw_text}" for part,start in parts)
    kinds={part.source_kind for part,_ in parts}
    combined=OcrExtractionResult(filename=' + '.join(p.filename for p,_ in parts)[:200],
        source_kind='low_text_image' if kinds=={'low_text_image'} else 'native_pdf_text' if kinds=={'native_pdf_text'} else 'ocr_text' if kinds<= {'ocr_text','low_text_image'} else 'mixed_pdf_ocr',
        ocr_engine='continuous-pages',page_count=page_count,raw_text=text_content,blocks=blocks,
        low_confidence_blocks=[b for b in blocks if b.confidence<cfg.ocr_confidence_threshold],extracted_figures=figures,
        original_file=parts[0][0].original_file,min_confidence=min((p.min_confidence for p,_ in parts),default=0),
        avg_confidence=sum(p.avg_confidence for p,_ in parts)/len(parts),warnings=[w for p,_ in parts for w in p.warnings])
    draft=await run_in_threadpool(build_ocr_scan_draft,combined,cfg)
    originals=[]
    for part,start in parts:
        original=part.original_file
        if original:
            originals.append(original.model_dump())
            db.add(UploadAsset(file_id=original.file_id,uploaded_by_id=user.id,details={"file":original.model_dump(),"page_count":part.page_count}))
    db.commit()
    return {**draft.model_dump(),"original_files":originals,"page_spans":[{"page_start":start,"page_count":p.page_count,"filename":p.filename} for p,start in parts]}

def process_examination(bind,report_ids,patient_id):
    from .services.followup_triage_service import evaluate_patient_followup
    from .services.l4_study_service import run_report_driven_learning
    import logging
    try:
        with Session(bind=bind) as db:
            evaluate_patient_followup(db,patient_id=patient_id,trigger_report_id=report_ids[-1])
            for report_id in report_ids:run_report_driven_learning(db,report_id=report_id)
    except Exception:
        logging.getLogger('uvicorn.error').exception('体检后台分析未完成，保留资料待护士核实')

@router.post('/patients/{patient_id}/examinations',status_code=201)
def submit_examination(patient_id:int,payload:ExaminationCreate,background:BackgroundTasks,user:UserAccount=Depends(require_roles('patient','nurse')),db:Session=Depends(get_db)):
    ensure_patient_access(db,user,patient_id,allow_family=False)
    db.execute(text('BEGIN IMMEDIATE'))
    mark=hashlib.sha256(payload.model_dump_json().encode()).hexdigest()
    prior=db.get(ExaminationSubmission,payload.request_id)
    if prior:
        if prior.patient_id!=patient_id or prior.fingerprint!=mark:raise HTTPException(409,'提交编号已使用，不能用于不同资料')
        return {"examination_id":prior.examination_id,"report_ids":prior.report_ids,"replayed":True}
    # 所有文件归属先验证，再进行一次事务入库，失败不会留下半次体检。
    for item in payload.reports:
        seen=set()
        for original in item.original_files:
            asset=db.get(UploadAsset,original.file_id)
            if not asset or asset.uploaded_by_id!=user.id or asset.details.get('file')!=original.model_dump():raise HTTPException(403,'原报告文件不属于当前上传者，请重新扫描')
            if original.file_id in seen:raise HTTPException(422,'同一报告不能重复添加同一页面文件')
            seen.add(original.file_id)
    exam=db.scalar(select(Examination).where(Examination.patient_id==patient_id,Examination.exam_date==payload.exam_date))
    if not exam:
        exam=Examination(patient_id=patient_id,exam_date=payload.exam_date);db.add(exam);db.flush()
    ids=[]
    try:
        for item in payload.reports:
            report=create_manual_report(db,patient_id,item.report,submitter=user,commit=False)
            ids.append(report.id);db.add(ExaminationReport(report_id=report.id,examination_id=exam.id))
            offset=1
            for index,original in enumerate(item.original_files):
                asset=db.get(UploadAsset,original.file_id);count=asset.details['page_count']
                db.add(ReportPage(report_id=report.id,position=index+1,page_start=offset,page_count=count,original_file=original.model_dump()));offset+=count
            if item.original_files:report.evidence={**report.evidence,"original_files":[o.model_dump() for o in item.original_files],"page_order":"user_selected_order"}
        db.add(ExaminationSubmission(request_id=payload.request_id,patient_id=patient_id,examination_id=exam.id,fingerprint=mark,report_ids=ids))
        db.commit()
    except Exception:
        db.rollback();raise
    background.add_task(process_examination,db.get_bind(),ids,patient_id)
    return {"examination_id":exam.id,"report_ids":ids,"replayed":False}

@router.get('/patients/{patient_id}/examinations')
def list_examinations(patient_id:int,user:UserAccount=Depends(get_current_user),db:Session=Depends(get_db)):
    ensure_patient_access(db,user,patient_id)
    db.execute(text('BEGIN IMMEDIATE'))
    ensure_examination_membership(db,patient_id)
    exams=list(db.scalars(select(Examination).where(Examination.patient_id==patient_id).order_by(Examination.exam_date.desc(),Examination.id.desc())))
    result=[examination_summary(db,exam,user) for exam in exams]
    db.commit()
    return result

@router.get('/reports/{report_id}/pages')
def report_pages(report_id:int,user:UserAccount=Depends(get_current_user),db:Session=Depends(get_db)):
    report=db.get(Report,report_id)
    if not report:raise HTTPException(404,'未找到报告')
    ensure_patient_access(db,user,report.patient_id)
    return [{"position":p.position,"page_start":p.page_start,"page_count":p.page_count,"original_file":p.original_file} for p in db.scalars(select(ReportPage).where(ReportPage.report_id==report_id).order_by(ReportPage.position))]
