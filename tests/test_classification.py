from __future__ import annotations

from app.config import load_config
from app.models.enums import ConflictLabel, FilterStatus, HardFilterType, Priority
from app.models.screening import HardFilterResult, PortfolioConflict
from app.screening.classification import classify
from tests.conftest import good_company, make_record


def hf(status, hard=True, kind=HardFilterType.STAGE):
    return HardFilterResult(filter=kind, status=status, reason="r", is_hard=hard)


def test_thresholds(cfg):
    record = good_company(cfg)
    p = cfg.classification
    assert classify(record, [], 80, 0.9, [], p)[0] == Priority.A
    assert classify(record, [], 65, 0.9, [], p)[0] == Priority.B
    assert classify(record, [], 50, 0.9, [], p)[0] == Priority.C
    low_fit = classify(record, [], 30, 0.9, [], p)
    assert low_fit[0] == Priority.PASS and "low overall fit" in low_fit[1][-1]


def test_configurable_thresholds(cfg):
    params = load_config(overrides={"classification": {"a_threshold": 90}}).classification
    assert classify(good_company(cfg), [], 80, 0.9, [], params)[0] == Priority.B


def test_hard_fail_is_pass_regardless_of_score(cfg):
    priority, path, _ = classify(good_company(cfg), [hf(FilterStatus.FAIL)], 99, 1.0, [], cfg.classification)
    assert priority == Priority.PASS and "Stage mismatch" in path[0]


def test_soft_fail_does_not_pass(cfg):
    priority, *_ = classify(good_company(cfg), [hf(FilterStatus.FAIL, hard=False)], 80, 0.9, [], cfg.classification)
    assert priority == Priority.A


def test_low_confidence_or_missing_critical_fields_hold(cfg):
    assert classify(good_company(cfg), [], 80, 0.2, [], cfg.classification)[0] == Priority.HOLD
    sparse = make_record(cfg, sector=["B2B Software"])
    assert classify(sparse, [], 80, 0.9, [], cfg.classification)[0] == Priority.HOLD


def test_high_score_with_weak_evidence_is_not_priority_a(cfg):
    priority, path, low = classify(good_company(cfg), [], 85, 0.5, [], cfg.classification)
    assert priority == Priority.B and low and "limited evidence" in path[-1]


def test_review_filter_and_portfolio_conflict_cap_at_c(cfg):
    assert classify(good_company(cfg), [hf(FilterStatus.REVIEW)], 85, 0.9, [], cfg.classification)[0] == Priority.C
    conflict = PortfolioConflict(label=ConflictLabel.CONFLICT, portfolio_company="X", relation="direct competitor",
                                 explanation="e")
    assert classify(good_company(cfg), [], 85, 0.9, [conflict], cfg.classification)[0] == Priority.C
