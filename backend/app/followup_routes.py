import asyncio
from datetime import timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from .auth import ensure_patient_access, get_current_user, require_roles
from .database import get_db, SessionLocal
from .followup_models import FollowUpCandidate, FollowUpPlan
from .followup_schemas import PublishPlan, PlanAction
from .models import FollowUpTask, Patient, UserAccount
from .services.followup_workflow import build_candidate, publish_plan, action_plan, task_dict, generate_reminders, candidate_stale

router = APIRouter(prefix="/api", tags=["随访闭环"])


def candidate_dict(db, candidate):
    return {"id":candidate.id,"patient_id":candidate.patient_id,"report_id":candidate.report_id,
            "rule_version":candidate.rule_version,"details":candidate.details,"created_at":candidate.created_at.replace(tzinfo=timezone.utc),
            "stale":candidate_stale(db,candidate)}


@router.get("/patients/{patient_id}/followup-candidates/latest")
def latest_candidate(patient_id:int,nurse:UserAccount=Depends(require_roles("nurse")),db:Session=Depends(get_db)):
    ensure_patient_access(db,nurse,patient_id)
    candidate=db.scalar(select(FollowUpCandidate).where(FollowUpCandidate.patient_id==patient_id).order_by(FollowUpCandidate.id.desc()).limit(1))
    return candidate_dict(db,candidate) if candidate else None


@router.post("/patients/{patient_id}/followup-candidates",status_code=201)
def create_candidate(patient_id:int,nurse:UserAccount=Depends(require_roles("nurse")),db:Session=Depends(get_db)):
    return candidate_dict(db,build_candidate(db,patient_id,nurse))


@router.post("/patients/{patient_id}/followup-plans",status_code=201)
def publish(patient_id:int,payload:PublishPlan,nurse:UserAccount=Depends(require_roles("nurse")),db:Session=Depends(get_db)):
    task=publish_plan(db,patient_id,payload,nurse)
    return task_dict(db,task)


@router.post("/followup-tasks/{task_id}/actions")
def update_task(task_id:int,payload:PlanAction,user:UserAccount=Depends(get_current_user),db:Session=Depends(get_db)):
    task=action_plan(db,task_id,payload,user)
    return task_dict(db,task)


@router.get("/followup/work-queue")
def queue(nurse:UserAccount=Depends(require_roles("nurse")),db:Session=Depends(get_db)):
    generate_reminders(db)
    tasks=list(db.scalars(select(FollowUpTask).join(FollowUpPlan,FollowUpPlan.task_id==FollowUpTask.id).order_by(FollowUpTask.id.desc())))
    return [{**task_dict(db,t),"patient_name":db.get(Patient,t.patient_id).display_name} for t in tasks]


def reminder_scan():
    with SessionLocal() as db:
        generate_reminders(db)


async def reminder_loop():
    import logging
    while True:
        try:
            await asyncio.to_thread(reminder_scan)
        except Exception:
            logging.getLogger(__name__).exception("本地随访提醒扫描失败，下一轮重试")
        await asyncio.sleep(60)
