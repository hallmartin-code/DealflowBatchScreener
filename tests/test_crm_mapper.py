from __future__ import annotations

import pytest

from app.ingestion.crm_mapper import auto_map, detect_source_system, match_header, validate_mapping
from app.ingestion.documents import ImportedTable
from app.models.screening import ColumnMappingEntry


@pytest.mark.parametrize(("header", "field"), [
    ("Company Name", "name"),
    ("Organization - Name", "name"),
    ("Startup name", "name"),
    ("Person - Name", "founders"),
    ("Deal - Stage", "crm_status"),
    ("Deal - Funding Stage", "stage"),
    ("Funding sought", "amount_raising"),
    ("Round Size ($M)", "amount_raising"),
    ("Already committed", "amount_committed"),
    ("Pre-money valuation", "valuation"),
    ("Total Funding Raised", "amount_raised"),
    ("Revenue (last 12 months)", "revenue"),
    ("Annual Recurring Revenue", "arr"),
    ("Number of Customers", "customers"),
    ("Organization - Industry", "sector"),
    ("HQ City", "headquarters"),
    ("Lead Investor", "lead_investor"),
    ("Lead Source", "source"),
    ("Short description", "description"),
    ("Deal - Currency", "currency"),
    ("Evaluation status", "crm_status"),
    ("Amount raisng", "amount_raising"),  # typo -> fuzzy
])
def test_header_matching(header, field):
    assert match_header(header)[0] == field


def test_contact_detail_columns_are_not_mapped():
    assert match_header("Founder LinkedIn")[0] is None
    assert match_header("Phone")[0] is None


def test_ambiguous_deal_value_is_low_confidence():
    field, method, score = match_header("Deal - Value")
    assert field == "amount_raising"
    assert score < 90  # INFERRED until the analyst confirms it


def test_fuzzy_match_is_below_high_confidence():
    _field, method, score = match_header("Amount raisng")
    assert method == "fuzzy" and score < 90


def _table(columns, rows, filename="export.csv"):
    return ImportedTable(filename=filename, sha256="x", sheet=None, columns=columns,
                         rows=[dict(zip(columns, r, strict=True)) for r in rows])


def test_auto_map_keeps_one_column_per_single_field_and_prefers_filled_column():
    table = _table(["Company", "Company Name", "Website", "City", "Country", "Notes", "Comments"],
                   [[None, "Acme", "acme.com", "Austin", "USA", "a", "b"],
                    [None, "Beta", "beta.io", "Boston", "USA", "c", "d"]])
    mapping = {m.source_column: m.target_field for m in auto_map(table)}
    assert list(mapping.values()).count("name") == 1
    assert mapping["Company Name"] == "name"
    assert mapping["City"] == "headquarters" and mapping["Country"] == "headquarters"  # multi-valued
    assert mapping["Notes"] == "notes" and mapping["Comments"] == "notes"


def test_deal_title_is_used_when_no_name_column():
    table = _table(["Deal - Title", "Deal - Value"], [["Acme deal", "1000000"]])
    mapping = {m.source_column: m.target_field for m in auto_map(table)}
    assert mapping["Deal - Title"] == "name"


def test_content_sniffing_finds_website_column():
    table = _table(["Company", "Link"], [["A", "https://a.com"], ["B", "www.b.io"], ["C", "c.ai"]])
    mapping = {m.source_column: m.target_field for m in auto_map(table)}
    assert mapping["Link"] == "website"


def test_source_system_detection():
    assert detect_source_system(_table(["Deal - Title", "Organization - Name"], [["a", "b"]])) == "Pipedrive"
    assert detect_source_system(_table(["Startup name", "Funding sought"], [["a", "b"]])) == "Dealum"
    assert detect_source_system(_table(["Company", "Stage"], [["a", "b"]])) == "Generic CRM"


def test_validate_mapping_reports_problems():
    entries = [ColumnMappingEntry(source_column="A", target_field="stage", method="user"),
               ColumnMappingEntry(source_column="B", target_field="stage", method="user")]
    problems = validate_mapping(entries)
    assert any("Company name" in p for p in problems)
    assert any("only one is allowed" in p for p in problems)
