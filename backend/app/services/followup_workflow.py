"""规则条件候选 → 护士个体复核 → 正式任务 → 结果核对的本地闭环。"""
import calendar
import hashlib
import json
from datetime import date, datetime, timezone, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..auth import ensure_patient_access
from ..followup_scope import is_target_finding
from ..followup_models import FollowUpCandidate, FollowUpPlan, FollowUpEvent, FollowUpReminder
from ..followup_schemas import PublishPlan, PlanAction
from ..models import FollowUpTask, Report, FindingLink, LesionTrack, Review, UserAccount
from .rule_catalog import load_catalog, evaluate, GroupCondition

ACTIVE = {"published", "scheduled", "performed", "result_submitted"}


def rule_digest():
    return hashlib.sha256(load_catalog().model_dump_json().encode()).hexdigest()


def candidate_stale(db, candidate):
    return candidate.fingerprint != _fingerprint(db, candidate.patient_id) or candidate.details.get("rule_digest") != rule_digest()


def today() -> date:
    return datetime.now(timezone(timedelta(hours=8))).date()


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def _lock(db):
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))


def _reports(db, patient_id):
    return list(db.scalars(select(Report).where(Report.patient_id == patient_id).options(selectinload(Report.findings)).order_by(Report.exam_date.desc(), Report.id.desc())))


