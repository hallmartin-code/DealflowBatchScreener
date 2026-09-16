"""Screen one company: conflicts → hard filters → score → classify → explain."""

from __future__ import annotations

from app.config import ScreeningConfig
from app.models.company import CompanyRecord
from app.models.enums import HardFilterType
from app.models.investor import InvestorProfile
from app.models.screening import DataConfidence, ScreeningResult
from app.screening import explanations as ex
from app.screening.classification import classify
from app.screening.hard_filters import evaluate_hard_filters, hard_filter_outcome
from app.screening.portfolio_conflict import check_conflicts
from app.screening.scoring import score_record


def screen_record(record: CompanyRecord, profile: InvestorProfile, cfg: ScreeningConfig,
                  enabled_filters: set[HardFilterType], portfolio_profiles: list) -> ScreeningResult:
    conflicts = check_conflicts(record, portfolio_profiles, cfg.portfolio)
    filters = evaluate_hard_filters(record, profile.criteria, enabled_filters, conflicts,
                                    has_portfolio=bool(profile.portfolio))
    components, raw, confidence, adjusted = score_record(record, profile, conflicts, cfg)
    priority, path, low_evidence = classify(record, filters, adjusted, confidence.score, conflicts,
                                            cfg.classification)
    shown = ex.display_fields(record)
    return ScreeningResult(
        record_id=record.record_id,
        company_name=record.name,
        **shown,
        hard_filters=filters,
        hard_filter_outcome=hard_filter_outcome(filters),
        components=components,
        raw_score=raw,
        data_confidence=confidence,
        adjusted_score=adjusted,
        classification=priority,
        classification_path=path,
        reasons_fit=ex.reasons_for_fit(components, filters),
        concerns=ex.concerns(components, filters, record, conflicts, low_evidence),
        missing_info=ex.missing_information(record, components),
        diligence_flags=ex.diligence_flags(record, conflicts, low_evidence, components),
        next_actions=ex.next_actions(priority, record, filters, conflicts, low_evidence),
        portfolio_conflicts=conflicts,
        low_evidence=low_evidence,
        duplicate_of=record.duplicate_of,
    )


def failed_result(record: CompanyRecord, error: str) -> ScreeningResult:
    """A HOLD placeholder when screening a record raised unexpectedly."""
    from app.models.enums import Priority

    record.processing_errors.append(error)
    return ScreeningResult(
        record_id=record.record_id, company_name=record.name,
        data_confidence=DataConfidence(score=0.0, label="Low", calculation="not computed (processing error)"),
        classification=Priority.HOLD, classification_path=[f"Processing error → HOLD: {error}"],
        diligence_flags=[f"PROCESSING ERROR: {error}"], next_actions=["Request deck"],
        missing_info=["Screening could not be completed"], duplicate_of=record.duplicate_of,
    )
