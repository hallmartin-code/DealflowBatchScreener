"""Per-company audit records (spec §20)."""

from __future__ import annotations

from app.config import ScreeningConfig
from app.models.company import CompanyRecord
from app.models.investor import InvestorProfile
from app.models.screening import AnalystOverride, CompanyAudit, ScreeningResult


def screening_rules_snapshot(profile: InvestorProfile, cfg: ScreeningConfig, enabled: list[str],
                             warnings: list[str]) -> dict:
    return {
        "criteria_fingerprint": profile.criteria.fingerprint(),
        "config_fingerprint": cfg.fingerprint(),
        "criteria": profile.criteria.model_dump(mode="json"),
        "hard_filters_enforced": enabled,
        "hard_filter_warnings": warnings,
        "weights": cfg.weights.model_dump(),
        "missing_credit": cfg.scoring.missing_credit,
        "confidence_floor": cfg.scoring.confidence_floor,
        "confidence_factors": cfg.confidence_factors,
        "thresholds": cfg.classification.model_dump(),
    }


def build_audit(record: CompanyRecord, result: ScreeningResult, rules: dict, overrides: list[AnalystOverride],
                cfg: ScreeningConfig) -> CompanyAudit:
    extracted = {
        name: [
            {"original": o.original, "normalized": o.normalized, "unit": o.unit, "strength": o.strength.value,
             "source": o.source.describe(), "method": o.source.method, "excerpt": o.source.excerpt, "note": o.note}
            for o in fv.observations
        ]
        for name, fv in record.fields.items() if fv.observations
    }
    normalized = {
        name: {"original": fv.original, "normalized": fv.normalized, "unit": fv.unit,
               "confidence": fv.confidence.value, "sources": [s.describe() for s in fv.sources], "note": fv.note}
        for name, fv in record.fields.items()
    }
    floor = cfg.scoring.confidence_floor
    return CompanyAudit(
        record_id=record.record_id,
        company_name=record.name,
        source_files=record.source_files,
        raw_import=record.raw,
        extracted=extracted,
        normalized=normalized,
        anomalies=record.anomalies,
        screening_rules=rules,
        hard_filters=result.hard_filters,
        score_components=result.components,
        raw_score=result.raw_score,
        confidence=result.data_confidence,
        adjusted_score=result.adjusted_score,
        adjustment_formula=f"Adjusted = Raw × ({floor:.4f} + {1 - floor:.4f} × DataConfidence)",
        classification=result.classification.value,
        classification_path=result.classification_path,
        overrides=[o for o in overrides if o.record_id == record.record_id],
        duplicate_of=record.duplicate_of,
        portfolio_conflicts=result.portfolio_conflicts,
    )
