"""What the agent must hand over at each stage."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["incident", "false_alarm", "unclear"]
Severity = Literal["sev1", "sev2", "sev3", "sev4", "none"]
Confidence = Literal["high", "medium", "low"]
Domain = Literal[
    "pipeline_failure",
    "schema_or_contract",
    "sql_or_transformation",
    "cloud_service",
    "auth_or_connectivity",
    "infra_or_config",
    "api_or_dependency",
    "data_quality",
    "application_defect",
    "other",
    "none",
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(Strict):
    evidence_id: str = Field(description="Such as E004")
    quote: str = Field(description="Exact text copied from that evidence, short and specific.")


class Claim(Strict):
    statement: str
    citations: list[Citation]


class Triage(Strict):
    """First decision, before deep investigation. It can change in the final diagnosis."""

    verdict: Verdict
    domain: Domain = Field(description="'other' if none fits; 'none' for a false alarm.")
    severity: Severity
    rationale: str
    citations: list[Citation]


class Hypothesis(Strict):
    id: str = Field(description="H1, H2, ... Keep the id stable between updates.")
    statement: str
    status: Literal["open", "supported", "refuted"]
    evidence_for: list[str] = Field(description="Evidence ids")
    evidence_against: list[str] = Field(description="Evidence ids")
    next_check: str = Field(description="What would best tell this apart from its rivals. Empty when settled.")


class HypothesisBoard(Strict):
    """The full current list, not only the changes."""

    hypotheses: list[Hypothesis]


class TimelineEntry(Strict):
    time: str = Field(description="UTC time")
    event: str
    citations: list[Citation]


class Diagnosis(Strict):
    """The final answer."""

    verdict: Verdict
    status: Literal["identified", "probable", "inconclusive"] = Field(
        description="identified: evidence shows the cause and rules out rivals. probable: best explanation with a gap. inconclusive: evidence cannot settle it."
    )
    domain: Domain
    domain_label: str = Field(description="Specific label in your own words, especially when domain is 'other'.")
    severity: Severity
    severity_rationale: str
    root_cause: Claim = Field(description="The earliest thing that had to be different. For a false alarm, why the signal fired although nothing is wrong. If inconclusive, what is known and the leading possibilities.")
    location: str = Field(description="Component, file, line, commit, setting or partition at fault.")
    causal_chain: list[Claim] = Field(description="Ordered links from the trigger to the signal, each with its own evidence.")
    timeline: list[TimelineEntry]
    affected_assets: list[str]
    confidence: Confidence
    confidence_rationale: str
    missing_evidence: list[str] = Field(description="What you could not see and how it would change the answer.")


class ClaimReview(Strict):
    claim: str
    support: Literal["supported", "partial", "unsupported"]
    problem: str = Field(description="Empty if supported.")


class Review(Strict):
    claims: list[ClaimReview]
    stronger_alternative: str = Field(description="A rival explanation the evidence does not exclude, or empty.")
    material_gap: str = Field(description="Missing evidence that could overturn the conclusion, or empty.")
    accept: bool