def _fingerprint(db, patient_id):
    records = [[r.id, r.exam_date.isoformat(), r.review_status, r.source_text,
                [[f.id, f.organ, f.location, f.finding_type, f.size_mm, f.source_text, f.evidence] for f in r.findings]] for r in _reports(db, patient_id)]
    links = list(db.execute(select(FindingLink.finding_id, FindingLink.track_id, FindingLink.review_status).join(LesionTrack).where(LesionTrack.patient_id == patient_id).order_by(FindingLink.id)))
    return hashlib.sha256(json.dumps([records, [list(x) for x in links]], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _fields(condition):
    if isinstance(condition, GroupCondition):
        return {field for child in condition.conditions for field in _fields(child)}
    return {condition.field}


def build_candidate(db: Session, patient_id: int, nurse: UserAccount, *, commit=True):
    ensure_patient_access(db, nurse, patient_id)
    reports = _reports(db, patient_id)
    if not reports:
        raise HTTPException(409, "请先上传报告，再生成候选评估")
    latest = reports[0]
    catalog = load_catalog()
    findings = []
    for finding in latest.findings:
        if not is_target_finding(finding):
            continue
        # 已提取的观察条数不等于结节总数，“多发、仅描述最大者”不得推成单发。
        facts = {"organ": finding.organ, "context.modality": latest.modality}
        kind = finding.evidence.get("measurement_kind")
        if finding.evidence.get("source_unit") == "mm":
            facts["measurement.unit"] = "mm"
        if kind == "max_diameter":
            facts["measurement.max_mm"] = finding.size_mm
        elif kind == "mean_diameter":
            facts["measurement.mean_mm"] = finding.size_mm
        elif kind == "solid_component":
            facts["measurement.solid_component_mm"] = finding.size_mm
        # 原文中的“约X mm”不自动当成平均径；未知场景/风险/分类不猜测。
        evidence = {key: finding.source_text for key in facts} if latest.review_status == "information_checked" else {}
        link = db.scalar(select(FindingLink).where(FindingLink.finding_id == finding.id, FindingLink.review_status == "association_confirmed"))
        if link and latest.review_status == "information_checked":
            facts["comparison.same_lesion_confirmed"] = True
            evidence["comparison.same_lesion_confirmed"] = f"已确认关联：轨迹 #{link.track_id}，观察 #{finding.id}"
            prior = [item.finding for item in db.scalars(select(FindingLink).where(FindingLink.track_id == link.track_id, FindingLink.review_status == "association_confirmed"))
                     if item.finding.report.exam_date < latest.exam_date and item.finding.report.review_status == "information_checked"]
            if prior:
                previous = max(prior, key=lambda f:(f.report.exam_date, f.id))
                if previous.report.modality == latest.modality and kind == "mean_diameter" and previous.evidence.get("measurement_kind") == kind and finding.evidence.get("source_unit") == previous.evidence.get("source_unit") == "mm":
                    for key,value in {"comparison.measurements_comparable": True,
                                      "comparison.mean_diameter_delta_mm": round(finding.size_mm-previous.size_mm, 2),
                                      "comparison.within_12_calendar_months": latest.exam_date <= add_months(previous.report.exam_date,12)}.items():
                        facts[key] = value
                        evidence[key] = f"已确认同病灶、同检查方式、均为平均径（mm）。前次报告 #{previous.report_id}：{previous.source_text}；本次报告 #{latest.id}：{finding.source_text}"
        case = SimpleNamespace(facts=facts, evidence=evidence)
        rules = []
        for rule in catalog.rules:
            if rule.organ != finding.organ or rule.kind != "medical" or rule.condition is None:
                continue
            result = evaluate(rule.condition, case)
            if result is False:
                continue
            missing = sorted(field for field in _fields(rule.condition) if field not in facts or field not in evidence)
            rules.append({"rule_id": rule.id, "title": rule.title, "result": "matched" if result is True else "unknown",
                          "missing_fields": missing, "draft_handling": rule.draft_handling,
                          "source_refs": [r.model_dump() for r in rule.source_refs],
                          "lifecycle": rule.lifecycle, "clinical_review_status": rule.clinical_review_status,
                          "enabled": rule.enabled, "scenario": rule.scenario})
        findings.append({"finding_id": finding.id, "organ": finding.organ, "location": finding.location,
                         "size_mm": finding.size_mm, "measurement_kind": kind or "unspecified",
                         "source_text": finding.source_text, "facts": facts, "fact_evidence": evidence, "rules": rules})
    details = {"mode": "nurse_review_candidate", "clinical_execution_enabled": False, "rule_digest": rule_digest(),
               "report_checked": latest.review_status == "information_checked", "findings": findings,
               "sources": [s.model_dump() for s in catalog.sources],
               "notice": "按规则库原条件进行三值求值；缺失为待核实，未命中不表示低风险。规则全部未审核，本记录不生成正式复查日期或患者医嘱。护士须另行记录个体计划依据。"}
    candidate = FollowUpCandidate(patient_id=patient_id, report_id=latest.id, rule_version=catalog.package_version,
                                  fingerprint=_fingerprint(db, patient_id), details=details)
    db.add(candidate)
    db.flush()
    if commit:
        db.commit()
    return candidate


def _event(db, task, actor, action, note, **data):
    db.add(FollowUpEvent(task_id=task.id, actor_id=actor.id, action=action, note=note, data=data))


def _remind(db, task, kind, message):
    if db.scalar(select(FollowUpReminder.id).where(FollowUpReminder.task_id == task.id, FollowUpReminder.kind == kind)):
        return
    try:
        with db.begin_nested():
            db.add(FollowUpReminder(task_id=task.id, kind=kind, message=message))
            db.flush()
    except IntegrityError:
        pass  # 多个读取/后台扫描同时触发时不重复提醒。


def generate_reminders(db: Session, *, on_date: date | None = None):
    day = on_date or today()
    for task in db.scalars(select(FollowUpTask).join(FollowUpPlan, FollowUpPlan.task_id == FollowUpTask.id).where(FollowUpTask.status.in_(ACTIVE))):
        if task.status == "result_submitted" or not task.due_date:
            continue
        if task.status == "performed":
            _remind(db, task, "upload_result", "已登记完成检查，请上传或关联对应的复查报告。")
        elif task.due_date < day:
            _remind(db, task, "overdue", "复查计划已逾期，请登记办理进度或向护理团队说明情况。")
        elif 0 <= (task.due_date - day).days <= 7:
            _remind(db, task, "upcoming", "复查计划将在7天内到期，请查看已确认安排。")
    db.commit()


def publish_plan(db, patient_id, payload: PublishPlan, nurse, *, commit=True, parent_task_id=None):
    ensure_patient_access(db, nurse, patient_id)
    if commit:
        _lock(db)
    candidate = db.get(FollowUpCandidate, payload.candidate_id)
    if candidate is None or candidate.patient_id != patient_id:
        raise HTTPException(422, "候选评估不属于该患者")
    if candidate_stale(db, candidate) or candidate.rule_version != load_catalog().package_version:
        raise HTTPException(409, "报告、关联状态或规则版本已变化，请重新生成候选评估再复核")
    report = db.get(Report, candidate.report_id)
    if report.review_status != "information_checked":
        raise HTTPException(409, "请先完成触发报告的信息核对")
    if payload.anchor_date != report.exam_date:
        raise HTTPException(422, "起算日期应为依据报告的检查日期，请核对报告")
    if payload.anchor_date > today():
        raise HTTPException(422, "依据报告的检查日期不能晚于今天")
    due = payload.due_date
    if payload.interval_months:
        calculated = add_months(payload.anchor_date, payload.interval_months)
        if due and due != calculated:
            raise HTTPException(422, "计划日期与起算日期加日历月不一致")
        due = calculated
    if not due or due < payload.anchor_date:
        raise HTTPException(422, "请填写有效的计划日期或日历月间隔")
    if due < today() and not payload.allow_past_due:
        raise HTTPException(422, "计划日期已过去；若是历史补录，请明确勾选历史计划确认，否则请修改日期")
    start = payload.window_start or due
    if start < payload.anchor_date or start > due:
        raise HTTPException(422, "计划时间窗口起止顺序有误")
    for track_id in payload.track_ids:
        track = db.get(LesionTrack, track_id)
        if track is None or track.patient_id != patient_id:
            raise HTTPException(422, "计划中包含不属于该患者的病灶轨迹")
        if not db.scalar(select(FindingLink.id).where(FindingLink.track_id == track_id, FindingLink.review_status == "association_confirmed")):
            raise HTTPException(409, "所选病灶轨迹尚无已确认观察，请先核对关联")
    existing = db.scalar(select(FollowUpTask).join(FollowUpPlan, FollowUpPlan.task_id == FollowUpTask.id).where(
        FollowUpTask.patient_id == patient_id, FollowUpTask.status.in_(ACTIVE), FollowUpPlan.report_id == report.id))
    if existing:
        raise HTTPException(409, "该报告已有进行中的复查计划，请在同一计划中合并处理，避免重复发布")
    task = FollowUpTask(patient_id=patient_id, title=payload.title, description=payload.instructions,
                        status="published", review_status="plan_confirmed", due_date=due,
                        rule_version=candidate.rule_version, source_text=report.source_text,
                        evidence={"candidate_id": candidate.id, "source_report_id": report.id,
                                  "rule_approval": False, "individual_plan_reviewed": True, "publisher_id": nurse.id, "historical_entry": payload.allow_past_due})
    db.add(task); db.flush()
    plan = FollowUpPlan(task_id=task.id, candidate_id=candidate.id, report_id=report.id,
                        track_ids=sorted(set(payload.track_ids)), exam_item=payload.exam_item,
                        anchor_date=payload.anchor_date, window_start=start, interval_months=payload.interval_months,
                        basis_note=payload.basis_note, publisher_id=nurse.id, parent_task_id=parent_task_id)
    db.add(plan)
    review = Review(report_id=report.id, reviewer_id=nurse.id, action="followup_plan_published", note=payload.basis_note,
                    review_status="plan_confirmed", rule_version=candidate.rule_version,
                    evidence={"task_id": task.id, "candidate_id": candidate.id, "rule_approval": False})
    db.add(review); db.flush(); task.review_id = review.id
    _event(db, task, nurse, "published", payload.basis_note, candidate_id=candidate.id, due_date=due.isoformat(), historical_entry=payload.allow_past_due)
    _remind(db, task, "published", f"护理团队已发布复查安排：{payload.exam_item}，计划截至 {due.isoformat()}。")
    if commit:
        db.commit()
    return task


def action_plan(db, task_id: int, payload: PlanAction, user):
    _lock(db)
    task = db.get(FollowUpTask, task_id)
    if task is None:
        raise HTTPException(404, "未找到任务")
    ensure_patient_access(db, user, task.patient_id, allow_family=False)
    plan = db.scalar(select(FollowUpPlan).where(FollowUpPlan.task_id == task.id))
    if plan is None:
        raise HTTPException(409, "这是一条旧占位任务，请由护士重新生成候选并发布正式计划")
    nurse_action = payload.action in {"complete", "request_changes", "cancel"}
    if (nurse_action and user.role != "nurse") or (not nurse_action and user.role != "patient"):
        raise HTTPException(403, "当前角色不能执行此操作")
    if task.status not in ACTIVE:
        raise HTTPException(409, "任务已完成或取消，不能重复处理")
    day = today()
    next_task = None
    if payload.action == "schedule":
        if task.status not in {"published", "scheduled"} or not payload.scheduled_on or payload.scheduled_on < day:
            raise HTTPException(422, "请为待办理任务填写今天或以后的预约日期")
        if plan.scheduled_on == payload.scheduled_on:
            raise HTTPException(409, "该预约已登记")
        plan.scheduled_on = payload.scheduled_on; task.status = "scheduled"
    elif payload.action == "performed":
        if task.status not in {"published", "scheduled"} or not payload.performed_on or not plan.anchor_date <= payload.performed_on <= day:
            raise HTTPException(422, "请核对检查完成日期和任务状态")
        plan.performed_on = payload.performed_on; task.status = "performed"
        _remind(db, task, "upload_result", "已登记完成检查，请上传或关联本次检查报告。")
    elif payload.action == "submit_result":
        if task.status != "performed" or not payload.report_id:
            raise HTTPException(409, "请先登记检查完成，再关联本次结果报告")
        report = db.get(Report, payload.report_id)
        if report is None or report.patient_id != task.patient_id or report.id == plan.report_id:
            raise HTTPException(422, "结果报告不存在、不属于本人或是原依据报告")
        if report.exam_date != plan.performed_on:
            raise HTTPException(422, "报告检查日期与登记的完成日期不一致，请核对")
        plan.result_report_id = report.id; task.status = "result_submitted"
        _remind(db, task, "result_ready", "复查结果已回传，等待护士核对后完成本轮。")
    elif payload.action == "request_changes":
        if task.status != "result_submitted":
            raise HTTPException(409, "当前没有待核对的回传结果")
        plan.result_report_id = None; task.status = "performed"
        # 旧回传证据保留在事件中；再次回传是新的事件。
    elif payload.action == "complete":
        if task.status != "result_submitted" or not payload.decision:
            raise HTTPException(409, "请先核对回传结果并选择本轮处理决定")
        report = db.get(Report, plan.result_report_id)
        if report is None or report.review_status != "information_checked":
            raise HTTPException(409, "请先完成复查报告的信息核对")
        task.status = "completed"; task.review_status = "result_checked"; plan.closure_decision = payload.decision
        if payload.decision == "next_cycle":
            if not payload.next_interval_months and not payload.next_due_date:
                raise HTTPException(422, "下一轮需要明确间隔或计划日期")
            db.flush()
            candidate = db.get(FollowUpCandidate, payload.next_candidate_id) if payload.next_candidate_id else None
            if candidate is None or candidate.patient_id != task.patient_id or candidate.report_id != report.id:
                raise HTTPException(409, "请先为回传报告生成并复核新的候选，再发布下一轮计划")
            next_task = publish_plan(db, task.patient_id, PublishPlan(candidate_id=candidate.id,
                title=task.title, exam_item=plan.exam_item, instructions=task.description, anchor_date=report.exam_date,
                interval_months=payload.next_interval_months, due_date=payload.next_due_date,
                track_ids=plan.track_ids, basis_note=payload.note, acknowledge_unreviewed_rules=True), user,
                commit=False, parent_task_id=task.id)
        _remind(db, task, "completed", "护士已核对本轮复查结果。" + ("已发布下一轮安排。" if next_task else "后续管理以护士确认记录为准。"))
        db.add(Review(report_id=report.id, reviewer_id=user.id, action="followup_result_checked", note=payload.note,
                      review_status="result_checked", evidence={"task_id":task.id,"decision":payload.decision,"next_task_id":next_task.id if next_task else None}))
    elif payload.action == "cancel":
        task.status = "cancelled"; plan.closure_decision = "cancelled"
        _remind(db, task, "cancelled", "护理团队已取消此计划，请查看原因及后续安排。")
    # feedback 不变更办理状态，用于逾期说明/无法预约等情况。
    _event(db, task, user, payload.action, payload.note, **payload.model_dump(mode="json", exclude={"action", "note"}), next_task_id=next_task.id if next_task else None)
    db.commit()
    return task


def task_dict(db, task, *, public=True):
    plan = db.scalar(select(FollowUpPlan).where(FollowUpPlan.task_id == task.id))
    result = {key:getattr(task,key) for key in ["id","patient_id","title","description","status","due_date","review_status","rule_version","evidence"]}
    result["workflow"] = None
    if plan:
        events = list(db.scalars(select(FollowUpEvent).where(FollowUpEvent.task_id == task.id).order_by(FollowUpEvent.id)))
        reminders = list(db.scalars(select(FollowUpReminder).where(FollowUpReminder.task_id == task.id).order_by(FollowUpReminder.id)))
        result["workflow"] = {key:getattr(plan,key) for key in ["candidate_id","report_id","exam_item","track_ids","anchor_date","window_start","interval_months","basis_note","publisher_id","published_at","scheduled_on","performed_on","result_report_id","parent_task_id","closure_decision"]}
        result["workflow"]["published_at"] = plan.published_at.replace(tzinfo=timezone.utc)
        result["workflow"]["overdue"] = bool(task.status in {"published","scheduled"} and task.due_date and task.due_date < today())
        result["workflow"]["needs_reassessment"] = candidate_stale(db, db.get(FollowUpCandidate, plan.candidate_id))
        result["workflow"]["events"] = [{"id":e.id,"action":e.action,"note":e.note,"actor_id":e.actor_id,"data":e.data,"created_at":e.created_at.replace(tzinfo=timezone.utc)} for e in events]
        visible = {"completed","cancelled"} if task.status not in ACTIVE else {"published","result_ready"} if task.status == "result_submitted" else {"published","upload_result"} if task.status == "performed" else {"published","upcoming","overdue"}
        result["workflow"]["reminders"] = [{"id":r.id,"kind":r.kind,"message":r.message,"created_at":r.created_at.replace(tzinfo=timezone.utc)} for r in reminders if r.kind in visible]
    return result
