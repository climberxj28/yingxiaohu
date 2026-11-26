"""离线规则审核工具。只核对合成事实的候选条件，不生成医学评估或待办。"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Scalar = Union[StrictBool, StrictInt, StrictFloat, StrictStr]


class TestCondition(StrictModel):
    kind: Literal["test"] = "test"
    field: str = Field(min_length=1)
    op: Literal["eq", "in", "lt", "lte", "gt", "gte"]
    value: Scalar | list[Scalar]

    @model_validator(mode="after")
    def check_operand(self):
        if self.op == "in":
            if not isinstance(self.value, list) or not self.value:
                raise ValueError("in requires a non-empty list")
        elif isinstance(self.value, list):
            raise ValueError("only in accepts a list")
        if self.op in {"lt", "lte", "gt", "gte"} and type(self.value) not in {int, float}:
            raise ValueError("ordered comparison requires a finite number")
        return self


class GroupCondition(StrictModel):
    kind: Literal["all", "any"]
    conditions: list["Condition"] = Field(min_length=1)


Condition = Annotated[Union[TestCondition, GroupCondition], Field(discriminator="kind")]
GroupCondition.model_rebuild()


class SourceRef(StrictModel):
    source_id: str
    locator: str = Field(min_length=1)


class Source(StrictModel):
    id: str
    title: str
    source_type: Literal["local_attachment", "primary_web", "primary_reprint", "project_requirement", "user_message"]
    url: str | None = None
    sha256: str | None = None
    checked_on: str
    verification: Literal["clause_verified", "metadata_verified", "access_blocked", "local_only", "design_basis"]
    coverage: str
    limitations: str


class ReviewQuestion(StrictModel):
    id: str
    priority: Literal["P0", "P1", "P2"]
    topic: str
    conflict: str
    proposed_handling: str
    teacher_question: str
    required_evidence: str
    owner_role: Literal["medical_teacher", "product_and_medical", "engineering"]
    status: Literal["pending", "source_resolved", "partially_resolved", "workflow_confirmed"] = "pending"
    decision: str | None = None
    resolution_refs: list[SourceRef] = Field(default_factory=list)
    remaining_issue: str | None = None
    reviewer: None = None
    reviewed_at: None = None


class Rule(StrictModel):
    id: str
    title: str
    organ: Literal["lung", "thyroid", "breast", "liver", "cross_organ", "kidney"]
    kind: Literal["medical", "quality", "workflow", "excluded"]
    lifecycle: Literal["draft", "blocked", "excluded"]
    enabled: Literal[False] = False
    clinical_review_status: Literal["unreviewed"] = "unreviewed"
    approval: None = None
    rule_version: str
    scenario: str
    condition: Condition | None = None
    parameters: dict = Field(default_factory=dict)
    draft_handling: str
    source_verification: Literal["clause_verified", "partial", "local_only", "design_basis"]
    source_refs: list[SourceRef] = Field(min_length=1)
    review_question_ids: list[str] = Field(min_length=1)
    patient_publication: Literal["forbidden"] = "forbidden"

    @model_validator(mode="after")
    def require_reviewable_condition(self):
        if self.kind == "medical" and self.lifecycle == "draft" and self.condition is None:
            raise ValueError("draft medical rule requires explicit scoped conditions")
        return self


class Catalog(StrictModel):
    schema_version: Literal["1.0", "1.1"]
    package_version: str
    generated_on: str
    purpose: Literal["offline_synthetic_review_only"]
    clinical_execution_enabled: Literal[False]
    sources: list[Source]
    review_questions: list[ReviewQuestion]
    rules: list[Rule]

    @model_validator(mode="after")
    def validate_references(self):
        for items, label in [(self.sources, "source"), (self.review_questions, "question"), (self.rules, "rule")]:
            ids = [item.id for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} id")
        sources = {source.id for source in self.sources}
        questions = {question.id for question in self.review_questions}
        for rule in self.rules:
            if any(ref.source_id not in sources for ref in rule.source_refs):
                raise ValueError(f"{rule.id}: unknown source")
            if not set(rule.review_question_ids) <= questions:
                raise ValueError(f"{rule.id}: unknown review question")
            if rule.rule_version != self.package_version:
                raise ValueError(f"{rule.id}: version mismatch")
            if rule.source_verification == "clause_verified" and not any(
                source.id in {ref.source_id for ref in rule.source_refs}
                and source.source_type in {"primary_web", "primary_reprint"} and source.verification == "clause_verified"
                for source in self.sources
            ):
                raise ValueError(f"{rule.id}: no verified primary source")
        if questions != {q for rule in self.rules for q in rule.review_question_ids}:
            raise ValueError("unlinked review question")
        for question in self.review_questions:
            if any(ref.source_id not in sources for ref in question.resolution_refs):
                raise ValueError(f"{question.id}: unknown resolution source")
            if question.status != "pending" and (not question.decision or not question.resolution_refs):
                raise ValueError(f"{question.id}: resolution requires decision and evidence")
        return self


CATALOG_PATH = Path(__file__).resolve().parents[2] / "rules" / "medical_rules.v0.1.json"


def load_catalog(path: Path = CATALOG_PATH) -> Catalog:
    """读取本地审核草案；模型拒绝任何启用标志或伪造审批字段。"""
    return Catalog.model_validate_json(path.read_text(encoding="utf-8"))


class Evidence(StrictModel):
    source_id: str = Field(min_length=1)
    locator: str = Field(min_length=1)
    source_text: str = Field(min_length=1)
    verification_status: Literal["information_checked"]

    @field_validator("source_id", "locator", "source_text")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("evidence must not be blank")
        return value


class SyntheticCase(StrictModel):
    dataset: Literal["synthetic"]
    facts: dict[str, Scalar | None]
    evidence: dict[str, Evidence]

    @model_validator(mode="after")
    def reject_invalid_measurements(self):
        for key, value in self.facts.items():
            if value is None or type(value) not in {int, float}:
                continue  # 类型错误由三值求值返回未知，不作字符串/布尔强转。
            if key.startswith("measurement.") and key.endswith(("_mm", "_mm_rounded")) and value <= 0:
                raise ValueError(f"{key}: size must be positive")
            if key == "measurement.ctr" and not 0 <= value <= 1:
                raise ValueError("CTR must be between 0 and 1")
            if key == "context.age_years" and value < 0:
                raise ValueError("age cannot be negative")
            if key == "context.nodule_count" and (type(value) is not int or value < 1):
                raise ValueError("nodule_count must be a positive integer")
        return self


def _strict_equal(left, right) -> bool:
    if type(left) in {int, float} and type(right) in {int, float}:
        return Decimal(str(left)) == Decimal(str(right))
    return type(left) is type(right) and left == right


def evaluate(condition: Condition, case: SyntheticCase) -> bool | None:
    """三值逻辑：字段/证据缺失或类型不符为未知。False 不等同于未知。"""
    if isinstance(condition, GroupCondition):
        values = [evaluate(child, case) for child in condition.conditions]
        if condition.kind == "all":
            return False if False in values else (None if None in values else True)
        return True if True in values else (None if None in values else False)
    actual = case.facts.get(condition.field)
    if actual is None or condition.field not in case.evidence:
        return None
    expected = condition.value
    if condition.op == "in":
        if not any(type(actual) is type(item) or (
            type(actual) in {int, float} and type(item) in {int, float}
        ) for item in expected):
            return None
        # 无法识别的分类字符串不是医学阴性，但本条件确实未匹配。
        return any(_strict_equal(actual, item) for item in expected)
    if condition.op == "eq":
        compatible = type(actual) is type(expected) or (
            type(actual) in {int, float} and type(expected) in {int, float}
        )
        return _strict_equal(actual, expected) if compatible else None
    if type(actual) not in {int, float}:
        return None
    left, right = Decimal(str(actual)), Decimal(str(expected))
    return {"lt": left < right, "lte": left <= right, "gt": left > right, "gte": left >= right}[condition.op]


def preview_catalog(catalog: Catalog, case: SyntheticCase) -> dict:
    """不创建 Assessment/Task，不输出医学建议、颜色或患者结论。"""
    matched, unknown, blocked = [], [], []
    for rule in catalog.rules:
        if rule.lifecycle != "draft" or rule.condition is None:
            blocked.append(rule.id)
            continue
        result = evaluate(rule.condition, case)
        if result is True:
            matched.append(rule.id)
        elif result is None:
            unknown.append(rule.id)
    return {
        "mode": "offline_synthetic_review_only", "publishable": False,
        "rule_version": catalog.package_version,
        "matched_draft_rule_ids": matched, "unknown_rule_ids": unknown,
        "blocked_or_non_executable_rule_ids": blocked,
        "notice": "仅供审核条件与证据；未匹配不代表低风险。未生成医学评估或随访任务。",
    }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, help="明确标记 synthetic 的离线审核样本 JSON")
    parser.add_argument("--schema", action="store_true", help="输出 JSON Schema")
    args = parser.parse_args()
    catalog = load_catalog()
    if args.schema:
        result = Catalog.model_json_schema()
    elif args.case:
        result = preview_catalog(catalog, SyntheticCase.model_validate_json(args.case.read_text(encoding="utf-8")))
    else:
        result = {"package_version": catalog.package_version, "rules": len(catalog.rules),
                  "by_organ": dict(Counter(r.organ for r in catalog.rules)),
                  "by_lifecycle": dict(Counter(r.lifecycle for r in catalog.rules)),
                  "pending_questions": len(catalog.review_questions), "enabled": 0}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
