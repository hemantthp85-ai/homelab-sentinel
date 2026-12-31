"""Strict structured output schema for HomeLab Sentinel v2."""
from typing import Literal

from pydantic import BaseModel, Field


class EvidenceRef(BaseModel):
    kind: Literal["tool", "runbook", "incident"]
    ref: str
    value: str | None = None


class ProposedToolCall(BaseModel):
    name: str
    args: dict = Field(default_factory=dict)


class DiagnosisReport(BaseModel):
    diagnosis: str
    severity: Literal["ok", "info", "warning", "critical", "unknown"]
    metrics: dict[str, float | str] = Field(default_factory=dict)
    threshold_exceeded: bool | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)
    recommended_action: str | None = None
    proposed_tool_call: ProposedToolCall | None = None
    confidence: float = 0.0
