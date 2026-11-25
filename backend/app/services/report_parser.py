from typing import Literal
from pydantic import BaseModel, Field


class ExtractedFinding(BaseModel):
    organ: Literal["lung", "liver", "breast", "thyroid"]
    location: str
    size_mm: float = Field(gt=0)
    source_text: str
    evidence: dict


class ParseResult(BaseModel):
    parser_version: str
    findings: list[ExtractedFinding]
    review_status: Literal["pending"] = "pending"


def parse_report(source_text: str) -> ParseResult:
    """后续本地/OCR/LLM适配器在此接入；原文及证据必须保留。"""
    raise NotImplementedError("第一阶段未接入 OCR / LLM")
