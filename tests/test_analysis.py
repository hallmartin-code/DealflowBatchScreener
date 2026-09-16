"""Duplicate detection, batch statistics, ranking and overrides."""

from __future__ import annotations

import pytest

from app.analysis.batch_analysis import exclusion_reasons
from app.analysis.duplicate_detection import detect_duplicates
from app.models.enums import HardFilterOutcome, OverrideType, Priority
from app.models.screening import AnalystOverride
from app.pipeline import refresh_run
from tests.conftest import make_record


def test_duplicates_by_domain_name_and_crm_id(cfg):
    records = [
        make_record(cfg, "C1", "LedgerLoop", website="ledgerloop.com", arr=1e6),
        make_record(cfg, "C2", "LedgerLoop Inc.", website="ledgerloop.com"),
        make_record(cfg, "C3", "Shipwise Analytics"),
        make_record(cfg, "C4", "Shipwise Analytic"),
        make_record(cfg, "C5", "Unrelated Co"),
        make_record(cfg, "C6", "Other", crm_id="77"),
        make_record(cfg, "C7", "Other Name Entirely", crm_id="77"),
    ]
    for r in records:
        r.source_files = ["crm.csv"]
    groups = detect_duplicates(records, cfg.duplicates)
    by_id = {r.record_id: r for r in records}
    assert by_id["C2"].duplicate_of == "C1"  # the more complete record is primary
    assert "website domain" in by_id["C2"].duplicate_reason
    assert by_id["C4"].duplicate_of == "C3" or by_id["C3"].duplicate_of == "C4"
    assert by_id["C7"].duplicate_of == "C6" or by_id["C6"].duplicate_of == "C7"
    assert by_id["C5"].duplicate_of is None
    assert len(groups) == 3
    assert len(records) == 7  # nothing deleted


def test_similar_names_need_founder_evidence(cfg):
    # "brightwave" vs "brightwavesai" is ~87% similar: below the 92% name threshold, above the 80% founder one.
    a = make_record(cfg, "C1", "Brightwave", founders=["Ann Lee"])
    b = make_record(cfg, "C2", "Brightwaves AI", founders=["Ann Lee"])
    c = make_record(cfg, "C3", "Brightwater")
    detect_duplicates([a, b, c], cfg.duplicates)
    assert b.duplicate_of == "C1"
    assert c.duplicate_of is None


def test_sample_batch_statistics(sample_run):
    s = sample_run.summary
    # 26 CRM rows + 2 decks without a CRM match; 2 duplicate rows
    assert s.total_records == 28 and s.duplicates_flagged == 2 and s.total_companies == 26
    assert sum(s.priority_counts.values()) == s.total_companies
    assert s.failing_hard_filters + s.passing_hard_filters == s.total_companies
    assert s.median_fit is not None and s.average_fit is not None
    assert sum(s.by_stage.values()) == s.total_companies
    assert sum(s.by_raise.values()) == s.total_companies
    reasons = {r.reason: r for r in s.exclusion_reasons}
    assert "Raise outside mandate" in reasons and "Sector mismatch" in reasons
    passes = s.count(Priority.PASS)
    for r in s.exclusion_reasons:
        assert r.pct == pytest.approx(100 * r.count / passes, abs=0.1)
    assert s.recommended_action.startswith("Review the")


def test_ranking_order(sample_run):
    ranked = [r for r in sample_run.results if r.rank is not None]
    assert [r.rank for r in ranked] == list(range(1, len(ranked) + 1))
    orders = [r.final_classification.order for r in ranked]
    assert orders == sorted(orders)
    for a, b in zip(ranked, ranked[1:], strict=False):
        if a.final_classification == b.final_classification:
            assert a.final_score >= b.final_score
    assert all(r.rank is None for r in sample_run.results if r.duplicate_of or
               r.final_classification == Priority.PASS)


