from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from .auth import ensure_patient_access, get_current_user, require_roles
from .database import get_db
from .followup_scope import is_target_finding, SCOPE_NOTICE
from .models import UserAccount, Finding, FindingLink, LesionTrack, Review, Report, Patient
from .services.auto_association import association_records
from .services.followup_advice import current_advice, confirm_advice
from .services.followup_triage_service import evaluate_patient_followup

router=APIRouter(prefix="/api",tags=["自动病灶追踪与随访建议卡"])


class AdviceConfirmation(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    project:str=Field(min_length=2,max_length=1000)
    frequency:str=Field(min_length=2,max_length=500)
    explanation:str=Field(min_length=2,max_length=1500)
    color_level:Literal["red","yellow","blue","green"]
    note:str=Field(min_length=5,max_length=1000)
    report_and_associations_checked:Literal[True]


class AssociationCorrection(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    track_id:int|None=Field(default=None,gt=0)
    note:str=Field(min_length=5,max_length=1000)


@router.get('/patients/{patient_id}/lesion-tracking')
def tracking(patient_id:int,nurse:UserAccount=Depends(require_roles('nurse')),db:Session=Depends(get_db)):
    ensure_patient_access(db,nurse,patient_id)
    return association_records(db,patient_id)


@router.post('/findings/{finding_id}/tracking-correction')
def correct_tracking(finding_id:int,payload:AssociationCorrection,nurse:UserAccount=Depends(require_roles('nurse')),db:Session=Depends(get_db)):
    if db.get_bind().dialect.name == 'sqlite':
        db.execute(text('BEGIN IMMEDIATE'))
    finding=db.get(Finding,finding_id)
    if finding is None:raise HTTPException(404,'未找到观察')
    if not is_target_finding(finding):raise HTTPException(422,SCOPE_NOTICE)
    report=finding.report
    if report.review_status!='information_checked':raise HTTPException(409,'请先核对原报告，再更正关联')
    link=db.scalar(select(FindingLink).where(FindingLink.finding_id==finding_id))
    before={'track_id':link.track_id,'evidence':link.evidence,'method':link.match_method} if link else None
    if payload.track_id:
        track=db.get(LesionTrack,payload.track_id)
        if not track or track.patient_id!=report.patient_id or track.organ!=finding.organ:raise HTTPException(422,'目标轨迹不属于该患者或器官')
        if any(p.finding.report_id==report.id and p.finding_id!=finding_id for p in track.links):raise HTTPException(409,'同一报告已有观察属于目标轨迹')
    else:
        track=LesionTrack(patient_id=report.patient_id,organ=finding.organ,location=finding.location,label=f'{finding.location} · {finding.finding_type}',review_status='information_checked',source_text=finding.source_text,evidence={'nurse_id':nurse.id,'note':payload.note})
        db.add(track);db.flush()
    if link and track.id==link.track_id:raise HTTPException(409,'观察已在该轨迹中')
    if not link:
        link=FindingLink(finding_id=finding.id,track_id=track.id)
        db.add(link)
    link.track_id=track.id;link.review_status='association_confirmed';link.match_method='nurse_corrected';link.source_text=finding.source_text
    link.evidence={'prior_association':before,'note':payload.note,'reviewer_id':nurse.id,'medical_approval':False}
    db.add(Review(report_id=report.id,finding_id=finding.id,reviewer_id=nurse.id,action='association_corrected',note=payload.note,source_text=finding.source_text,review_status='association_confirmed',evidence={'before':before,'track_id':track.id}))
    db.commit()
    return {'track_id':track.id,'notice':'关联已更正，原关联依据已保存在审核记录中。'}


@router.get('/followup-advice/work-queue')
def work_queue(nurse:UserAccount=Depends(require_roles('nurse')),db:Session=Depends(get_db)):
    from .examination_models import Examination
    from .examination_service import ensure_examination_membership, examination_summary
    db.execute(text('BEGIN IMMEDIATE'))
    result=[]
    for patient in db.scalars(select(Patient).order_by(Patient.id)):
        ensure_examination_membership(db,patient.id)
        for exam in db.scalars(select(Examination).where(Examination.patient_id==patient.id).order_by(Examination.exam_date.desc())):
            result.extend({**item,'patient_name':patient.display_name,'examination_id':exam.id} for item in examination_summary(db,exam,nurse)['card']['items'])
    db.commit()
    return result


@router.get('/patients/{patient_id}/followup-advice')
def get_advice(patient_id:int,user:UserAccount=Depends(get_current_user),db:Session=Depends(get_db)):
    ensure_patient_access(db,user,patient_id)
    return current_advice(db,patient_id,user)


@router.post('/patients/{patient_id}/followup-advice/refresh')
async def refresh_advice(patient_id:int,nurse:UserAccount=Depends(require_roles('nurse')),db:Session=Depends(get_db)):
    ensure_patient_access(db,nurse,patient_id)
    await run_in_threadpool(evaluate_patient_followup,db,patient_id=patient_id)
    return current_advice(db,patient_id,nurse)


@router.post('/followup-advice/{advice_id}/confirm')
def approve(advice_id:int,payload:AdviceConfirmation,nurse:UserAccount=Depends(require_roles('nurse')),db:Session=Depends(get_db)):
    return confirm_advice(db,advice_id,payload,nurse)
