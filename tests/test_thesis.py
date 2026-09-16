from __future__ import annotations

from app.extraction.thesis import interpret_thesis
from app.models.enums import CriterionOrigin, HardFilterType, LeadPreference
from app.models.investor import InvestmentCriteria, InvestorProfile

THESIS = ("We invest in B2B software companies from Seed through Series A in the United States. "
          "We write checks of $250K to $1M in rounds of $1M-$5M. Companies must have commercial traction. "
          "We do not invest in biotech or medical devices. We generally avoid consumer hardware. "
          "We prefer vertical SaaS and typically target 5% ownership. We prefer to co-invest alongside a lead.")


def rules_by_field(result):
    return {(r.field, r.origin): r for r in result.rules}


def test_explicit_rules():
    rules = rules_by_field(interpret_thesis(THESIS))
    assert rules[("preferred_sectors", CriterionOrigin.EXPLICIT)].value == ["B2B Software"]
    assert rules[("preferred_stages", CriterionOrigin.EXPLICIT)].value == ["Seed", "Series A"]
    assert rules[("geographic_focus", CriterionOrigin.EXPLICIT)].value == ["United States"]
    assert rules[("min_check", CriterionOrigin.EXPLICIT)].value == 250_000
    assert rules[("max_check", CriterionOrigin.EXPLICIT)].value == 1_000_000
    assert rules[("min_raise", CriterionOrigin.EXPLICIT)].value == 1_000_000
    assert rules[("max_raise", CriterionOrigin.EXPLICIT)].value == 5_000_000
    assert rules[("traction_required", CriterionOrigin.EXPLICIT)].value is True
    excluded = rules[("excluded_sectors", CriterionOrigin.EXPLICIT)]
    assert set(excluded.value) == {"Biotech / Therapeutics", "Medical Devices"} and excluded.as_exclusion


def test_inferred_rules_are_labeled_inferred():
    rules = rules_by_field(interpret_thesis(THESIS))
    assert rules[("excluded_sectors", CriterionOrigin.INFERRED)].value == ["Robotics / Hardware"]
    assert rules[("min_ownership_pct", CriterionOrigin.INFERRED)].value == 5
    assert rules[("lead_preference", CriterionOrigin.INFERRED)].value == LeadPreference.FOLLOW


def test_unknown_criteria_are_listed():
    result = interpret_thesis(THESIS)
    assert "revenue minimum" in result.unknown_criteria
    assert "stage" not in result.unknown_criteria
    assert interpret_thesis("").unknown_criteria


def test_inferred_exclusion_never_becomes_hard_filter():
    profile = InvestorProfile(criteria=InvestmentCriteria(
        excluded_sectors=["Biotech / Therapeutics"], hard_filters=[HardFilterType.EXCLUDED_SECTOR]))
    profile.apply_thesis(interpret_thesis(THESIS))
    crit = profile.criteria
    assert "Robotics / Hardware" not in crit.excluded_sectors
    assert crit.inferred_exclusions["excluded_sectors"] == ["Robotics / Hardware"]
    enabled, _ = crit.effective_hard_filters()
    assert HardFilterType.EXCLUDED_SECTOR in enabled  # explicit list still hard


def test_apply_thesis_keeps_origins_and_does_not_overwrite_explicit_values():
    profile = InvestorProfile(criteria=InvestmentCriteria(min_check=100_000))
    profile.apply_thesis(interpret_thesis(THESIS + " We prefer Europe."))
    crit = profile.criteria
    assert crit.min_check == 100_000  # user entry wins
    assert crit.origin("preferred_stages") == CriterionOrigin.EXPLICIT
    assert crit.origin("min_ownership_pct") == CriterionOrigin.INFERRED
    assert crit.origin("time_horizon_years") == CriterionOrigin.UNKNOWN
    assert "B2B Software" in crit.key_terms


def test_soft_language_only_yields_inferred():
    result = interpret_thesis("We typically prefer fintech in Europe, ideally at seed.")
    assert result.rules and all(r.origin == CriterionOrigin.INFERRED for r in result.rules)