def test_expected_classifications(sample_run):
    by_name = {r.company_name: r for r in sample_run.results}
    assert by_name["VendorShield"].classification == Priority.A
    assert by_name["GlowBox"].classification == Priority.PASS
    assert by_name["Kinetix Bio"].classification == Priority.PASS
    assert by_name["Mapleleaf Payroll"].classification == Priority.PASS
    assert by_name["SeedSpark"].classification == Priority.PASS  # round nearly full
    assert by_name["OpenCanvas"].classification == Priority.HOLD
    assert by_name["Harbor AI"].classification == Priority.HOLD  # missing data never causes a pass
    assert by_name["Brightpath HR"].classification == Priority.C  # conflicting stage labels
    assert by_name["Shipwise"].duplicate_of is not None
    # deck-only company was discovered and screened
    assert by_name["Tidewater Compliance"].classification in (Priority.A, Priority.B)


def test_conflicting_crm_vs_deck_is_flagged(sample_run):
    stackwise = next(r for r in sample_run.records if r.name == "Stackwise")
    arr = stackwise.fields["arr"]
    assert arr.confidence.value == "CONFLICTING"
    assert "$1.8M" in arr.note and "$1.3M" in arr.note
    result = sample_run.result(stackwise.record_id)
    assert any("CONFLICTING" in f for f in result.diligence_flags)
    assert "Resolve conflicting data" in result.next_actions


def test_deck_and_crm_agreement_is_verified(sample_run):
    ledger = next(r for r in sample_run.records if r.name == "LedgerLoop")
    assert ledger.origin == "crm+deck"
    assert ledger.fields["arr"].confidence.value == "VERIFIED"


def test_overrides_preserve_system_values(sample_run, cfg):
    run = sample_run.model_copy(deep=True)
    target = next(r for r in run.results if r.company_name == "GlowBox")
    run.overrides = [
        AnalystOverride(record_id=target.record_id, override_type=OverrideType.PRIORITY,
                        original_value="PASS", new_value="PRIORITY B", reason="Partner interest"),
        AnalystOverride(record_id=target.record_id, override_type=OverrideType.NOTE, new_value="Call Tuesday",
                        reason="note"),
        AnalystOverride(record_id=target.record_id, override_type=OverrideType.FOUNDER_MEETING, new_value=True,
                        reason="scheduled"),
    ]
    refresh_run(run, cfg)
    target = run.result(target.record_id)
    assert target.classification == Priority.PASS  # system value untouched
    assert target.final_classification == Priority.B
    assert target.founder_meeting and target.analyst_notes and target.rank is not None
    assert run.summary.count(Priority.B) == sample_run.summary.count(Priority.B) + 1


def test_hard_filter_override_reclassifies(sample_run, cfg):
    run = sample_run.model_copy(deep=True)
    target = next(r for r in run.results if r.company_name == "PayTrellis")
    assert target.classification == Priority.PASS
    run.overrides = [AnalystOverride(record_id=target.record_id, override_type=OverrideType.HARD_FILTER,
                                     new_value=HardFilterOutcome.PASSED.value, reason="Round being resized")]
    refresh_run(run, cfg)
    target = run.result(target.record_id)
    assert target.final_classification in (Priority.A, Priority.B, Priority.C)
    assert target.final_hard_filter_outcome == HardFilterOutcome.PASSED


def test_latest_override_wins_and_reason_required(sample_run, cfg):
    from datetime import UTC, datetime, timedelta

    run = sample_run.model_copy(deep=True)
    rid = run.results[0].record_id
    now = datetime.now(UTC)
    run.overrides = [
        AnalystOverride(record_id=rid, override_type=OverrideType.SCORE, new_value=10, reason="b",
                        timestamp=now + timedelta(seconds=1)),
        AnalystOverride(record_id=rid, override_type=OverrideType.SCORE, new_value=90, reason="a", timestamp=now),
    ]
    refresh_run(run, cfg)
    assert run.result(rid).final_score == 10
    with pytest.raises(ValueError):
        AnalystOverride(record_id=rid, override_type=OverrideType.NOTE, new_value="x", reason="  ")


def test_exclusion_reasons_empty():
    assert exclusion_reasons([]) == []
