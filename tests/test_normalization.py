from __future__ import annotations

import pytest

from app.extraction import taxonomy as tx
from app.extraction.normalization import (
    format_money,
    header_unit_multiplier,
    is_pre_revenue,
    parse_count,
    parse_date,
    parse_money,
    parse_money_range,
    parse_months,
    parse_percent,
    raise_bucket,
)

FX = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73}


@pytest.mark.parametrize(("text", "expected"), [
    ("$2.5mm", 2_500_000),
    ("$2.5M", 2_500_000),
    ("USD 750k", 750_000),
    ("2,500,000", 2_500_000),
    ("1.5 million", 1_500_000),
    ("$0", 0),
    ("3M USD", 3_000_000),
    (2500000, 2_500_000),
])
def test_currency_normalization(text, expected):
    assert parse_money(text, fx_to_usd=FX).value == pytest.approx(expected)


def test_foreign_currency_is_converted_and_noted():
    parsed = parse_money("€1.2M", fx_to_usd=FX)
    assert parsed.value == pytest.approx(1_296_000)
    assert "converted EUR" in parsed.notes[0]
    assert parse_money("CA$3M", fx_to_usd=FX).value == pytest.approx(2_190_000)
    assert parse_money("2m", fx_to_usd=FX, default_currency="GBP").value == pytest.approx(2_540_000)


def test_unknown_currency_is_flagged_not_converted():
    parsed = parse_money("5M", fx_to_usd=FX, default_currency="XYZ")
    assert "UNKNOWN_CURRENCY" in parsed.flags


def test_header_unit_multiplier_applies_to_bare_numbers_only():
    assert header_unit_multiplier("Raise ($M)") == 1e6
    assert header_unit_multiplier("Revenue (in thousands)") == 1e3
    assert header_unit_multiplier("ARR USD k") == 1e3
    assert header_unit_multiplier("Revenue") is None
    assert parse_money("2.5", header_multiplier=1e6).value == 2_500_000
    assert parse_money("2,500,000", header_multiplier=1e6).value == 2_500_000  # already a full amount


def test_ambiguous_and_invalid_values_are_flagged_not_guessed():
    assert parse_money("2.5").value is None and "AMBIGUOUS_UNIT" in parse_money("2.5").flags
    assert "INVALID_CURRENCY" in parse_money("lots").flags
    assert "FORMULA_ERROR" in parse_money("#REF!").flags
    assert parse_money("Series 3", strict=True).value is None
    assert parse_money("2026", strict=True).value is None


def test_negative_values_are_flagged():
    parsed = parse_money("($1,200)")
    assert parsed.value == -1200 and "NEGATIVE_VALUE" in parsed.flags
    burn = parse_money("-$50K", allow_negative=True)
    assert burn.value == 50_000 and not burn.flags


def test_ranges():
    low, high = parse_money_range("$1-3M")
    assert (low.value, high.value) == (1e6, 3e6)
    low, high = parse_money_range("500k to 2M")
    assert (low.value, high.value) == (5e5, 2e6)


def test_percent_count_months_dates():
    assert parse_percent("140% YoY").value == 140
    assert parse_percent(0.65).value == pytest.approx(65)
    assert parse_percent("3x").value == 200
    assert parse_count("12 paying customers").value == 12
    assert parse_count("1.2k users").value == 1200
    assert parse_count("yes").exact is False
    assert parse_months("1.5 years").value == 18
    assert parse_date("03/15/2026").value == "2026-03-15"
    assert parse_date("2026-03-15 10:00:00").value == "2026-03-15"
    assert is_pre_revenue("Pre-revenue") and not is_pre_revenue("$1M")


@pytest.mark.parametrize(("text", "stage", "exact"), [
    ("Seed", "Seed", True),
    ("seed+", "Seed", True),
    ("Pre-seed", "Pre-Seed", True),
    ("Series A-1", "Series A", True),
    ("Series A extension", "Series A", True),
    ("Series D", "Growth", True),
    ("Pre-Series A", "Seed", False),
    ("Early revenue", "Seed", False),
    ("SAFE", None, False),
    ("Qualified", None, False),
])
def test_stage_normalization(text, stage, exact):
    assert tx.parse_stage(text) == (stage, exact)


@pytest.mark.parametrize(("text", "label", "region"), [
    ("Austin, TX", "Austin, TX, US", "North America"),
    ("Berlin, DE", "Berlin, Germany", "Europe"),
    ("Toronto", "Toronto, Canada", "North America"),
    ("Boston, MA, USA", "Boston, MA, US", "North America"),
    ("North America", "North America", "North America"),
    ("Tel Aviv, Israel", "Tel Aviv, Israel", "Middle East & Africa"),
])
def test_geography_normalization(text, label, region):
    loc = tx.parse_location(text)
    assert loc.label() == label and loc.region == region


def test_sector_classification_and_preferences():
    assert tx.classify_sectors("B2B SaaS").sectors == ["B2B Software"]
    assert tx.classify_sectors("Medical devices").sectors == ["Medical Devices"]
    assert "Medical Devices" in tx.expand_sector_preferences(["Healthcare"])
    assert tx.expand_sector_preferences(["SaaS"]) == {"B2B Software"}


def test_formatting_and_buckets():
    assert format_money(2_500_000) == "$2.5M"
    assert format_money(750_000) == "$750K"
    assert raise_bucket(3e6) == "$3M–$5M"
    assert raise_bucket(None) == "Unknown"
