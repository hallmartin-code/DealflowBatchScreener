from __future__ import annotations

import pytest

from app.config import load_config
from app.models.enums import ComponentStatus, ConfidenceLevel, SourceType
from app.models.investor import InvestmentCriteria, InvestorProfile
from app.screening.scoring import score_record
from tests.conftest import acceptance_criteria, good_company, make_record


def profile(**changes) -> InvestorProfile:
    return InvestorProfile(name="Test", criteria=acceptance_criteria(key_terms=["workflow automation"], **changes))


def test_stage_fit_rule_is_explicit(cfg):
    components, *_ = score_record(good_company(cfg), profile(), [], cfg)
    stage = next(c for c in components if c.key == "stage")
    assert stage.points == stage.max_points
    assert stage.basis == "Investor targets Seed–Series A; company is raising Seed"
    assert stage.sources and "HIGH CONFIDENCE" in stage.sources[0]


def test_stage_distance_rules(cfg):
    for stage, fraction in (("Series B", 0.5), ("Series C", 0.2), ("Growth", 0.0), ("Pre-Seed", 0.5)):
        components, *_ = score_record(good_company(cfg, stage=stage), profile(), [], cfg)
        assert next(c for c in components if c.key == "stage").fraction == pytest.approx(fraction)


def test_total_is_100_and_every_component_is_explained(cfg):
    components, raw, conf, adjusted = score_record(good_company(cfg), profile(), [], cfg)
    configured = [c for c in components if c.status != ComponentStatus.NOT_CONFIGURED]
    assert sum(c.max_points for c in configured) == pytest.approx(100, abs=0.05)
    assert raw == pytest.approx(sum(c.points for c in components), abs=0.1)
    for c in configured:
        assert c.basis and 0 <= c.points <= c.max_points + 1e-6


def test_unconfigured_weight_is_redistributed(cfg):
    p = InvestorProfile(name="Minimal", criteria=InvestmentCriteria(preferred_stages=["Seed"]))
    components, raw, *_ = score_record(good_company(cfg), p, [], cfg)
    configured = {c.key: c for c in components if c.status != ComponentStatus.NOT_CONFIGURED}
    assert set(configured) == {"stage", "traction", "market"}
    assert configured["stage"].max_points == pytest.approx(15 * 100 / 35, abs=0.01)
    assert raw == pytest.approx(100, abs=0.2)


def test_missing_data_gets_neutral_credit_and_zero_confidence(cfg):
    record = make_record(cfg, sector=["B2B Software"], customer_type=["B2B"])
    components, raw, conf, adjusted = score_record(record, profile(), [], cfg)
    stage = next(c for c in components if c.key == "stage")
    assert stage.status == ComponentStatus.MISSING
    assert stage.fraction == pytest.approx(cfg.scoring.missing_credit)
    assert stage.confidence == 0
    assert "not treated as weakness" in stage.basis
    assert conf.score < 0.5 and adjusted < raw


def test_confidence_adjustment_formula(cfg):
    floor = cfg.scoring.confidence_floor
    assert round(87 * (floor + (1 - floor) * 0.72)) == 79  # the documented example
    _c, raw, conf, adjusted = score_record(good_company(cfg), profile(), [], cfg)
    assert adjusted == pytest.approx(round(raw * (floor + (1 - floor) * conf.score), 1), abs=0.05)


def test_inferred_data_lowers_confidence_not_raw_score(cfg):
    strong = good_company(cfg)
    weak = make_record(cfg, strength=ConfidenceLevel.INFERRED, source=SourceType.DECK,
                       **{k: v.normalized for k, v in strong.fields.items()
                          if k in {"sector", "customer_type", "stage", "amount_raising", "amount_committed",
                                   "headquarters", "arr", "customers", "description", "market_size", "valuation"}})
    _c1, raw1, conf1, adj1 = score_record(strong, profile(), [], cfg)
    _c2, raw2, conf2, adj2 = score_record(weak, profile(), [], cfg)
    assert raw1 == pytest.approx(raw2, abs=0.5)
    assert conf2.score < conf1.score and adj2 < adj1


def test_traction_ladder(cfg):
    cases = [(dict(arr=2e6), 1.0), (dict(arr=5e5), 0.8), (dict(arr=1e5), 0.6),
             (dict(arr=None, customers=10), 0.5), (dict(arr=None, customers=None, pilots=3), 0.35)]
    for values, expected in cases:
        components, *_ = score_record(good_company(cfg, **values), profile(), [], cfg)
        assert next(c for c in components if c.key == "traction").fraction == pytest.approx(expected), values


def test_check_round_subrules(cfg):
    components, *_ = score_record(good_company(cfg, amount_raising=5.5e6), profile(), [], cfg)
    check = next(c for c in components if c.key == "check_round")
    assert any("just outside" in r for r in check.rules)
    components, *_ = score_record(good_company(cfg, amount_committed=None), profile(), [], cfg)
    check = next(c for c in components if c.key == "check_round")
    assert any("committed amount unknown" in r for r in check.rules)


def test_weights_are_configurable():
    cfg = load_config(overrides={"weights": {"thesis": 0, "stage": 50}})
    from tests.conftest import good_company as gc

    components, *_ = score_record(gc(cfg), profile(), [], cfg)
    stage = next(c for c in components if c.key == "stage")
    thesis = next(c for c in components if c.key == "thesis")
    assert thesis.status == ComponentStatus.NOT_CONFIGURED
    # 100 − thesis 20 − stage 15 + stage 50 − unconfigured strategic 5 = 110
    assert stage.max_points == pytest.approx(50 * 100 / 110, abs=0.01)


def test_scoring_is_deterministic(cfg):
    first = score_record(good_company(cfg), profile(), [], cfg)
    second = score_record(good_company(cfg), profile(), [], cfg)
    assert first[1:] == second[1:]
    assert [c.model_dump() for c in first[0]] == [c.model_dump() for c in second[0]]
