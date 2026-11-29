import hashlib
import json
from datetime import timezone
from fastapi import HTTPException
from sqlalchemy import select, text
from ..advice_models import FollowupAdvice, AdviceReview
from ..models import Report, Review, FollowUpAssessmentSnapshot, utc_now
from .auto_association import prepare_associations, confirm_report_associations
from .knowledge_rules_v11 import load_v11_rules
from ..followup_scope import is_target_finding, SCOPE_VERSION


def fingerprint(report, organ):
    findings = [f for f in report.findings if f.organ == organ and is_target_finding(f)]
    facts = [SCOPE_VERSION,report.id,report.exam_date.isoformat(),report.modality,report.source_text,
             [[f.id,f.location,f.finding_type,f.size_mm,f.source_text,f.evidence] for f in findings],
             load_v11_rules().model_dump(),
             [[r.id,r.action] for r in report.reviews if r.action=="association_corrected"]]
    return hashlib.sha256(json.dumps(facts,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def _draft(snapshot, report, organ):
    if snapshot and not snapshot.retrieval_mode.endswith(SCOPE_VERSION):
        snapshot = None
    status = (snapshot.organ_statuses or {}).get(organ, {}) if snapshot else {}
    if status.get("latest_report_id") != report.id:
        status = {}
    references = [item for item in (snapshot.matched_rules if snapshot else []) if item.get("organ") == organ]
    rules = load_v11_rules()
    native = [rule for rule in rules.rules if any(ref.get("rule_id")==rule.id for ref in references)]
    color = status.get("color_level", "unclassified")
    interval = status.get("recommended_interval", "")
    # 只采用已有 Agent/规则检索的结果，不按颜色自行猜三个月或一年。
    if not status or not references or color not in {"red","yellow","blue","green"}:
        color = "unclassified"
        project = frequency = ""
    else:
        project = status.get("followup_project", "") or next((r.recommended_action for r in native if r.recommended_action), "")
        frequency = interval
    return {"project":project,"frequency":frequency,"explanation":status.get("summary", "报告已上传，正在等待 Agent 整理随访建议。"),
            "color_level":color,"rule_version":snapshot.rule_version if snapshot else rules.package_version,
            "references":references,"agent_generated":True,"llm_executed":bool(snapshot and snapshot.llm_executed),
            "needs_verification":color=="unclassified","rule_approval":False}


def sync_advice(db, patient_id):
    prepare_associations(db, patient_id)
    reports = list(db.scalars(select(Report).where(Report.patient_id==patient_id).order_by(Report.exam_date.desc(),Report.id.desc())))
    latest = {}
    for report in reports:
        for finding in report.findings:
            if not is_target_finding(finding):
                continue
            latest.setdefault(finding.organ, report)
    snapshots = list(db.scalars(select(FollowUpAssessmentSnapshot).where(FollowUpAssessmentSnapshot.patient_id==patient_id).order_by(FollowUpAssessmentSnapshot.id.desc())))
    current = []
    for organ, report in latest.items():
        mark = fingerprint(report, organ)
        advice = db.scalar(select(FollowupAdvice).where(FollowupAdvice.patient_id==patient_id,FollowupAdvice.report_id==report.id,FollowupAdvice.organ==organ,FollowupAdvice.fingerprint==mark))
        correction = db.scalar(select(Review).where(Review.report_id==report.id,Review.action.in_(["finding_corrected","association_corrected"])).order_by(Review.created_at.desc()))
        snapshot = next((s for s in snapshots if (s.organ_statuses or {}).get(organ,{}).get("latest_report_id")==report.id and (not correction or s.created_at.replace(tzinfo=None)>correction.created_at.replace(tzinfo=None))),None)
        draft = _draft(snapshot, report, organ)
        if advice is None:
            advice = FollowupAdvice(patient_id=patient_id,report_id=report.id,organ=organ,fingerprint=mark,draft=draft)
            db.add(advice);db.flush()
        elif advice.status == "pending":
            advice.draft = draft
        current.append(advice)
    db.flush()
    return current


def serialize_advice(db, advice, role):
    report = db.get(Report,advice.report_id)
    confirmed = advice.status == "confirmed"
    draft = advice.draft or {}
    fields = {key:getattr(advice,key) if confirmed else draft.get(key,"") for key in ["project","frequency","explanation","color_level"]}
    # 灰色是审核状态，不作为第五种临床等级。候选颜色仅护士可见。
    if not confirmed and role != "nurse":
        fields["color_level"] = "unclassified"
    result = {"id":advice.id,"patient_id":advice.patient_id,"report_id":advice.report_id,"organ":advice.organ,
              "report_date":report.exam_date,"status":advice.status,**fields,"confirmed_at":advice.confirmed_at.replace(tzinfo=timezone.utc) if advice.confirmed_at else None,
              "reviewer_id":advice.reviewer_id,"agent_generated":True,
              "attribution":"影小护 Agent 依据报告与规则库生成"+(" · 护士修订确认" if confirmed and any(fields[k]!=draft.get(k) for k in fields) else " · 护士已确认" if confirmed else " · 待护士确认")}
    if role == "nurse":
        result["draft"] = draft
        result["reviews"] = [{"note":r.note,"before":r.before,"after":r.after,"reviewer_id":r.reviewer_id,"created_at":r.created_at.replace(tzinfo=timezone.utc)} for r in db.scalars(select(AdviceReview).where(AdviceReview.advice_id==advice.id).order_by(AdviceReview.id))]
    return result


def current_advice(db,patient_id,user):
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    current = sync_advice(db,patient_id)
    db.commit()
    return [serialize_advice(db,item,user.role) for item in current]


def confirm_advice(db,advice_id,payload,nurse):
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    advice = db.get(FollowupAdvice,advice_id)
    if advice is None:
        raise HTTPException(404,"未找到随访建议")
    report = db.get(Report,advice.report_id)
    from ..examination_models import ExaminationAdvice, Examination
    from ..examination_service import sync_examination_advice
    membership=db.get(ExaminationAdvice,advice.id)
    current=[row[0] for row in sync_examination_advice(db,db.get(Examination,membership.examination_id))] if membership else sync_advice(db,advice.patient_id)
    if not any(item.id==advice.id for item in current):
        raise HTTPException(409,"这条建议对应旧报告或已变化的资料，请刷新当前建议后再确认")
    before = {key:getattr(advice,key) for key in ["status","project","frequency","explanation","color_level"]}
    after = {"project":payload.project,"frequency":payload.frequency,"explanation":payload.explanation,"color_level":payload.color_level,"status":"confirmed"}
    if before == after and report.review_status == "information_checked":
        raise HTTPException(409,"该建议已确认，无需重复提交")
    report.review_status = "information_checked"
    confirm_report_associations(db,report,nurse,payload.note)
    db.add(Review(report_id=report.id,reviewer_id=nurse.id,action="information_checked",note=payload.note,
        review_status="information_checked",evidence={"scope":"report_and_auto_associations","advice_id":advice.id,"rule_approval":False}))
    db.add(Review(report_id=report.id,reviewer_id=nurse.id,action="followup_advice_confirmed",note=f"{payload.project}；{payload.frequency}。{payload.note}",
        review_status="information_checked",evidence={"advice_id":advice.id,"color_level":payload.color_level,"rule_approval":False}))
    for key,value in after.items():
        setattr(advice,key,value)
    advice.reviewer_id = nurse.id;advice.confirmed_at = utc_now()
    db.add(AdviceReview(advice_id=advice.id,reviewer_id=nurse.id,before=before,after=after,note=payload.note))
    db.commit()
    return serialize_advice(db,advice,nurse.role)
