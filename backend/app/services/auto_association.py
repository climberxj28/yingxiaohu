"""报告文字自动归档；尺寸不作为身份条件，唯一匹配才关联，整体审核后进入正式曲线。"""
import re
import unicodedata
from sqlalchemy import select, text
from ..models import Report, FindingLink, LesionTrack, Review
from ..followup_scope import is_target_finding

METHOD = "auto_signature_v1"


def normalized(value):
    return re.sub(r"[\s，,。；;：:（）()_-]", "", unicodedata.normalize("NFKC", value or "")).lower()


def identity(finding, report):
    if not is_target_finding(finding):
        return None
    location = normalized(finding.location)
    if len(location) < 3 or location in {normalized(finding.organ), "肺部", "双肺", "左肺", "右肺", "左乳", "右乳", "肝脏", "甲状腺", "乳腺", "位置不详", "未说明", "未知"} or any(t in location for t in ["多发", "散在", "不详", "双侧", "双肺"]):
        return None
    name = normalized(finding.finding_type.removesuffix("(合成文字描述)"))
    aliases = {"肺结节":"结节", "肺部结节":"结节", "实性小结节":"实性结节", "甲状腺结节":"结节", "乳腺结节":"结节"}
    name = aliases.get(name, name)
    if not name:
        return None
    return finding.organ, location, name, report.modality


def prepare_associations(db, patient_id):
    """幂等准备自动关联，不把历史核对追认成自动关联审核。调用方统一提交事务。"""
    reports = list(db.scalars(select(Report).where(Report.patient_id == patient_id).order_by(Report.exam_date, Report.id)))
    index = {}
    # 先索引既有轨迹，补传旧报告也能进入同一条轨迹。
    for prior in reports:
        for finding in prior.findings:
            key=identity(finding,prior)
            link=db.scalar(select(FindingLink).where(FindingLink.finding_id==finding.id))
            if key and link:index.setdefault(key,set()).add(link.track_id)
    for report in reports:
        counts = {}
        for finding in report.findings:
            key = identity(finding, report)
            counts[key] = counts.get(key, 0) + 1
        for finding in report.findings:
            key = identity(finding, report)
            link = db.scalar(select(FindingLink).where(FindingLink.finding_id == finding.id))
            if link:
                if key:
                    index.setdefault(key, set()).add(link.track_id)
                continue
            if not key or counts[key] != 1:
                continue
            candidate_ids = index.get(key, set())
            if len(candidate_ids) > 1:
                continue
            track = db.get(LesionTrack, next(iter(candidate_ids))) if candidate_ids else None
            if track:
                # 同一报告不得重复加入同一轨迹；同次体检的不同报告可以连续关联。
                linked = list(db.scalars(select(FindingLink).where(FindingLink.track_id == track.id)))
                if track.patient_id != patient_id or track.organ != finding.organ or any(item.finding.report.patient_id != patient_id or identity(item.finding,item.finding.report) != key for item in linked):
                    continue
                if any(item.finding.report_id == report.id for item in linked):
                    continue
                basis = "同患者、器官、具体位置、病灶名称和检查方式唯一匹配；未用尺寸判定身份"
            else:
                track = LesionTrack(patient_id=patient_id, organ=finding.organ, location=finding.location,
                    label=f"{finding.location} · {finding.finding_type}", source_text=finding.source_text,
                    evidence={"method":METHOD,"initial_observation_id":finding.id}, review_status="pending")
                db.add(track); db.flush()
                basis = "首次归档记录，不据此判定临床新发病灶"
            db.add(FindingLink(track_id=track.id, finding_id=finding.id, match_method=METHOD,
                matcher_version=METHOD, source_text=finding.source_text, review_status="pending",
                evidence={"basis":basis,"signature":list(key),"report_id":report.id,"report_review_required":True}))
            db.flush()
            index.setdefault(key, set()).add(track.id)


def confirm_report_associations(db, report, nurse, note):
    prepare_associations(db, report.patient_id)
    for finding in report.findings:
        link = db.scalar(select(FindingLink).where(FindingLink.finding_id == finding.id))
        if not link or link.review_status == "association_confirmed":
            continue
        peers = [item.finding for item in db.scalars(select(FindingLink).where(FindingLink.track_id == link.track_id))]
        key = identity(finding, report)
        if not key or link.track.patient_id != report.patient_id or link.track.organ != finding.organ or any(f.report.patient_id != report.patient_id or identity(f, f.report) != key for f in peers) or sum(identity(f, report)==key for f in report.findings) != 1:
            continue
        old = dict(link.evidence or {})
        link.evidence = {**old,"report_reviewer_id":nurse.id,"review_note":note,"scope":"information_association_only"}
        link.review_status = "association_confirmed"
        db.add(Review(report_id=report.id, finding_id=finding.id, reviewer_id=nurse.id,
            action="association_confirmed", note="随报告整体核对确认自动关联："+note,
            source_text=finding.source_text, review_status="association_confirmed",
            evidence={"track_id":link.track_id,"match_method":link.match_method,"medical_approval":False}))


def association_records(db, patient_id):
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    prepare_associations(db, patient_id)
    reports = list(db.scalars(select(Report).where(Report.patient_id == patient_id).order_by(Report.exam_date, Report.id)))
    result = []
    for report in reports:
        for finding in report.findings:
            if not is_target_finding(finding):
                continue
            link = db.scalar(select(FindingLink).where(FindingLink.finding_id == finding.id))
            result.append({"finding_id":finding.id,"report_id":report.id,"exam_date":report.exam_date,
                "organ":finding.organ,"location":finding.location,"finding_type":finding.finding_type,
                "size_mm":finding.size_mm,"source_text":finding.source_text,"modality":report.modality,
                "track_id":link.track_id if link else None,"status":link.review_status if link else "ambiguous",
                "method":link.match_method if link else None,"basis":(link.evidence or {}).get("basis","") if link else "位置不足或存在多个候选，需护士核实"})
    db.commit()
    return result
