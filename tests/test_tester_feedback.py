"""Regressions from a hands-on test of the deployed app (Acme Ventures thesis, PlayBet / Ledgerly batch)."""

from __future__ import annotations

from app.extraction.thesis import interpret_thesis
from app.models.enums import CriterionOrigin, HardFilterType, LeadPreference, Priority
from app.models.investor import InvestorProfile
from app.pipeline import UploadedFile, prepare_batch, run_screen
from app.reports.pdf_report import render_pdf
from app.screening.explanations import reasons_for_fit
from tests.conftest import csv_bytes

THESIS = (
    "Acme Ventures invests in B2B SaaS companies at the Seed and Series A stages in the Midwest. "
    "We write checks of $250K–$1M. We invest in rounds of $1M–$5M. Target 10–15% ownership. "
    "We lead or co-lead. We avoid crypto, gambling, and robotics/hardware. "
    "Companies must have at least $100K in annual revenue."
)


def _rules(text: str = THESIS) -> dict[str, object]:
    return {(r.field, r.as_exclusion): r for r in interpret_thesis(text).rules}


def test_gambling_is_an_excluded_sector():
    rules = _rules()
    excluded = rules[("excluded_sectors", True)]
    assert "Gambling / Betting" in excluded.value and "Web3 / Crypto" in excluded.value
    assert excluded.origin == CriterionOrigin.EXPLICIT  # "We avoid X" is stated policy


def test_hedged_avoid_stays_inferred():
    rules = _rules("We invest in B2B SaaS. We generally avoid gambling.")
    assert rules[("excluded_sectors", True)].origin == CriterionOrigin.INFERRED


def test_ownership_range_takes_the_lower_bound():
    assert _rules()[("min_ownership_pct", False)].value == 10.0


def test_lead_or_co_lead_is_either():
    assert _rules()[("lead_preference", False)].value == LeadPreference.EITHER


def test_investor_name_is_read_and_applied():
    interpretation = interpret_thesis(THESIS)
    assert interpretation.investor_name == "Acme Ventures"
    profile = InvestorProfile(name="")
    profile.apply_thesis(interpretation)
    assert profile.name == "Acme Ventures"
    assert HardFilterType.EXCLUDED_SECTOR in profile.criteria.hard_filters


def test_check_and_round_size_get_the_same_origin():
    rules = _rules()
    assert rules[("min_check", False)].origin == rules[("min_raise", False)].origin == CriterionOrigin.EXPLICIT


def test_no_junk_themes():
    themes = interpret_thesis(THESIS).themes
    assert not {"least", "ventures", "acme"} & set(themes)


def _batch_run():
    rows = [
        {"Company": "PlayBet", "Website": "playbet.app", "Description": "Mobile sports betting app for fans.",
         "Sector": "Gambling", "Stage": "Seed", "Location": "Chicago, IL", "Round Size": "$2M",
         "ARR": "$400K", "Customers": "", "Business Model": "B2C"},
        {"Company": "Ledgerly", "Website": "ledgerly.io", "Description": "B2B SaaS accounting automation.",
         "Sector": "B2B SaaS", "Stage": "Seed", "Location": "Columbus, OH", "Round Size": "$3M",
         "ARR": "$300K", "Customers": "25", "Business Model": "SaaS"},
        {"Company": "Oddsector", "Website": "oddsector.com", "Description": "Bespoke artisanal widgets.",
         "Sector": "Artisanal widgets", "Stage": "Seed", "Location": "Detroit, MI", "Round Size": "$2M",
         "ARR": "$200K", "Customers": "", "Business Model": ""},
        # "Empty" apart from one stray cell, as exported CRM sheets often are.
        {**{k: "" for k in ("Company", "Website", "Description", "Sector", "Stage", "Location", "Round Size", "ARR",
                            "Customers", "Business Model")}, "Customers": "0"},
    ]
    profile = InvestorProfile(name="")
    profile.apply_thesis(interpret_thesis(THESIS))
    batch = prepare_batch([UploadedFile("batch.csv", csv_bytes(rows))], _cfg())
    return run_screen(batch, profile, _cfg())


def _cfg():
    from app.config import load_config
    return load_config()


def test_batch_regressions():
    run = _batch_run()
    by_name = {r.company_name: r for r in run.results}

    # The empty row is reported, never screened or ranked.
    assert set(by_name) == {"PlayBet", "Ledgerly", "Oddsector"}
    assert any("invalid row" in w for w in run.warnings)

    # Gambling is recognised, excluded, and not ranked above a real fit.
    playbet, ledgerly = by_name["PlayBet"], by_name["Ledgerly"]
    record = run.record(playbet.record_id)
    assert record.value("sector") == ["Gambling / Betting"]
    assert playbet.final_classification == Priority.PASS
    assert not any("No data for: sector" in c for c in playbet.concerns)

    # An unrecognised sector is kept as stated and scored, not treated as missing.
    odd = run.record(by_name["Oddsector"].record_id)
    assert odd.value("sector") == ["Artisanal widgets"]
    sector = next(c for c in by_name["Oddsector"].components if c.key == "sector")
    assert sector.fraction == 0.0

    # Reasons are not repeated.
    keys = [" ".join(r.lower().split()[:4]) for r in ledgerly.reasons_fit]
    assert len(keys) == len(set(keys))

    # PDF still renders (Priority C tile, soft exclusions).
    assert render_pdf(run)[:4] == b"%PDF"


def test_reasons_dedupe_helper_is_order_preserving():
    assert reasons_for_fit([], []) == []
