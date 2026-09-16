"""Analyst overrides. System values on ScreeningResult are never modified; overrides populate the
``effective_*`` fields, applied in timestamp order so the latest decision wins."""

from __future__ import annotations

from app.config import ScreeningConfig
from app.models.company import CompanyRecord
from app.models.enums import HardFilterOutcome, OverrideType, Priority
from app.models.screening import AnalystOverride, ScreeningResult
from app.screening.classification import classify


def _reset(result: ScreeningResult) -> None:
    result.effective_classification = None
    result.effective_score = None
    result.effective_hard_filter_outcome = None
    result.analyst_notes = []
    result.founder_meeting = False
    result.overridden = False


def validate_override(override: AnalystOverride) -> AnalystOverride:
    kind = override.override_type
    value = override.new_value
    if kind in {OverrideType.PRIORITY} and value not in {p.value for p in Priority}:
        raise ValueError(f"Priority override must be one of {[p.value for p in Priority]}.")
    if kind == OverrideType.SCORE:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Score override must be a number.") from exc
        if not 0 <= number <= 100:
            raise ValueError("Score override must be between 0 and 100.")
    if kind == OverrideType.HARD_FILTER and value not in {o.value for o in HardFilterOutcome}:
        raise ValueError(f"Hard-filter override must be one of {[o.value for o in HardFilterOutcome]}.")
    return override


def apply_overrides(results: list[ScreeningResult], records: list[CompanyRecord], overrides: list[AnalystOverride],
                    cfg: ScreeningConfig) -> list[str]:
    """Apply overrides in place; returns warnings for overrides that reference unknown records."""
    by_id = {r.record_id: r for r in results}
    records_by_id = {r.record_id: r for r in records}
    warnings: list[str] = []
    for result in results:
        _reset(result)
    for override in sorted(overrides, key=lambda o: o.timestamp):
        result = by_id.get(override.record_id)
        if result is None:
            warnings.append(f"Override {override.override_id} refers to unknown record {override.record_id}.")
            continue
        result.overridden = True
        kind = override.override_type
        if kind == OverrideType.PRIORITY:
            result.effective_classification = Priority(override.new_value)
        elif kind == OverrideType.SCORE:
            result.effective_score = round(float(override.new_value), 1)
        elif kind == OverrideType.HARD_FILTER:
            outcome = HardFilterOutcome(override.new_value)
            result.effective_hard_filter_outcome = outcome
            if outcome == HardFilterOutcome.FAILED:
                result.effective_classification = Priority.PASS
            elif result.classification == Priority.PASS and result.failed_filters():
                record = records_by_id.get(result.record_id)
                if record is not None:
                    priority, _path, _low = classify(record, result.hard_filters, result.final_score,
                                                     result.data_confidence.score, result.portfolio_conflicts,
                                                     cfg.classification, ignore_hard_filters=True)
                    result.effective_classification = priority
        elif kind == OverrideType.NOTE:
            result.analyst_notes.append(f"{override.timestamp:%Y-%m-%d %H:%M} {override.user}: {override.new_value}")
        elif kind == OverrideType.FOUNDER_MEETING:
            result.founder_meeting = bool(override.new_value)
        elif kind == OverrideType.PASS:
            result.effective_classification = Priority.PASS
    return warnings
