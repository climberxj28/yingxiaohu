"""影小护 v1.1 随访规则与四级颜色分级知识库加载器（基于 medical_rules.v1.1.json）。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

V11_RULES_PATH = Path(__file__).resolve().parents[2] / "rules" / "medical_rules.v1.1.json"

ColorLevel = Literal["red", "yellow", "blue", "green", "unclassified"]
COLOR_RANK: dict[str, int] = {
    "green": 1,
    "blue": 2,
    "unclassified": 3,
    "yellow": 4,
    "red": 5,
}
COLOR_TO_TIER: dict[str, str] = {
    "red": "high",
    "yellow": "moderate",
    "blue": "low",
    "green": "low",
    "unclassified": "uncertain",
}
TIER_TO_COLOR: dict[str, str] = {
    "high": "red",
    "moderate": "yellow",
    "low": "blue",
    "uncertain": "unclassified",
}


class V11ColorLevel(BaseModel):
    model_config = ConfigDict(extra="allow")
    label: str
    emoji: str
    risk_tier: Literal["high", "moderate", "low", "uncertain"]
    meaning: str
    typical_cases: str
    system_action: str
    response_sla: str
    family_push: bool


class V11Source(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    title: str
    citation: str = ""
    organ: str = "general"
    verification: str = "clause_verified"
    url: str | None = None
    limitations: str = ""


class V11RedFlagLexicon(BaseModel):
    model_config = ConfigDict(extra="allow")
    red_high_priority: list[str] = Field(default_factory=list)
    yellow_secondary: list[str] = Field(default_factory=list)
    benign_denoise: list[str] = Field(default_factory=list)
    birads_v2025_compat: list[dict[str, str]] = Field(default_factory=list)


class V11Rule(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    organ: str
    section: str = ""
    kind: Literal["medical", "quality", "workflow", "excluded"] = "medical"
    lifecycle: Literal["draft", "blocked", "excluded"] = "draft"
    color_level: ColorLevel = "unclassified"
    title: str
    scenario: str
    conditions: dict[str, Any] = Field(default_factory=dict)
    followup_interval: str = ""
    recommended_action: str = ""
    knowledge_points: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list)
    boundaries: str = ""

    @property
    def source_verification(self) -> str:
        return "clause_verified" if self.lifecycle == "draft" else "partial"

    @property
    def draft_handling(self) -> str:
        parts = [self.knowledge_points]
        if self.followup_interval:
            parts.append(f"建议随访频率：{self.followup_interval}")
        if self.recommended_action:
            parts.append(f"护理动作：{self.recommended_action}")
        return " ".join(p for p in parts if p)


class V11KnowledgeBase(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: str
    package_version: str
    generated_on: str
    source_document: str
    clinical_execution_enabled: bool = False
    positioning_boundary: str = ""
    color_levels: dict[str, V11ColorLevel]
    sources: list[V11Source]
    redflag_lexicon: V11RedFlagLexicon
    rules: list[V11Rule]


@lru_cache(maxsize=2)
def load_v11_rules(path: Path = V11_RULES_PATH) -> V11KnowledgeBase:
    return V11KnowledgeBase.model_validate_json(path.read_text(encoding="utf-8"))


def to_review_catalog_payload(kb: V11KnowledgeBase | None = None) -> dict[str, Any]:
    """将 v1.1 规则知识库适配为前端 RuleLibrary 页面直接可展示的结构（保留 color_level 与 followup_interval）。"""
    data = kb or load_v11_rules()
    sources_out = [
        {
            "id": s.id,
            "title": s.title,
            "source_type": "primary_web",
            "url": s.url,
            "checked_on": data.generated_on,
            "verification": s.verification,
            "coverage": s.citation or s.title,
            "limitations": s.limitations,
        }
        for s in data.sources
    ]
    rules_out = [
        {
            "id": r.id,
            "title": r.title,
            "organ": "cross_organ" if r.organ == "general" else r.organ,
            "kind": r.kind,
            "lifecycle": r.lifecycle,
            "enabled": False,
            "clinical_review_status": "unreviewed",
            "color_level": r.color_level,
            "section": r.section,
            "followup_interval": r.followup_interval,
            "recommended_action": r.recommended_action,
            "knowledge_points": r.knowledge_points,
            "scenario": r.scenario,
            "condition": None,
            "parameters": {
                **({"四级颜色": data.color_levels[r.color_level].label} if r.color_level in data.color_levels else {}),
                **({"建议随访频率": r.followup_interval} if r.followup_interval else {}),
                **({"系统/护理动作": r.recommended_action} if r.recommended_action else {}),
                **r.parameters,
            },
            "draft_handling": r.draft_handling,
            "source_verification": r.source_verification,
            "source_refs": [{"source_id": sid, "locator": r.section or "v1.1"} for sid in (r.source_ids or ["FLEISCHNER-2017"])],
            "review_question_ids": [],
            "patient_publication": "forbidden",
        }
        for r in data.rules
    ]
    return {
        "schema_version": data.schema_version,
        "package_version": data.package_version,
        "generated_on": data.generated_on,
        "clinical_execution_enabled": False,
        "color_levels": {k: v.model_dump() for k, v in data.color_levels.items()},
        "redflag_lexicon": data.redflag_lexicon.model_dump(),
        "rules": rules_out,
        "sources": sources_out,
        "review_questions": [],
        "demo_only": True,
        "auth_enforced": True,
        "notice": data.positioning_boundary,
    }
