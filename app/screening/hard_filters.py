"""Deterministic hard filters.

A filter FAILS only when (1) the investor enabled it as hard, (2) its criterion is explicit, and
(3) the company value that breaches it is VERIFIED or HIGH CONFIDENCE. A breach supported only by
INFERRED or CONFLICTING data is REVIEW. Missing data is UNKNOWN — never a failure.
Configured-but-soft criteria are still evaluated and reported (is_hard=False) so explanations can
mention them; they only affect the score.
"""

from __future__ import annotations

from app.extraction import taxonomy as tx
from app.extraction.normalization import format_money
from app.models.company import CompanyRecord
from app.models.enums import (
    ConfidenceLevel,
    ConflictLabel,
    FilterStatus,
    HardFilterOutcome,
    HardFilterType,
    LeadPreference,
)
from app.models.investor import InvestmentCriteria
from app.models.screening import HardFilterResult, PortfolioConflict

TRUSTED = {ConfidenceLevel.VERIFIED, ConfidenceLevel.HIGH_CONFIDENCE}
_ORDER = [ConfidenceLevel.MISSING, ConfidenceLevel.CONFLICTING, ConfidenceLevel.INFERRED,
          ConfidenceLevel.HIGH_CONFIDENCE, ConfidenceLevel.VERIFIED]


def cite(record: CompanyRecord, name: str, display: str | None = None) -> str:
    fv = record.get(name)
    if not fv.present:
        return f"{name}: missing"
    value = display if display is not None else fv.normalized
    return f"{name} = {value} [{fv.confidence.value}; {fv.source_summary()}]"


def _weakest(record: CompanyRecord, names: list[str]) -> ConfidenceLevel:
    levels = [record.confidence(n) for n in names if record.has(n)]
    return min(levels, key=_ORDER.index) if levels else ConfidenceLevel.MISSING


def _verdict(kind: HardFilterType, mismatch: bool | None, confidence: ConfidenceLevel, *, fail_reason: str,
             pass_reason: str, fields: list[str], evidence: list[str], is_hard: bool) -> HardFilterResult:
    if mismatch is None:
        return HardFilterResult(filter=kind, status=FilterStatus.UNKNOWN, is_hard=is_hard, fields=fields,
                                evidence=evidence, reason=f"Cannot check: {fail_reason}")
    if not mismatch:
        return HardFilterResult(filter=kind, status=FilterStatus.PASS, is_hard=is_hard, fields=fields,
                                evidence=evidence, reason=pass_reason)
    if confidence in TRUSTED:
        return HardFilterResult(filter=kind, status=FilterStatus.FAIL, is_hard=is_hard, fields=fields,
                                evidence=evidence, reason=fail_reason)
    return HardFilterResult(filter=kind, status=FilterStatus.REVIEW, is_hard=is_hard, fields=fields,
                            evidence=evidence,
                            reason=f"Probable: {fail_reason} (based on {confidence.value.lower()} data — confirm)")


def company_location(record: CompanyRecord) -> tx.Location | None:
    hq = record.value("headquarters")
    if isinstance(hq, dict):
        return tx.Location(hq.get("country"), hq.get("region"), hq.get("state"), hq.get("city"))
    return None


