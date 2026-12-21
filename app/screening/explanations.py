"""Human-readable screening explanations: display fields, reasons, concerns, gaps, actions.

Text is assembled from rule outputs only; nothing here invents facts.
"""

from __future__ import annotations

import re

from app.extraction.normalization import format_money
from app.extraction.quality import FIELD_LABELS
from app.models.company import CompanyRecord
from app.models.enums import (
    ComponentStatus,
    ConfidenceLevel,
    ConflictLabel,
    FilterStatus,
    NextAction,
    Priority,
    Severity,
)
from app.models.screening import HardFilterResult, PortfolioConflict, ScoreComponent
from app.screening.hard_filters import company_location
from app.utils.text import first_sentence, truncate

#: Tie-break for reasons: the most distinctive evidence first.
REASON_ORDER = ["traction", "thesis", "sector", "strategic", "check_round", "stage", "market", "business_model",
                "geography"]
GAP_FIELDS = [
    ("sector", "Sector"), ("stage", "Funding stage"), ("amount_raising", "Round size"),
    ("annual_revenue", "Revenue / ARR"), ("customers", "Customer count"), ("headquarters", "Headquarters"),
    ("valuation", "Valuation"), ("amount_committed", "Committed amount"), ("lead_investor", "Lead investor"),
    ("description", "Company description"), ("market_size", "Market size"), ("website", "Website"),
]


def display_fields(record: CompanyRecord) -> dict[str, object]:
    sectors = [s for s in (record.value("sector") or [])]
    primary = next((s for s in sectors if s != "B2B Software"), sectors[0] if sectors else None)
    if "B2B Software" in sectors and primary != "B2B Software":
        sector = f"{primary} (B2B SW)"
    else:
        sector = primary or "Unknown"
    raise_amount = record.value("amount_raising")
    revenue = record.value("annual_revenue")
    customers = record.value("customers")
    pilots = record.value("pilots")
    if isinstance(revenue, (int, float)) and revenue > 0:
        basis = record.get("annual_revenue").note or ""
        label = "ARR" if "ARR" in basis else "rev."
        traction = f"{format_money(revenue)} {label}"
        if customers:
            traction += f", {customers} customers"
    elif customers:
        traction = f"{customers} customers"
    elif pilots:
        traction = f"{pilots} pilots"
    elif revenue == 0 or record.value("pre_revenue"):
        traction = "Pre-revenue"
    else:
        traction = "Unknown"
    loc = company_location(record)
    geography = loc.label() if loc else "Unknown"
    description = record.value("description") or ""
    if not description and record.value("sector"):
        description = f"{', '.join(record.value('sector'))} company"
    return {
        "description": first_sentence(str(description), 180),
        "sector": sector,
        "stage": record.value("stage") or "Unknown",
        "raise_display": format_money(raise_amount) if isinstance(raise_amount, (int, float)) else "Unknown",
        "raise_amount": raise_amount if isinstance(raise_amount, (int, float)) else None,
        "revenue_amount": revenue if isinstance(revenue, (int, float)) else None,
        "traction_display": traction,
        "geography": geography,
    }


def reasons_for_fit(components: list[ScoreComponent], filters: list[HardFilterResult]) -> list[str]:
    strong = [c for c in components if c.status in {ComponentStatus.EVIDENCED, ComponentStatus.PARTIAL}
              and c.fraction >= 0.7 and c.max_points > 0]
    strong.sort(key=lambda c: (-round(c.points), REASON_ORDER.index(c.key) if c.key in REASON_ORDER else 99))
    reasons: list[str] = []
    seen: set[str] = set()

    def push(text: str) -> None:
        # The score and its matching filter often say the same thing ("Headquartered in Columbus, OH, …").
        key = " ".join(re.findall(r"[a-z0-9$.]+", text.lower())[:4])
        if key not in seen and len(reasons) < 3:
            seen.add(key)
            reasons.append(truncate(text, 140))

    for c in strong:
        push(c.basis)
    for f in filters:
        if f.status == FilterStatus.PASS and f.reason:
            push(f.reason[0].upper() + f.reason[1:])
    return reasons


def concerns(components: list[ScoreComponent], filters: list[HardFilterResult], record: CompanyRecord,
             conflicts: list[PortfolioConflict], low_evidence: bool) -> list[str]:
    items: list[str] = []
    for f in filters:
        if f.status == FilterStatus.FAIL:
            prefix = "" if f.is_hard else "Soft mismatch: "
            items.append(prefix + f.reason[0].upper() + f.reason[1:])
    for f in filters:
        if f.status == FilterStatus.REVIEW and f.is_hard:
            items.append(f.reason)
    for c in conflicts:
        if c.label != ConflictLabel.NONE:
            items.append(f"Portfolio {c.label.value.lower()}: {c.relation} of {c.portfolio_company}")
    conflicting = [n for n, fv in record.fields.items() if fv.confidence == ConfidenceLevel.CONFLICTING]
    if conflicting:
        items.append("Conflicting data: " + ", ".join(FIELD_LABELS.get(n, n) for n in conflicting[:3]))
    weak = [c for c in components if c.status in {ComponentStatus.EVIDENCED, ComponentStatus.PARTIAL}
            and c.fraction < 0.5 and c.max_points > 0]
    weak.sort(key=lambda c: (-(c.max_points - c.points), c.key))
    items.extend(c.basis for c in weak)
    if low_evidence:
        items.append("Score rests on limited or inferred evidence")
    missing = [c for c in components if c.status == ComponentStatus.MISSING]
    if missing:
        items.append("No data for: " + ", ".join(c.label.replace(" Fit", "").lower() for c in missing[:3]))
    return [truncate(i, 150) for i in dict.fromkeys(items)][:3]


