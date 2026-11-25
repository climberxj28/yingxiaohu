from dataclasses import dataclass


@dataclass(frozen=True)
class AssessmentDraft:
    finding_id: int
    rule_version: str
    evidence: dict
    review_status: str = "unreviewed"
    risk_level: str | None = None


def assess_finding(finding_id: int, rule_version: str) -> AssessmentDraft:
    raise NotImplementedError("医学规则未审核，规则引擎未启用")