def evaluate_hard_filters(record: CompanyRecord, criteria: InvestmentCriteria, enabled: set[HardFilterType],
                          conflicts: list[PortfolioConflict], has_portfolio: bool) -> list[HardFilterResult]:
    results: list[HardFilterResult] = []
    c = criteria
    sectors = list(record.value("sector") or [])

    if c.preferred_sectors:
        preferred = tx.expand_sector_preferences(c.preferred_sectors)
        mismatch = None if not sectors else not (set(sectors) & preferred)
        groups = {tx.sector_group(s) for s in preferred}
        adjacent = [s for s in sectors if tx.sector_group(s) in groups]
        result = _verdict(
            HardFilterType.SECTOR, mismatch, record.confidence("sector"),
            fail_reason=f"sector {', '.join(sectors) or 'unknown'} is outside {', '.join(c.preferred_sectors)}",
            pass_reason=f"sector {', '.join(sorted(set(sectors) & preferred))} is in the mandate",
            fields=["sector"], evidence=[cite(record, "sector")], is_hard=HardFilterType.SECTOR in enabled)
        if mismatch and adjacent:
            # An adjacent sector (same group) is a probable mismatch to confirm, never an automatic exclusion.
            result.status = FilterStatus.REVIEW
            result.reason = (f"Probable: {', '.join(adjacent)} is adjacent to "
                             f"{', '.join(c.preferred_sectors)} but not a direct match (confirm)")
        results.append(result)
    if c.excluded_sectors:
        excluded = tx.expand_sector_preferences(c.excluded_sectors)
        hit = sorted(set(sectors) & excluded)
        results.append(_verdict(
            HardFilterType.EXCLUDED_SECTOR, None if not sectors else bool(hit), record.confidence("sector"),
            fail_reason=f"company is in excluded sector {', '.join(hit)}",
            pass_reason="not in an excluded sector", fields=["sector"], evidence=[cite(record, "sector")],
            is_hard=HardFilterType.EXCLUDED_SECTOR in enabled))
    if c.preferred_stages:
        stage = record.value("stage")
        results.append(_verdict(
            HardFilterType.STAGE, None if not stage else stage not in c.preferred_stages, record.confidence("stage"),
            fail_reason=f"stage {stage or 'unknown'} is outside {', '.join(c.preferred_stages)}",
            pass_reason=f"{stage} is a target stage", fields=["stage"], evidence=[cite(record, "stage")],
            is_hard=HardFilterType.STAGE in enabled))
    if c.geographic_focus:
        focuses = [f for f in (tx.parse_geo_focus(g) for g in c.geographic_focus) if f]
        loc = company_location(record)
        if not focuses:
            mismatch = None
        elif loc is None or (loc.country is None and loc.region is None):
            mismatch = None
        else:
            mismatch = not any(f.matches(loc) for f in focuses)
        results.append(_verdict(
            HardFilterType.GEOGRAPHY, mismatch, record.confidence("headquarters"),
            fail_reason=f"headquarters {loc.label() if loc else 'unknown'} is outside {', '.join(c.geographic_focus)}",
            pass_reason=f"headquartered in {loc.label() if loc else ''}, within the focus",
            fields=["headquarters"], evidence=[cite(record, "headquarters", loc.label() if loc else None)],
            is_hard=HardFilterType.GEOGRAPHY in enabled))
    if c.min_raise is not None or c.max_raise is not None:
        amount = record.value("amount_raising")
        mismatch = None
        reason = "round size unknown"
        if isinstance(amount, (int, float)):
            too_small = c.min_raise is not None and amount < c.min_raise
            too_large = c.max_raise is not None and amount > c.max_raise
            mismatch = too_small or too_large
            reason = (f"raise {format_money(amount)} is below the {format_money(c.min_raise)} minimum" if too_small
                      else f"raise {format_money(amount)} is above the {format_money(c.max_raise)} maximum")
        results.append(_verdict(
            HardFilterType.RAISE_RANGE, mismatch, record.confidence("amount_raising"), fail_reason=reason,
            pass_reason=f"raise {format_money(amount if isinstance(amount, (int, float)) else None)} is within the range",
            fields=["amount_raising"], evidence=[cite(record, "amount_raising", format_money(amount) if amount else None)],
            is_hard=HardFilterType.RAISE_RANGE in enabled))
    if c.min_check is not None:
        amount = record.value("amount_raising")
        committed = record.value("amount_committed")
        mismatch = None
        remaining = None
        if isinstance(amount, (int, float)):
            remaining = amount - (committed if isinstance(committed, (int, float)) else 0)
            mismatch = remaining < c.min_check or amount < c.min_check
        used = ["amount_raising"] + (["amount_committed"] if isinstance(committed, (int, float)) else [])
        results.append(_verdict(
            HardFilterType.CHECK_SIZE, mismatch, _weakest(record, used),
            fail_reason=f"only {format_money(remaining)} of the round appears open, below the "
                        f"{format_money(c.min_check)} minimum check",
            pass_reason=f"{format_money(remaining)} open allocation fits a {format_money(c.min_check)}+ check",
            fields=used, evidence=[cite(record, n) for n in used], is_hard=HardFilterType.CHECK_SIZE in enabled))
    if c.min_revenue is not None:
        revenue = record.value("annual_revenue")
        results.append(_verdict(
            HardFilterType.REVENUE_MIN, None if revenue is None else revenue < c.min_revenue,
            record.confidence("annual_revenue"),
            fail_reason=f"annual revenue {format_money(revenue)} is below the {format_money(c.min_revenue)} minimum",
            pass_reason=f"annual revenue {format_money(revenue)} meets the minimum",
            fields=["annual_revenue"], evidence=[cite(record, "annual_revenue", format_money(revenue))],
            is_hard=HardFilterType.REVENUE_MIN in enabled))
    if c.traction_required:
        results.append(_traction_filter(record, HardFilterType.TRACTION in enabled))
    bm = _business_model_filter(record, c, HardFilterType.BUSINESS_MODEL in enabled)
    if bm:
        results.append(bm)
    if c.capital_intensity_tolerance is not None:
        level = record.value("capital_intensity")
        results.append(_verdict(
            HardFilterType.CAPITAL_INTENSITY,
            None if not level else not tx.tolerance_allows(c.capital_intensity_tolerance.value, level),
            record.confidence("capital_intensity"),
            fail_reason=f"{level} capital intensity exceeds the investor's {c.capital_intensity_tolerance.value} tolerance",
            pass_reason=f"{level} capital intensity is within tolerance", fields=["capital_intensity"],
            evidence=[cite(record, "capital_intensity")], is_hard=HardFilterType.CAPITAL_INTENSITY in enabled))
    if c.regulatory_tolerance is not None:
        level = record.value("regulatory_intensity")
        results.append(_verdict(
            HardFilterType.REGULATORY,
            None if not level else not tx.tolerance_allows(c.regulatory_tolerance.value, level),
            record.confidence("regulatory_intensity"),
            fail_reason=f"{level} regulatory exposure exceeds the investor's {c.regulatory_tolerance.value} tolerance",
            pass_reason=f"{level} regulatory exposure is within tolerance", fields=["regulatory_intensity"],
            evidence=[cite(record, "regulatory_intensity")], is_hard=HardFilterType.REGULATORY in enabled))
    if has_portfolio:
        worst = [x for x in conflicts if x.label == ConflictLabel.CONFLICT]
        review = [x for x in conflicts if x.label == ConflictLabel.REVIEW]
        if worst:
            status = FilterStatus.FAIL
            reason = f"{worst[0].relation} of portfolio company {worst[0].portfolio_company}"
        elif review:
            status = FilterStatus.REVIEW
            reason = f"possible overlap with portfolio company {review[0].portfolio_company} ({review[0].relation})"
        else:
            status = FilterStatus.PASS
            reason = "no obvious portfolio conflict"
        results.append(HardFilterResult(filter=HardFilterType.PORTFOLIO_CONFLICT, status=status, reason=reason,
                                        fields=["description", "sector"],
                                        evidence=[x.explanation for x in (worst or review)][:2],
                                        is_hard=HardFilterType.PORTFOLIO_CONFLICT in enabled))
    return results


