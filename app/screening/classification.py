"""Priority classification (docs/DESIGN.md §8). Rules are evaluated in order and the path
taken is returned for the audit trail."""

from __future__ import annotations

from app.config import ClassificationParams
from app.models.company import CompanyRecord
from app.models.enums import ConflictLabel, FilterStatus, Priority
from app.models.screening import HardFilterResult, PortfolioConflict

_CAP_ORDER = [Priority.A, Priority.B, Priority.C, Priority.HOLD, Priority.PASS]


def _cap(priority: Priority, ceiling: Priority) -> Priority:
    if priority in (Priority.HOLD, Priority.PASS):
        return priority
    return priority if _CAP_ORDER.index(priority) >= _CAP_ORDER.index(ceiling) else ceiling


def classify(record: CompanyRecord, filters: list[HardFilterResult], adjusted: float, confidence: float,
             conflicts: list[PortfolioConflict], params: ClassificationParams,
             *, ignore_hard_filters: bool = False) -> tuple[Priority, list[str], bool]:
    """Return (priority, decision path, low_evidence flag)."""
    path: list[str] = []
    low_evidence = confidence < params.low_evidence_confidence
    hard = [f for f in filters if f.is_hard]
    failed = [f for f in hard if f.status == FilterStatus.FAIL]
    if failed and not ignore_hard_filters:
        path.append("Rule 1: hard filter failed → PASS (" + "; ".join(f.filter.value for f in failed) + ")")
        return Priority.PASS, path, low_evidence
    path.append("Rule 1: no hard filter failed" + (" (hard filters ignored by analyst override)"
                                                   if ignore_hard_filters and failed else ""))

    missing_critical = [f for f in params.critical_fields if not record.has(f)]
    if confidence < params.hold_confidence or len(missing_critical) >= params.hold_missing_critical:
        reason = (f"data confidence {confidence:.0%} < {params.hold_confidence:.0%}"
                  if confidence < params.hold_confidence
                  else f"{len(missing_critical)} critical fields missing ({', '.join(missing_critical)})")
        path.append(f"Rule 2: {reason} → HOLD")
        return Priority.HOLD, path, low_evidence
    path.append(f"Rule 2: confidence {confidence:.0%}; critical fields missing: {len(missing_critical)}")

    if adjusted >= params.a_threshold:
        if confidence >= params.a_min_confidence:
            priority = Priority.A
            path.append(f"Rule 3: adjusted {adjusted:.1f} ≥ {params.a_threshold:g} and confidence ≥ "
                        f"{params.a_min_confidence:.0%} → PRIORITY A")
        else:
            priority = Priority.B
            path.append(f"Rule 3: adjusted {adjusted:.1f} ≥ {params.a_threshold:g} but confidence "
                        f"{confidence:.0%} < {params.a_min_confidence:.0%} → PRIORITY B (limited evidence)")
    elif adjusted >= params.b_threshold:
        priority = Priority.B
        path.append(f"Rule 4: adjusted {adjusted:.1f} ≥ {params.b_threshold:g} → PRIORITY B")
    elif adjusted >= params.c_threshold:
        priority = Priority.C
        path.append(f"Rule 5: adjusted {adjusted:.1f} ≥ {params.c_threshold:g} → PRIORITY C")
    else:
        path.append(f"Rule 6: adjusted {adjusted:.1f} < {params.c_threshold:g} → PASS (low overall fit)")
        return Priority.PASS, path, low_evidence

    review = [f for f in hard if f.status == FilterStatus.REVIEW]
    if review and not ignore_hard_filters:
        capped = _cap(priority, Priority.C)
        if capped != priority:
            path.append("Cap: probable hard-filter breach on unconfirmed data ("
                        + "; ".join(f.filter.value for f in review) + ") → PRIORITY C")
            priority = capped
    if any(c.label == ConflictLabel.CONFLICT for c in conflicts):
        capped = _cap(priority, Priority.C)
        if capped != priority:
            path.append("Cap: portfolio conflict → PRIORITY C")
            priority = capped
    return priority, path, low_evidence
