"""Reconcile observations into one FieldValue with a confidence label.

Rules (see docs/DESIGN.md §5):
* no observation                          -> MISSING
* one observation                         -> its own strength (HIGH CONFIDENCE or INFERRED)
* independent sources agree               -> VERIFIED (when at least one is HIGH CONFIDENCE)
* independent sources disagree            -> CONFLICTING (all candidates kept)
* one source repeats different values     -> INFERRED, with a note (e.g. a deck quoting two ARRs)

The preferred value is the strongest observation; ties go to the structured CRM field.
"""

from __future__ import annotations

from typing import Any

from app.models.company import FieldValue, Observation
from app.models.enums import ConfidenceLevel, SourceType

NUMERIC_KINDS = {"money", "percent", "count", "months"}
#: Free-text fields: differently worded sources are normal and never a conflict.
PROSE_KINDS = {"longtext"}
LIST_KINDS = {"sectors", "list"}

_STRENGTH_RANK = {ConfidenceLevel.VERIFIED: 3, ConfidenceLevel.HIGH_CONFIDENCE: 2, ConfidenceLevel.INFERRED: 1}
_SOURCE_RANK = {SourceType.ANALYST: 0, SourceType.CRM_FIELD: 1, SourceType.DECK: 2, SourceType.LLM_DECK: 3,
                SourceType.CRM_NOTES: 4, SourceType.LLM_CLASSIFICATION: 5,
                SourceType.DERIVED: 6}
_SOURCE_FAMILY = {SourceType.CRM_FIELD: "crm", SourceType.CRM_NOTES: "crm", SourceType.DECK: "deck",
                  SourceType.LLM_DECK: "deck", SourceType.ANALYST: "analyst", SourceType.DERIVED: "derived",
                  SourceType.LLM_CLASSIFICATION: "derived"}


def confidence_factor(level: ConfidenceLevel, factors: dict[str, float]) -> float:
    return float(factors.get(level.config_key, 0.0))


def _agree(kind: str, a: Any, b: Any, tolerance: float) -> bool:
    if a is None or b is None or kind in PROSE_KINDS:
        return True
    if kind in NUMERIC_KINDS:
        a, b = float(a), float(b)
        if a == b:
            return True
        scale = max(abs(a), abs(b))
        return scale == 0 or abs(a - b) / scale <= tolerance
    if kind == "location":
        if a.get("country") and b.get("country") and a["country"] != b["country"]:
            return False
        if a.get("state") and b.get("state") and a["state"] != b["state"]:
            return False
        if not a.get("country") and not b.get("country") and a.get("region") and b.get("region"):
            return a["region"] == b["region"]
        return True
    if kind in LIST_KINDS:
        return bool(set(a) & set(b)) if a and b else True
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    return a == b


def _sort_key(obs: Observation) -> tuple[int, int]:
    return (-_STRENGTH_RANK.get(obs.strength, 0), _SOURCE_RANK.get(obs.source.source_type, 9))


def resolve(field: str, kind: str, observations: list[Observation], tolerance: float) -> FieldValue:
    usable = [o for o in observations if o.normalized not in (None, [], "")]
    if not usable:
        note = "; ".join(n for o in observations if o.note for n in [o.note]) or None
        return FieldValue(field=field, original=observations[0].original if observations else None,
                          confidence=ConfidenceLevel.MISSING, observations=observations, note=note)
    ordered = sorted(usable, key=_sort_key)
    best = ordered[0]
    families: dict[str, list[Observation]] = {}
    for obs in ordered:
        families.setdefault(_SOURCE_FAMILY[obs.source.source_type], []).append(obs)

    notes: list[str] = [o.note for o in ordered if o.note]
    confidence = best.strength
    # Disagreement within one source family is a weakness, not an independent conflict.
    for fam, items in families.items():
        if any(not _agree(kind, items[0].normalized, o.normalized, tolerance) for o in items[1:]):
            if fam in {"crm", "deck"} and len(items) > 1:
                notes.append(f"{'CRM' if fam == 'crm' else 'Deck'} reports different values; "
                             f"using {items[0].original!r}")
            if items[0] is best and confidence == ConfidenceLevel.HIGH_CONFIDENCE and fam != "crm":
                confidence = ConfidenceLevel.INFERRED

    leaders = [items[0] for fam, items in families.items() if fam != "derived"]
    explicit = [o for o in leaders if _STRENGTH_RANK.get(o.strength, 0) >= 2]
    if len(explicit) >= 2:
        disagreements = [o for o in explicit[1:] if not _agree(kind, explicit[0].normalized, o.normalized, tolerance)]
        if disagreements:
            confidence = ConfidenceLevel.CONFLICTING
            values = "; ".join(f"{o.source.source_type.value}: {o.original}" for o in explicit)
            notes.insert(0, f"Sources disagree — {values}")
        else:
            confidence = ConfidenceLevel.VERIFIED
            notes.insert(0, "Confirmed by " + " and ".join(sorted({o.source.source_type.value for o in explicit})))
    elif len(leaders) >= 2:
        weak = [o for o in leaders if o is not best and not _agree(kind, best.normalized, o.normalized, tolerance)]
        if weak:
            notes.append("Other sources suggest " + "; ".join(f"{o.original} ({o.source.source_type.value}, "
                                                               f"{o.strength.value.lower()})" for o in weak))

    normalized = best.normalized
    if kind in LIST_KINDS and confidence != ConfidenceLevel.CONFLICTING:
        merged: list[Any] = []
        for obs in ordered:
            for item in obs.normalized:
                if item not in merged:
                    merged.append(item)
        normalized = merged

    return FieldValue(
        field=field,
        original=best.original,
        normalized=normalized,
        unit=best.unit,
        confidence=confidence,
        sources=[o.source for o in ordered],
        observations=observations,
        note="; ".join(dict.fromkeys(notes)) or None,
    )