def _traction_filter(record: CompanyRecord, is_hard: bool) -> HardFilterResult:
    revenue = record.value("annual_revenue")
    counts = {n: record.value(n) for n in ("customers", "pilots", "lois")}
    evidence = [cite(record, n) for n in ("annual_revenue", "customers", "pilots", "lois") if record.has(n)]
    positive = [n for n, v in counts.items() if isinstance(v, (int, float)) and v > 0]
    if isinstance(revenue, (int, float)) and revenue > 0:
        positive.insert(0, "annual_revenue")
    if positive:
        labels = {"annual_revenue": f"revenue {format_money(revenue)}", "customers": f"{counts['customers']} customers",
                  "pilots": f"{counts['pilots']} pilots", "lois": f"{counts['lois']} LOIs"}
        return HardFilterResult(filter=HardFilterType.TRACTION, status=FilterStatus.PASS, is_hard=is_hard,
                                fields=positive, evidence=evidence,
                                reason="commercial traction: " + ", ".join(labels[p] for p in positive))
    explicit_none = record.value("pre_revenue") is True or revenue == 0
    if not explicit_none:
        return HardFilterResult(filter=HardFilterType.TRACTION, status=FilterStatus.UNKNOWN, is_hard=is_hard,
                                fields=["annual_revenue", "customers"], evidence=evidence,
                                reason="Cannot check: no revenue, customer, pilot or LOI data")
    basis = "pre_revenue" if record.value("pre_revenue") is True else "annual_revenue"
    return _verdict(HardFilterType.TRACTION, True, record.confidence(basis),
                    fail_reason="no commercial traction: pre-revenue with no customers, pilots or LOIs reported",
                    pass_reason="", fields=[basis], evidence=evidence or [cite(record, basis)], is_hard=is_hard)


