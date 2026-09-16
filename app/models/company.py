"""Company records: preserved source data plus normalized, confidence-labeled fields."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import ConfidenceLevel, Severity, SourceType


class SourceEvidence(BaseModel):
    """Where one data point came from."""

    source_type: SourceType
    source_file: str | None = None
    locator: str | None = None  # "column 'Round Size', row 14" or "slide 7"
    method: str | None = None  # "exact column mapping", "deck pattern: raising", ...
    excerpt: str | None = None

    def describe(self) -> str:
        parts = [self.source_type.value]
        if self.source_file:
            parts.append(self.source_file)
        if self.locator:
            parts.append(self.locator)
        return " · ".join(parts)


class Observation(BaseModel):
    """One observed value for a field from one source, before reconciliation."""

    original: str
    normalized: Any = None
    unit: str | None = None
    strength: ConfidenceLevel = ConfidenceLevel.HIGH_CONFIDENCE
    source: SourceEvidence
    note: str | None = None


class FieldValue(BaseModel):
    """A reconciled field. ``original`` is never modified after import."""

    field: str
    original: str | None = None
    normalized: Any = None
    unit: str | None = None
    confidence: ConfidenceLevel = ConfidenceLevel.MISSING
    sources: list[SourceEvidence] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)
    note: str | None = None

    @property
    def present(self) -> bool:
        return self.confidence != ConfidenceLevel.MISSING and self.normalized not in (None, [], "")

    def source_summary(self) -> str:
        if not self.sources:
            return "no source"
        return "; ".join(s.describe() for s in self.sources[:3])


class Anomaly(BaseModel):
    code: str
    severity: Severity = Severity.WARNING
    field: str | None = None
    message: str


class DeckSummary(BaseModel):
    """What was read from a deck (text is not stored in exports by default)."""

    deck_id: str
    filename: str
    sha256: str
    page_count: int
    low_text_pages: list[int] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    matched_by: str | None = None


class CompanyRecord(BaseModel):
    record_id: str
    name: str
    origin: str = "crm"  # crm | deck | crm+deck
    source_row: int | None = None
    source_files: list[str] = Field(default_factory=list)
    raw: dict[str, str | None] = Field(default_factory=dict)
    decks: list[DeckSummary] = Field(default_factory=list)
    fields: dict[str, FieldValue] = Field(default_factory=dict)
    anomalies: list[Anomaly] = Field(default_factory=list)
    duplicate_of: str | None = None
    duplicate_reason: str | None = None
    processing_errors: list[str] = Field(default_factory=list)

    def get(self, name: str) -> FieldValue:
        return self.fields.get(name) or FieldValue(field=name)

    def value(self, name: str) -> Any:
        fv = self.fields.get(name)
        if fv is None or fv.confidence == ConfidenceLevel.MISSING:
            return None
        return fv.normalized

    def confidence(self, name: str) -> ConfidenceLevel:
        fv = self.fields.get(name)
        return fv.confidence if fv else ConfidenceLevel.MISSING

    def has(self, name: str) -> bool:
        fv = self.fields.get(name)
        return bool(fv and fv.present)

    @property
    def is_duplicate(self) -> bool:
        return self.duplicate_of is not None
