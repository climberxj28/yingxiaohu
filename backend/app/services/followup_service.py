from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FollowUpDraft:
    patient_id: int
    assessment_id: int
    review_id: int
    rule_version: str
    evidence: dict
    due_date: date | None = None


def create_followup(draft: FollowUpDraft) -> int:
    raise NotImplementedError("须先完成医学规则审核及人工确认，再生成随访任务")
