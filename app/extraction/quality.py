"""Record-level quality checks. Anomalies are flagged, never silently corrected."""

from __future__ import annotations

from app.config import ScreeningConfig
from app.extraction.normalization import format_money
from app.models.company import Anomaly, CompanyRecord
from app.models.enums import ConfidenceLevel, Severity

MONEY_FIELDS = ("amount_raising", "amount_raised", "amount_committed", "valuation", "revenue", "arr", "mrr",
                "market_size")
FIELD_LABELS = {
    "name": "company name", "website": "website", "sector": "sector", "stage": "stage",
    "amount_raising": "raise amount", "amount_raised": "capital raised to date",
    "amount_committed": "committed amount", "valuation": "valuation", "revenue": "revenue", "arr": "ARR",
    "mrr": "MRR", "customers": "customer count", "headquarters": "headquarters", "market_size": "market size",
    "revenue_growth": "revenue growth", "gross_margin": "gross margin", "lead_investor": "lead investor",
    "burn": "burn", "runway": "runway", "pilots": "pilots", "lois": "LOIs", "description": "description",
    "customer_type": "customer type", "business_model": "business model",
}
# Stage -> (lowest, highest) plausible round size; outside it is an INFO flag only.
STAGE_RAISE_RANGE = {"Pre-Seed": (0, 5e6), "Seed": (1e5, 1.5e7), "Series A": (1e6, 6e7),
                     "Series B": (5e6, 2e8), "Series C": (1e7, 5e8), "Growth": (1e7, 5e9)}


def _add(record: CompanyRecord, code: str, message: str, field: str | None = None,
         severity: Severity = Severity.WARNING) -> None:
    if not any(a.code == code and a.field == field for a in record.anomalies):
        record.anomalies.append(Anomaly(code=code, severity=severity, field=field, message=message))


def check_record(record: CompanyRecord, cfg: ScreeningConfig) -> None:
    p = cfg.plausibility
    for name, fv in record.fields.items():
        if fv.confidence == ConfidenceLevel.CONFLICTING:
            code = "CONFLICTING_RAISE_VALUES" if name == "amount_raising" else "CONFLICTING_DATA"
            _add(record, code, f"Conflicting {FIELD_LABELS.get(name, name)}: {fv.note or 'sources disagree'}", name)

    for name in MONEY_FIELDS:
        value = record.value(name)
        if isinstance(value, (int, float)) and value < 0:
            _add(record, "NEGATIVE_VALUE", f"{FIELD_LABELS.get(name, name).capitalize()} is negative "
                                           f"({format_money(value)}).", name)

    revenue = record.value("annual_revenue")
    if isinstance(revenue, (int, float)) and revenue > p.max_startup_revenue:
        _add(record, "IMPLAUSIBLE_REVENUE", f"Annual revenue of {format_money(revenue)} is implausible for a "
                                            "startup; check units.", "annual_revenue")
    valuation = record.value("valuation")
    if isinstance(valuation, (int, float)) and valuation > 0 and not p.min_valuation <= valuation <= p.max_valuation:
        _add(record, "IMPLAUSIBLE_VALUATION", f"Valuation of {format_money(valuation)} is outside the plausible "
                                              "range; check units.", "valuation")
    raise_amount = record.value("amount_raising")
    if isinstance(raise_amount, (int, float)):
        if raise_amount > p.max_raise:
            _add(record, "IMPLAUSIBLE_RAISE", f"Raise of {format_money(raise_amount)} is implausible; check units.",
                 "amount_raising")
        if isinstance(valuation, (int, float)) and valuation > 0 and raise_amount > valuation:
            _add(record, "RAISE_EXCEEDS_VALUATION",
                 f"Raise ({format_money(raise_amount)}) is greater than valuation ({format_money(valuation)}).",
                 "amount_raising", Severity.ERROR)
        committed = record.value("amount_committed")
        if isinstance(committed, (int, float)) and committed > raise_amount * 1.05:
            _add(record, "COMMITTED_EXCEEDS_RAISE",
                 f"Committed ({format_money(committed)}) exceeds the round size ({format_money(raise_amount)}).",
                 "amount_committed")
        stage = record.value("stage")
        if stage in STAGE_RAISE_RANGE and raise_amount > 0:
            low, high = STAGE_RAISE_RANGE[stage]
            if not low <= raise_amount <= high:
                _add(record, "STAGE_RAISE_MISMATCH", f"A {format_money(raise_amount)} raise is unusual for {stage}.",
                     "stage", Severity.INFO)
    growth = record.value("revenue_growth")
    if isinstance(growth, (int, float)) and (growth > 5000 or growth < -100):
        _add(record, "IMPLAUSIBLE_GROWTH", f"Revenue growth of {growth:,.0f}% is implausible.", "revenue_growth")
    margin = record.value("gross_margin")
    if isinstance(margin, (int, float)) and not -100 <= margin <= 100:
        _add(record, "IMPLAUSIBLE_MARGIN", f"Gross margin of {margin:,.0f}% is outside −100%…100%.", "gross_margin")
    arr, mrr = record.value("arr"), record.value("mrr")
    if isinstance(arr, (int, float)) and isinstance(mrr, (int, float)) and arr > 0 and mrr > 0:
        if abs(arr - mrr * 12) / arr > 0.25:
            _add(record, "ARR_MRR_MISMATCH", f"ARR {format_money(arr)} is inconsistent with MRR "
                                             f"{format_money(mrr)} × 12.", "arr")
    if record.value("pre_revenue") and isinstance(revenue, (int, float)) and revenue > 0:
        _add(record, "PRE_REVENUE_CONFLICT", "Described as pre-revenue but revenue is reported.", "annual_revenue")
    if not record.has("name"):
        _add(record, "MISSING_NAME", "No company name found.", "name", Severity.ERROR)
