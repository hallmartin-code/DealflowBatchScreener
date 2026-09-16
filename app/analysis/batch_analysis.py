"""Batch-level statistics and the recommended next action (all deterministic)."""

from __future__ import annotations

import statistics
from collections import Counter

from app.config import ScreeningConfig
from app.extraction.normalization import RAISE_BUCKET_ORDER, raise_bucket
from app.extraction.taxonomy import STAGES
from app.models.company import CompanyRecord
from app.models.enums import ConfidenceLevel, ConflictLabel, FilterStatus, HardFilterOutcome, Priority
from app.models.screening import BatchSummary, ReasonCount, ScreeningResult
from app.screening.hard_filters import company_location

LOW_FIT_REASON = "Low overall fit (below Priority C threshold)"
CONFIRM_ACTIONS = {"Confirm revenue", "Confirm round size", "Resolve conflicting data", "Confirm regulatory status"}


def _ordered_counts(counter: Counter, order: list[str] | None = None, limit: int | None = None) -> dict[str, int]:
    if order:
        items = [(k, counter[k]) for k in order if counter.get(k)]
    else:
        items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0] == "Unknown", kv[0]))
    if limit and len(items) > limit:
        head = items[:limit]
        other = sum(v for _k, v in items[limit:])
        items = head + [("Other", other)]
    return dict(items)


def exclusion_reasons(results: list[ScreeningResult]) -> list[ReasonCount]:
    passes = [r for r in results if r.final_classification == Priority.PASS]
    if not passes:
        return []
    counter: Counter[str] = Counter()
    for r in passes:
        failed = [f.filter.value for f in r.hard_filters if f.is_hard and f.status == FilterStatus.FAIL]
        if failed:
            counter.update(set(failed))
        elif r.effective_classification == Priority.PASS and r.classification != Priority.PASS:
            counter["Analyst marked as pass"] += 1
        else:
            counter[LOW_FIT_REASON] += 1
    total = len(passes)
    return [ReasonCount(reason=k, count=v, pct=round(100 * v / total, 1))
            for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))]


def summarize(records: list[CompanyRecord], results: list[ScreeningResult], cfg: ScreeningConfig) -> BatchSummary:
    by_id = {r.record_id: r for r in records}
    unique = [r for r in results if r.duplicate_of is None]
    summary = BatchSummary(total_records=len(results), total_companies=len(unique),
                           duplicates_flagged=len(results) - len(unique))
    summary.priority_counts = {p.value: sum(1 for r in unique if r.final_classification == p) for p in Priority}
    outcomes = Counter(r.final_hard_filter_outcome for r in unique)
    summary.failing_hard_filters = outcomes.get(HardFilterOutcome.FAILED, 0)
    summary.needing_diligence = outcomes.get(HardFilterOutcome.NEEDS_DILIGENCE, 0)
    summary.passing_hard_filters = len(unique) - summary.failing_hard_filters
    summary.insufficient_information = summary.priority_counts.get(Priority.HOLD.value, 0)

    # Fit statistics describe companies that survived hard filtering (spec §6).
    scored = [r for r in unique if r.final_hard_filter_outcome != HardFilterOutcome.FAILED and r.components]
    if scored:
        finals = [r.final_score for r in scored]
        raws = [r.raw_score for r in scored]
        summary.average_fit = round(statistics.fmean(finals), 1)
        summary.median_fit = round(statistics.median(finals), 1)
        summary.average_raw_fit = round(statistics.fmean(raws), 1)
        summary.median_raw_fit = round(statistics.median(raws), 1)
        summary.average_confidence = round(statistics.fmean(r.data_confidence.score for r in scored), 3)

    stages: Counter[str] = Counter()
    sectors: Counter[str] = Counter()
    geos: Counter[str] = Counter()
    raises: Counter[str] = Counter()
    for r in unique:
        record = by_id.get(r.record_id)
        stages[r.stage] += 1
        sectors[r.sector.replace(" (B2B SW)", "")] += 1
        loc = company_location(record) if record else None
        geos[(loc.country or loc.region) if loc else "Unknown"] += 1
        raises[raise_bucket(r.raise_amount)] += 1
    summary.by_stage = _ordered_counts(stages, STAGES + ["Unknown"])
    summary.by_sector = _ordered_counts(sectors, limit=10)
    summary.by_geography = _ordered_counts(geos, limit=8)
    summary.by_raise = _ordered_counts(raises, RAISE_BUCKET_ORDER)
    summary.exclusion_reasons = exclusion_reasons(unique)
    summary.conflicting_data_companies = sum(
        1 for r in unique if by_id.get(r.record_id) and any(
            fv.confidence == ConfidenceLevel.CONFLICTING for fv in by_id[r.record_id].fields.values()))
    summary.portfolio_conflicts = sum(1 for r in unique
                                      if any(c.label != ConflictLabel.NONE for c in r.portfolio_conflicts))
    summary.anomaly_count = sum(len(rec.anomalies) for rec in records)
    summary.processing_errors = sum(1 for rec in records if rec.processing_errors)
    summary.recommended_action = recommended_action(summary, unique)
    return summary


def recommended_action(summary: BatchSummary, unique: list[ScreeningResult]) -> str:
    a_list = [r for r in unique if r.final_classification == Priority.A]
    b_list = [r for r in unique if r.final_classification == Priority.B]
    hold = summary.count(Priority.HOLD)
    sentences: list[str] = []

    def count(n: int, singular: str, plural: str) -> str:
        return f"{n} {singular if n == 1 else plural}"

    if a_list:
        confirm = sum(1 for r in a_list if CONFIRM_ACTIONS & set(r.next_actions))
        if len(a_list) == 1:
            sentences.append("Review the Priority A opportunity first.")
        else:
            sentences.append(f"Review the {len(a_list)} Priority A opportunities first.")
        if confirm:
            subject = "It requires" if len(a_list) == 1 else f"{confirm} {'requires' if confirm == 1 else 'require'}"
            sentences.append(f"{subject} confirmation of revenue, round size or conflicting data "
                             "before founder outreach.")
    elif b_list:
        sentences.append("No company met every core criterion with strong evidence; start with the "
                         f"{count(len(b_list), 'Priority B company', 'Priority B companies')}.")
    else:
        sentences.append("No company in this batch is a strong or potential match.")
    if a_list and b_list:
        sentences.append(f"Then work through {count(len(b_list), 'Priority B match', 'Priority B matches')}.")
    if hold:
        sentences.append(f"Request decks or core data for {count(hold, 'company', 'companies')} on Hold.")
    if summary.conflicting_data_companies:
        sentences.append(f"Resolve conflicting data on {summary.conflicting_data_companies} "
                         f"record{'s' if summary.conflicting_data_companies != 1 else ''}.")
    return " ".join(sentences)
