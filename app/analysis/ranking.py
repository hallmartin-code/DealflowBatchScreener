"""Deterministic ranking of screened companies (docs/DESIGN.md §9)."""

from __future__ import annotations

from app.models.enums import Priority
from app.models.screening import ScreeningResult

RANKED = {Priority.A, Priority.B, Priority.C, Priority.HOLD}


def _fraction(result: ScreeningResult, key: str) -> float:
    component = result.component(key)
    return component.fraction if component and component.max_points > 0 else 0.0


def sort_key(result: ScreeningResult) -> tuple:
    return (
        result.final_classification.order,
        -result.final_score,
        -result.data_confidence.score,
        -_fraction(result, "thesis"),
        -_fraction(result, "check_round"),
        -_fraction(result, "traction"),
        result.company_name.lower(),
        result.record_id,
    )


def rank_results(results: list[ScreeningResult]) -> list[ScreeningResult]:
    """Assign ranks to non-duplicate, non-pass results; return all results in display order."""
    ordered = sorted(results, key=lambda r: (r.duplicate_of is not None, sort_key(r)))
    rank = 0
    for result in ordered:
        if result.duplicate_of is None and result.final_classification in RANKED:
            rank += 1
            result.rank = rank
        else:
            result.rank = None
    return ordered