def missing_information(record: CompanyRecord, components: list[ScoreComponent]) -> list[str]:
    used_missing = {m for c in components for m in c.missing}
    out: list[str] = []
    for name, label in GAP_FIELDS:
        if record.has(name):
            continue
        critical = name in {"sector", "stage", "amount_raising", "annual_revenue", "headquarters"}
        if critical or name in used_missing or (name == "customers" and not record.has("annual_revenue")):
            out.append(label)
    if not record.decks and not record.has("description"):
        out.append("Pitch deck")
    return list(dict.fromkeys(out))


def diligence_flags(record: CompanyRecord, conflicts: list[PortfolioConflict], low_evidence: bool,
                    components: list[ScoreComponent]) -> list[str]:
    flags: list[str] = []
    for name, fv in record.fields.items():
        if fv.confidence == ConfidenceLevel.CONFLICTING:
            flags.append(f"CONFLICTING {FIELD_LABELS.get(name, name)}: {truncate(fv.note or '', 110)}")
    for anomaly in record.anomalies:
        if anomaly.severity in {Severity.WARNING, Severity.ERROR} and not anomaly.code.startswith("CONFLICTING"):
            flags.append(f"{anomaly.code.replace('_', ' ').title()}: {truncate(anomaly.message, 110)}")
    for c in conflicts:
        if c.label != ConflictLabel.NONE:
            flags.append(f"PORTFOLIO {c.label.value}: {c.explanation}")
    if record.duplicate_of:
        flags.append(f"DUPLICATE of {record.duplicate_of}: {record.duplicate_reason}")
    if low_evidence:
        inferred_points = sum(c.points for c in components if c.status == ComponentStatus.MISSING)
        flags.append(f"LOW EVIDENCE: data confidence below threshold ({inferred_points:.0f} pts are neutral credit)")
    for error in record.processing_errors:
        flags.append(f"PROCESSING ERROR: {error}")
    return list(dict.fromkeys(flags))


def next_actions(priority: Priority, record: CompanyRecord, filters: list[HardFilterResult],
                 conflicts: list[PortfolioConflict], low_evidence: bool) -> list[str]:
    actions: list[NextAction] = []
    if record.duplicate_of:
        actions.append(NextAction.MERGE_DUPLICATE)
    if priority == Priority.PASS:
        hard_failed = any(f.status == FilterStatus.FAIL and f.is_hard for f in filters)
        actions.append(NextAction.PASS)
        if not hard_failed:
            actions.append(NextAction.MONITOR)
        return [a.value for a in dict.fromkeys(actions)]

    confirmations: list[NextAction] = []
    if any(record.confidence(n) == ConfidenceLevel.CONFLICTING for n in record.fields):
        confirmations.append(NextAction.RESOLVE_CONFLICT)
    revenue_weak = record.confidence("annual_revenue") in {ConfidenceLevel.MISSING, ConfidenceLevel.INFERRED,
                                                           ConfidenceLevel.CONFLICTING}
    if revenue_weak:
        confirmations.append(NextAction.CONFIRM_REVENUE)
    if record.confidence("amount_raising") in {ConfidenceLevel.MISSING, ConfidenceLevel.INFERRED,
                                               ConfidenceLevel.CONFLICTING}:
        confirmations.append(NextAction.CONFIRM_ROUND)
    if record.value("regulatory_intensity") == "High" and not record.has("regulatory_status"):
        confirmations.append(NextAction.CONFIRM_REGULATORY)
    if any(c.label != ConflictLabel.NONE for c in conflicts):
        confirmations.append(NextAction.CHECK_PORTFOLIO)
    needs_deck = not record.decks and (not record.has("description") or low_evidence)

    if priority == Priority.HOLD:
        if needs_deck:
            actions.append(NextAction.REQUEST_DECK)
        if revenue_weak:
            actions.append(NextAction.REQUEST_FINANCIALS)
        actions.extend(confirmations)
        if not actions:
            actions.append(NextAction.REQUEST_DECK)
    elif priority == Priority.A:
        actions.append(NextAction.REVIEW_NOW)
        actions.extend(confirmations)
        actions.append(NextAction.FOUNDER_CALL)
    elif priority == Priority.B:
        actions.extend(confirmations)
        if needs_deck:
            actions.append(NextAction.REQUEST_DECK)
        actions.append(NextAction.FOUNDER_CALL)
    else:
        actions.extend(confirmations)
        actions.append(NextAction.MONITOR)
    return [a.value for a in dict.fromkeys(actions)]
