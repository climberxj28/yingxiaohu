from dataclasses import dataclass


@dataclass(frozen=True)
class MatchCandidate:
    finding_id: int
    track_id: int
    evidence: dict
    matcher_version: str
    review_status: str = "pending"


def suggest_links(patient_id: int, finding_ids: list[int]) -> list[MatchCandidate]:
    raise NotImplementedError("第一阶段只展示预设合成关联；不进行自动匹配")
