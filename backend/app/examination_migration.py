"""只增加归属表和附件行；不删除旧报告、病灶、任务、随访或审核记录。"""
import json
from sqlalchemy import text
from .database import Base
from . import examination_models

def migrate_examinations(engine):
    tables=[Base.metadata.tables[name] for name in ("examinations","examination_reports","report_pages","upload_assets","examination_advice","examination_followup_cards","examination_submissions")]
    Base.metadata.create_all(engine,tables=tables)
    with engine.begin() as conn:
        conn.execute(text("INSERT OR IGNORE INTO examinations (patient_id,exam_date,created_at) SELECT DISTINCT patient_id,exam_date,CURRENT_TIMESTAMP FROM reports WHERE id NOT IN (SELECT report_id FROM examination_reports)"))
        conn.execute(text("INSERT OR IGNORE INTO examination_reports (report_id,examination_id) SELECT r.id,e.id FROM reports r JOIN examinations e ON e.patient_id=r.patient_id AND e.exam_date=r.exam_date"))
        for row in conn.execute(text("SELECT id,evidence FROM reports WHERE id NOT IN (SELECT report_id FROM report_pages)")):
            evidence=json.loads(row.evidence) if isinstance(row.evidence,str) else row.evidence or {}
            originals=evidence.get("original_files") or ([evidence["original_file"]] if evidence.get("original_file") else [])
            offset=1
            for index,original in enumerate(originals):
                count=max(1,int(original.get("page_count",evidence.get("ocr_page_count",1) if len(originals)==1 else 1) or 1))
                conn.execute(text("INSERT OR IGNORE INTO report_pages (report_id,position,page_start,page_count,original_file) VALUES (:report,:position,:start,:count,:original)"),{"report":row.id,"position":index+1,"start":offset,"count":count,"original":json.dumps(original,ensure_ascii=False)})
                offset+=count
