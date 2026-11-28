from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class PublishPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    candidate_id: int = Field(gt=0)
    title: str = Field(min_length=2, max_length=120)
    exam_item: str = Field(min_length=2, max_length=180)
    instructions: str = Field(min_length=5, max_length=1500)
    anchor_date: date
    interval_months: int | None = Field(default=None, ge=1, le=120)
    window_start: date | None = None
    due_date: date | None = None
    track_ids: list[int] = Field(default_factory=list, max_length=100)
    basis_note: str = Field(min_length=5, max_length=1500)
    acknowledge_unreviewed_rules: Literal[True]
    allow_past_due: bool = False


class PlanAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["schedule", "performed", "submit_result", "complete", "request_changes", "cancel", "feedback"]
    note: str = Field(min_length=2, max_length=1500)
    scheduled_on: date | None = None
    performed_on: date | None = None
    report_id: int | None = Field(default=None, gt=0)
    decision: Literal["complete_only", "next_cycle", "end_followup"] | None = None
    next_interval_months: int | None = Field(default=None, ge=1, le=120)
    next_due_date: date | None = None
    next_candidate_id: int | None = Field(default=None, gt=0)
