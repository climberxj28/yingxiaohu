import hashlib
import re
from datetime import timezone
from sqlalchemy import select
from .examination_models import Examination, ExaminationReport, ReportPage, ExaminationAdvice, ExaminationFollowupCard
from .models import Report, Finding, FindingLink, FollowUpAssessmentSnapshot
from .advice_models import FollowupAdvice
from .followup_scope import is_target_finding
from .services.followup_advice import fingerprint, _draft, serialize_advice
from .services.auto_association import prepare_associations

PRIORITY={"green":1,"blue":2,"yellow":3,"red":4}
AXES=["lung","thyroid","breast","liver","kidney"]

def ensure_examination_membership(db,patient_id):
    for report in db.scalars(select(Report).where(Report.patient_id==patient_id).order_by(Report.id)):
        if db.get(ExaminationReport,report.id):continue
        exam=db.scalar(select(Examination).where(Examination.patient_id==patient_id,Examination.exam_date==report.exam_date))
        if not exam:
            exam=Examination(patient_id=patient_id,exam_date=report.exam_date);db.add(exam);db.flush()
        db.add(ExaminationReport(report_id=report.id,examination_id=exam.id));db.flush()

def reports_for_exam(db,exam_id):
    return list(db.scalars(select(Report).join(ExaminationReport,ExaminationReport.report_id==Report.id).where(ExaminationReport.examination_id==exam_id).order_by(Report.id)))

def safe_draft(snapshot,report,organ):
    draft=_draft(snapshot,report,organ)
    # 规则用于生成可追溯草案；审核门槛针对个体建议，不清空已有候选。
    draft["agent_proposal"]={key:draft.get(key) for key in ("project","frequency","color_level","explanation")}
    return draft

def sync_examination_advice(db,exam):
    prepare_associations(db,exam.patient_id)
    snapshots=list(db.scalars(select(FollowUpAssessmentSnapshot).where(FollowUpAssessmentSnapshot.patient_id==exam.patient_id).order_by(FollowUpAssessmentSnapshot.id.desc())))
    result=[]
    for report in reports_for_exam(db,exam.id):
        findings=[f for f in report.findings if is_target_finding(f)]
        for finding in findings:
            mark=hashlib.sha256(f"exam-lesion-v1:{fingerprint(report,finding.organ)}:{finding.id}".encode()).hexdigest()
            advice=db.scalar(select(FollowupAdvice).where(FollowupAdvice.patient_id==exam.patient_id,FollowupAdvice.report_id==report.id,FollowupAdvice.organ==finding.organ,FollowupAdvice.fingerprint==mark))
            if not advice and sum(f.organ==finding.organ for f in findings)==1:
                legacy=db.scalar(select(FollowupAdvice).where(FollowupAdvice.patient_id==exam.patient_id,FollowupAdvice.report_id==report.id,FollowupAdvice.organ==finding.organ,FollowupAdvice.fingerprint==fingerprint(report,finding.organ)))
                if legacy:
                    membership=db.get(ExaminationAdvice,legacy.id)
                    if not membership:
                        db.add(ExaminationAdvice(advice_id=legacy.id,examination_id=exam.id,finding_id=finding.id))
                        advice=legacy
                    elif membership.finding_id==finding.id:advice=legacy
            snapshot=next((s for s in snapshots if (s.organ_statuses or {}).get(finding.organ,{}).get("latest_report_id")==report.id),None)
            draft=safe_draft(snapshot,report,finding.organ)
            if not advice:
                advice=FollowupAdvice(patient_id=exam.patient_id,report_id=report.id,organ=finding.organ,fingerprint=mark,draft=draft)
                db.add(advice);db.flush()
                db.add(ExaminationAdvice(advice_id=advice.id,examination_id=exam.id,finding_id=finding.id))
            elif advice.status=="pending":advice.draft=draft
            result.append((advice,finding,report))
    db.flush()
    return result

def examination_summary(db,exam,user):
    reports=reports_for_exam(db,exam.id)
    card=db.scalar(select(ExaminationFollowupCard).where(ExaminationFollowupCard.examination_id==exam.id))
    if not card:
        card=ExaminationFollowupCard(examination_id=exam.id);db.add(card);db.flush()
    rows=[]
    for advice,finding,report in sync_examination_advice(db,exam):
        data=serialize_advice(db,advice,user.role)
        link=db.scalar(select(FindingLink).where(FindingLink.finding_id==finding.id))
        grade_pattern={"lung":r"Lung[- ]?RADS\s*(?:v[0-9.]+)?\s*([0-4][ABX]?)","thyroid":r"(?:C[- ]?)?TI[- ]?RADS\s*([1-6][ABC]?)","breast":r"BI[- ]?RADS\s*([0-6][ABC]?)","kidney":r"Bosniak\s*(IIF|III|IV|II|I|[1-4]F?)"}.get(finding.organ)
        grade=re.search(grade_pattern,finding.source_text,re.I) if grade_pattern else None
        data['source_medical_grade']=grade.group(0) if grade else None
        data.update(finding_id=finding.id,location=finding.location,finding_type=finding.finding_type,size_mm=finding.size_mm,
            report_title=report.title,report_review_status=report.review_status,track_id=link.track_id if link else None,
            association_status=link.review_status if link else "ambiguous",source_text=finding.source_text)
        # 草案候选的优先级不能成为患者的已确认等级。
        if advice.status!="confirmed":
            data['status']="pending"
            if user.role!="nurse":data['color_level']="unclassified"
        elif report.review_status!="information_checked":
            data.update(status="pending",color_level="unclassified",project="",frequency="")
            data['explanation']="报告已转为待核对，历史确认保留，当前安排等待护士重新核实。"
        rows.append(data)
    confirmed=[row for row in rows if row["status"]=="confirmed" and row["color_level"] in PRIORITY]
    known=max((r["color_level"] for r in confirmed),key=lambda c:PRIORITY[c],default="unclassified")
    complete=bool(rows) and len(confirmed)==len(rows)
    radar={}
    for organ in AXES:
        own=[r for r in rows if r["organ"]==organ]
        if own and all(r["status"]=="confirmed" and r["color_level"] in PRIORITY for r in own):
            radar[organ]=max((r["color_level"] for r in own),key=lambda c:PRIORITY[c])
    return {"id":exam.id,"patient_id":exam.patient_id,"exam_date":exam.exam_date,"report_ids":[r.id for r in reports],
        "card":{"id":card.id,"status":"confirmed" if complete else "pending" if rows else "draft",
                "priority":known if complete else "unclassified","confirmed_priority":known,"items":rows,
                "pending_report_ids":[r.id for r in reports if r.review_status!="information_checked"]},
        "radar":radar,"radar_axes":AXES,"radar_scale":["green","blue","yellow","red"],
        "notice":"雷达图仅表达已确认的统一随访工作优先级；不表示健康分数、患病概率或不同医学分级的数值比较。"}