def _business_model_filter(record: CompanyRecord, c: InvestmentCriteria, is_hard: bool) -> HardFilterResult | None:
    if not (c.excluded_business_models or c.customer_type_preference or c.product_type_preference):
        return None
    failures: list[str] = []
    reviews: list[str] = []
    unknown: list[str] = []
    fields: list[str] = []
    triggered: list[str] = []
    models = record.value("business_model") or []
    if c.excluded_business_models:
        fields.append("business_model")
        if not models:
            unknown.append("business model")
        else:
            hit = sorted(set(models) & set(c.excluded_business_models))
            if hit:
                triggered.append("business_model")
                (failures if record.confidence("business_model") in TRUSTED else reviews).append(
                    f"excluded business model {', '.join(hit)}")
    customers = record.value("customer_type") or []
    if c.customer_type_preference:
        fields.append("customer_type")
        if not customers:
            unknown.append("customer type")
        elif not set(customers) & set(c.customer_type_preference):
            triggered.append("customer_type")
            (failures if record.confidence("customer_type") in TRUSTED else reviews).append(
                f"sells {'/'.join(customers)}, not {'/'.join(c.customer_type_preference)}")
    product = record.value("product_type")
    if c.product_type_preference:
        fields.append("product_type")
        if not product:
            unknown.append("product type")
        elif product not in c.product_type_preference:
            triggered.append("product_type")
            if product == "Hybrid":
                reviews.append("hardware + software product; confirm fit with "
                               f"{'/'.join(c.product_type_preference)} preference")
            else:
                (failures if record.confidence("product_type") in TRUSTED else reviews).append(
                    f"{product.lower()} product, not {'/'.join(c.product_type_preference)}")
    evidence = [cite(record, f) for f in fields]
    kind = HardFilterType.BUSINESS_MODEL
    if failures:
        return HardFilterResult(filter=kind, status=FilterStatus.FAIL, is_hard=is_hard, fields=triggered,
                                evidence=evidence, reason="; ".join(failures))
    if reviews:
        return HardFilterResult(filter=kind, status=FilterStatus.REVIEW, is_hard=is_hard, fields=triggered,
                                evidence=evidence, reason="Probable: " + "; ".join(reviews) + " (confirm)")
    if unknown and len(unknown) == len(fields):
        return HardFilterResult(filter=kind, status=FilterStatus.UNKNOWN, is_hard=is_hard, fields=fields,
                                evidence=evidence, reason="Cannot check: " + ", ".join(unknown) + " unknown")
    return HardFilterResult(filter=kind, status=FilterStatus.PASS, is_hard=is_hard, fields=fields, evidence=evidence,
                            reason="business model fits the mandate")


def hard_filter_outcome(results: list[HardFilterResult]) -> HardFilterOutcome:
    hard = [r for r in results if r.is_hard]
    if any(r.status == FilterStatus.FAIL for r in hard):
        return HardFilterOutcome.FAILED
    if any(r.status in {FilterStatus.REVIEW, FilterStatus.UNKNOWN} for r in hard):
        return HardFilterOutcome.NEEDS_DILIGENCE
    return HardFilterOutcome.PASSED


def lead_fit(record: CompanyRecord, preference: LeadPreference | None) -> tuple[float | None, str]:
    """Shared lead/follow rule for scoring (None fraction = missing data)."""
    lead = record.value("lead_investor")
    if preference in (None, LeadPreference.EITHER):
        return None, "no lead/follow preference"
    if not lead:
        return None, "lead investor not reported"
    if preference == LeadPreference.FOLLOW:
        return 1.0, f"a lead is named ({lead}); investor prefers to follow"
    return 0.3, f"a lead is already named ({lead}); investor prefers to lead"
