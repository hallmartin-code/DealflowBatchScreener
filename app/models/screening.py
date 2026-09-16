"""Screening outputs: filter results, score components, classification, overrides, batch
summary and the audit/run records."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from app.models.company import Anomaly, CompanyRecord
from app.models.enums import (
    ComponentStatus,
    ConfidenceLevel,
    ConflictLabel,
    FilterStatus,
    HardFilterOutcome,
    HardFilterType,
    OverrideType,
    Priority,
)
from app.models.investor import InvestorProfile


def utcnow() -> datetime:
    return datetime.now(UTC)


class HardFilterResult(BaseModel):
    filter: HardFilterType
    status: FilterStatus
    reason: str
    fields: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    is_hard: bool = True


class ScoreComponent(BaseModel):
    key: str
    label: str
    nominal_max: float
    max_points: float  # after redistribution of unconfigured weight
    fraction: float = Field(ge=0, le=1)
    points: float
    status: ComponentStatus
    basis: str
    rules: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)
    confidence_note: str = ""

    @property
    def display(self) -> str:
        if self.status == ComponentStatus.NOT_CONFIGURED:
            return "n/a"
        return f"{self.points:.1f}/{self.max_points:.1f}"


class DataConfidence(BaseModel):
    score: float = Field(ge=0, le=1)
    label: str
    field_levels: dict[str, ConfidenceLevel] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    inferred_fields: list[str] = Field(default_factory=list)
    conflicting_fields: list[str] = Field(default_factory=list)
    calculation: str = ""


class PortfolioConflict(BaseModel):
    label: ConflictLabel
    portfolio_company: str
    relation: str  # direct competitor | potential conflict | adjacent | strategic synergy
    overlap_score: float = 0.0
    overlap_terms: list[str] = Field(default_factory=list)
    explanation: str


class AnalystOverride(BaseModel):
    override_id: str = Field(default_factory=lambda: uuid4().hex[:10])
    record_id: str
    override_type: OverrideType
    original_value: Any = None
    new_value: Any = None
    reason: str
    user: str = "analyst"
    timestamp: datetime = Field(default_factory=utcnow)

    @field_validator("reason")
    @classmethod
    def _reason_required(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("An override requires a reason.")
        return value.strip()


class ScreeningResult(BaseModel):
    record_id: str
    company_name: str
    description: str = ""
    sector: str = "Unknown"
    stage: str = "Unknown"
    raise_display: str = "Unknown"
    raise_amount: float | None = None
    revenue_amount: float | None = None
    traction_display: str = "Unknown"
    geography: str = "Unknown"
    hard_filters: list[HardFilterResult] = Field(default_factory=list)
    hard_filter_outcome: HardFilterOutcome = HardFilterOutcome.PASSED
    components: list[ScoreComponent] = Field(default_factory=list)
    raw_score: float = 0.0
    data_confidence: DataConfidence
    adjusted_score: float = 0.0
    classification: Priority
    classification_path: list[str] = Field(default_factory=list)
    reasons_fit: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    diligence_flags: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)
    portfolio_conflicts: list[PortfolioConflict] = Field(default_factory=list)
    low_evidence: bool = False
    duplicate_of: str | None = None
    rank: int | None = None
    # Effective values after analyst overrides (system values above are never changed).
    effective_classification: Priority | None = None
    effective_score: float | None = None
    effective_hard_filter_outcome: HardFilterOutcome | None = None
    analyst_notes: list[str] = Field(default_factory=list)
    founder_meeting: bool = False
    overridden: bool = False
    # Model-written narrative (validated against the computed facts; empty when the model is off).
    ai_summary: str | None = None
    ai_headline: str | None = None
    ai_concern: str | None = None

    @property
    def final_classification(self) -> Priority:
        return self.effective_classification or self.classification

    @property
    def final_score(self) -> float:
        return self.effective_score if self.effective_score is not None else self.adjusted_score

    @property
    def final_hard_filter_outcome(self) -> HardFilterOutcome:
        return self.effective_hard_filter_outcome or self.hard_filter_outcome

    @property
    def primary_action(self) -> str:
        return self.next_actions[0] if self.next_actions else ""

    def component(self, key: str) -> ScoreComponent | None:
        return next((c for c in self.components if c.key == key), None)

    def failed_filters(self) -> list[HardFilterResult]:
        return [f for f in self.hard_filters if f.status == FilterStatus.FAIL]


class ReasonCount(BaseModel):
    reason: str
    count: int
    pct: float


class BatchSummary(BaseModel):
    total_records: int = 0
    total_companies: int = 0  # excluding duplicates
    duplicates_flagged: int = 0
    passing_hard_filters: int = 0
    failing_hard_filters: int = 0
    needing_diligence: int = 0
    insufficient_information: int = 0
    priority_counts: dict[str, int] = Field(default_factory=dict)
    average_fit: float | None = None
    median_fit: float | None = None
    average_raw_fit: float | None = None
    median_raw_fit: float | None = None
    average_confidence: float | None = None
    by_stage: dict[str, int] = Field(default_factory=dict)
    by_sector: dict[str, int] = Field(default_factory=dict)
    by_geography: dict[str, int] = Field(default_factory=dict)
    by_raise: dict[str, int] = Field(default_factory=dict)
    exclusion_reasons: list[ReasonCount] = Field(default_factory=list)
    conflicting_data_companies: int = 0
    portfolio_conflicts: int = 0
    anomaly_count: int = 0
    processing_errors: int = 0
    recommended_action: str = ""
    ai_recommended_action: str | None = None

    @property
    def final_recommended_action(self) -> str:
        return self.ai_recommended_action or self.recommended_action

    def count(self, priority: Priority) -> int:
        return self.priority_counts.get(priority.value, 0)


class ColumnMappingEntry(BaseModel):
    source_column: str
    target_field: str | None
    method: str  # exact | synonym | fuzzy | user | unmapped
    score: float = 0.0
    sample: str | None = None


class RunManifest(BaseModel):
    run_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    app_version: str
    created_at: datetime = Field(default_factory=utcnow)
    config_fingerprint: str
    criteria_fingerprint: str
    input_files: list[dict[str, Any]] = Field(default_factory=list)
    source_system: str | None = None
    column_mapping: list[ColumnMappingEntry] = Field(default_factory=list)
    llm_used: bool = False
    llm_model: str | None = None
    llm_stages: list[str] = Field(default_factory=list)
    methodology: list[str] = Field(default_factory=list)


class CompanyAudit(BaseModel):
    record_id: str
    company_name: str
    source_files: list[str]
    raw_import: dict[str, str | None]
    extracted: dict[str, list[dict[str, Any]]]
    normalized: dict[str, dict[str, Any]]
    anomalies: list[Anomaly]
    screening_rules: dict[str, Any]
    hard_filters: list[HardFilterResult]
    score_components: list[ScoreComponent]
    raw_score: float
    confidence: DataConfidence
    adjusted_score: float
    adjustment_formula: str
    classification: str
    classification_path: list[str]
    overrides: list[AnalystOverride]
    duplicate_of: str | None = None
    portfolio_conflicts: list[PortfolioConflict] = Field(default_factory=list)


class NotificationOutcome(BaseModel):
    provider: str
    to: list[str] = Field(default_factory=list)
    sender: str = ""
    generation: str = ""
    overrides: int = 0
    attempted: bool = False
    sent: bool = False
    subject: str | None = None
    message_id: str | None = None
    attachments: list[str] = Field(default_factory=list)
    attempted_at: datetime | None = None
    skipped_reason: str | None = None
    error: str | None = None

    @property
    def status_text(self) -> str:
        if self.sent:
            return f"Results emailed to {', '.join(self.to)}"
        if self.skipped_reason:
            return f"Results email not sent: {self.skipped_reason}"
        return f"Results email failed: {self.error}"


class ScreeningRun(BaseModel):
    manifest: RunManifest
    investor: InvestorProfile
    config: dict[str, Any]
    records: list[CompanyRecord]
    results: list[ScreeningResult]
    summary: BatchSummary
    overrides: list[AnalystOverride] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    batch_anomalies: list[Anomaly] = Field(default_factory=list)
    notifications: list[NotificationOutcome] = Field(default_factory=list)

    def result(self, record_id: str) -> ScreeningResult | None:
        return next((r for r in self.results if r.record_id == record_id), None)

    def record(self, record_id: str) -> CompanyRecord | None:
        return next((r for r in self.records if r.record_id == record_id), None)
