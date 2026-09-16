from __future__ import annotations

from app.models.enums import (
    ConfidenceLevel,
    CriterionOrigin,
    FilterStatus,
    HardFilterOutcome,
    HardFilterType,
    SourceType,
)
from app.screening.hard_filters import evaluate_hard_filters, hard_filter_outcome
from tests.conftest import acceptance_criteria, good_company, make_record


def _status(record, criteria, kind):
    enabled, _w = criteria.effective_hard_filters()
    results = evaluate_hard_filters(record, criteria, enabled, [], has_portfolio=False)
    return next(r for r in results if r.filter == kind)


def test_good_company_passes_all(cfg, criteria):
    enabled, _ = criteria.effective_hard_filters()
    results = evaluate_hard_filters(good_company(cfg), criteria, enabled, [], has_portfolio=False)
    assert all(r.status == FilterStatus.PASS for r in results), [r.reason for r in results]
    assert hard_filter_outcome(results) == HardFilterOutcome.PASSED


def test_sector_stage_geography_mismatch_fail(cfg, criteria):
    assert _status(good_company(cfg, sector=["Consumer Products"], customer_type=["B2C"]), criteria,
                   HardFilterType.SECTOR).status == FilterStatus.FAIL
    assert _status(good_company(cfg, stage="Series B"), criteria, HardFilterType.STAGE).status == FilterStatus.FAIL
    canada = {"country": "Canada", "region": "North America", "state": None, "city": "toronto"}
    assert _status(good_company(cfg, headquarters=canada), criteria,
                   HardFilterType.GEOGRAPHY).status == FilterStatus.FAIL


def test_excluded_sector_fails(cfg, criteria):
    record = good_company(cfg, sector=["Medical Devices"])
    assert _status(record, criteria, HardFilterType.EXCLUDED_SECTOR).status == FilterStatus.FAIL


def test_raise_too_small_and_too_large(cfg, criteria):
    small = _status(good_company(cfg, amount_raising=5e5, amount_committed=None), criteria, HardFilterType.RAISE_RANGE)
    large = _status(good_company(cfg, amount_raising=8e6), criteria, HardFilterType.RAISE_RANGE)
    assert small.status == large.status == FilterStatus.FAIL
    assert "below" in small.reason and "above" in large.reason


def test_check_size_fails_when_round_is_nearly_full(cfg, criteria):
    record = good_company(cfg, amount_raising=1.2e6, amount_committed=1.1e6)
    result = _status(record, criteria, HardFilterType.CHECK_SIZE)
    assert result.status == FilterStatus.FAIL and "$100K" in result.reason


def test_missing_data_is_unknown_never_fail(cfg, criteria):
    record = make_record(cfg, description="Something")
    enabled, _ = criteria.effective_hard_filters()
    results = evaluate_hard_filters(record, criteria, enabled, [], has_portfolio=False)
    assert all(r.status == FilterStatus.UNKNOWN for r in results), [(r.filter, r.status) for r in results]
    assert hard_filter_outcome(results) == HardFilterOutcome.NEEDS_DILIGENCE


def test_inferred_company_data_gives_review_not_fail(cfg, criteria):
    record = make_record(cfg, sector=["Consumer Products"], strength=ConfidenceLevel.INFERRED,
                         source=SourceType.DECK)
    assert _status(record, criteria, HardFilterType.SECTOR).status == FilterStatus.REVIEW


def test_adjacent_sector_is_review(cfg, criteria):
    record = good_company(cfg, sector=["AI / Machine Learning"], customer_type=None)
    result = _status(record, criteria, HardFilterType.SECTOR)
    assert result.status == FilterStatus.REVIEW and "adjacent" in result.reason


def test_traction_filter(cfg, criteria):
    pre = make_record(cfg, revenue=0.0, pre_revenue=True)
    assert _status(pre, criteria, HardFilterType.TRACTION).status == FilterStatus.FAIL
    pilots = make_record(cfg, revenue=0.0, pre_revenue=True, pilots=3)
    assert _status(pilots, criteria, HardFilterType.TRACTION).status == FilterStatus.PASS
    unknown = make_record(cfg, description="x")
    assert _status(unknown, criteria, HardFilterType.TRACTION).status == FilterStatus.UNKNOWN


def test_inferred_criterion_cannot_be_a_hard_filter(cfg):
    criteria = acceptance_criteria(origins={"preferred_stages": CriterionOrigin.INFERRED})
    enabled, warnings = criteria.effective_hard_filters()
    assert HardFilterType.STAGE not in enabled
    assert any("inferred" in w for w in warnings)
    # evaluated as a soft preference: a mismatch is reported but not hard
    result = _status(good_company(cfg, stage="Series B"), criteria, HardFilterType.STAGE)
    assert result.status == FilterStatus.FAIL and result.is_hard is False


def test_soft_criteria_do_not_fail_outcome(cfg):
    criteria = acceptance_criteria(hard_filters=[])
    enabled, _ = criteria.effective_hard_filters()
    results = evaluate_hard_filters(good_company(cfg, stage="Series B"), criteria, enabled, [], has_portfolio=False)
    assert hard_filter_outcome(results) == HardFilterOutcome.PASSED


def test_hard_filter_without_criterion_is_ignored_with_warning():
    criteria = acceptance_criteria(min_revenue=None, hard_filters=[HardFilterType.REVENUE_MIN])
    enabled, warnings = criteria.effective_hard_filters()
    assert not enabled and "not set" in warnings[0]


def test_business_model_filter(cfg):
    criteria = acceptance_criteria(product_type_preference=["Software"], hard_filters=[HardFilterType.BUSINESS_MODEL])
    b2c = good_company(cfg, customer_type=["B2C"])
    assert _status(b2c, criteria, HardFilterType.BUSINESS_MODEL).status == FilterStatus.FAIL
    hybrid = good_company(cfg, product_type="Hybrid")
    assert _status(hybrid, criteria, HardFilterType.BUSINESS_MODEL).status == FilterStatus.REVIEW
