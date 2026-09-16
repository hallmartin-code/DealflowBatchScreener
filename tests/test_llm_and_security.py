"""Optional LLM layer (no network: a fake client) and confidentiality controls."""

from __future__ import annotations

import logging

import pytest

from app.config import Settings
from app.errors import LLMUnavailableError
from app.ingestion.documents import DeckDocument, DeckPage
from app.models.enums import CriterionOrigin, SourceType
from app.services import llm
from app.utils.logging import ConfidentialFilter
from app.utils.text import safe_spreadsheet_value, sanitize_filename


class FakeClient:
    model = "fake-model"

    def __init__(self, payload):
        self.payload = payload

    def structured(self, system, user, schema, *, effort="medium"):
        assert schema["type"] == "object"
        return self.payload


DECK = DeckDocument(filename="acme.pdf", sha256="abc", source_format="pdf", pages=[
    DeckPage(1, "Acme", "Acme automates invoices for hospitals"),
    DeckPage(2, "Traction", "We reached $1.2M ARR with 40 paying customers"),
])


def test_llm_disabled_by_default():
    with pytest.raises(LLMUnavailableError):
        llm.ClaudeClient(Settings(llm_enabled=False))


def test_grounded_facts_are_kept_and_ungrounded_dropped():
    client = FakeClient({"facts": [
        {"field": "arr", "value": "$1.2M", "slide": 2, "quote": "We reached $1.2M ARR"},
        {"field": "arr", "value": "$5M", "slide": 2, "quote": "We reached $1.2M ARR"},  # value not in quote
        {"field": "customers", "value": "40", "slide": 2, "quote": "made up quote not on slide"},
        {"field": "revenue", "value": "$2M", "slide": 9, "quote": "$2M revenue"},  # slide does not exist
        {"field": "sector", "value": "Digital Health", "slide": 1, "quote": "Acme automates invoices for hospitals"},
    ]})
    out = llm.extract_deck_fields(DECK, client, {"USD": 1.0})
    assert [o.normalized for o in out["arr"]] == [1_200_000]
    assert "customers" not in out and "revenue" not in out
    assert out["arr"][0].source.source_type == SourceType.LLM_DECK
    assert out["arr"][0].source.locator == "slide 2"
    assert out["sector"][0].strength.value == "INFERRED"


def test_llm_thesis_rules_are_validated_and_origins_kept():
    text = "We only invest in fintech at seed. We tend to avoid crypto."
    client = FakeClient({"rules": [
        {"field": "preferred_sectors", "value": ["Fintech", "Made Up Sector"], "origin": "EXPLICIT",
         "evidence": "We only invest in fintech at seed."},
        {"field": "excluded_sectors", "value": ["Web3 / Crypto"], "origin": "INFERRED",
         "evidence": "We tend to avoid crypto."},
        {"field": "min_check", "value": "lots", "origin": "EXPLICIT", "evidence": "We only invest in fintech"},
        {"field": "preferred_stages", "value": ["Seed"], "origin": "EXPLICIT", "evidence": "an invented sentence"},
        {"field": "hard_filters", "value": ["x"], "origin": "EXPLICIT", "evidence": "We only invest in fintech"},
    ], "themes": ["fintech"], "unknown_criteria": ["geography"]})
    result = llm.interpret_thesis_llm(text, client)
    fields = {(r.field, r.origin) for r in result.rules}
    assert fields == {("preferred_sectors", CriterionOrigin.EXPLICIT), ("excluded_sectors", CriterionOrigin.INFERRED)}
    assert next(r for r in result.rules if r.field == "preferred_sectors").value == ["Fintech"]
    assert result.warnings and result.method == "llm"


def test_confidential_log_records_are_dropped():
    filt = ConfidentialFilter(allow_text=False)
    record = logging.LogRecord("app", logging.INFO, "x", 1, "deck text %s", ("secret",), None)
    record.confidential = True
    assert filt.filter(record) is False
    long = logging.LogRecord("app", logging.INFO, "x", 1, "%s", ("y" * 500,), None)
    assert filt.filter(long) and len(long.args[0]) < 200
    assert ConfidentialFilter(allow_text=True).filter(record)


def test_filename_sanitizing_and_formula_neutralizing():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("my deck (final).pdf") == "my_deck_final_.pdf"
    assert safe_spreadsheet_value("=cmd()") == "'=cmd()"
    assert safe_spreadsheet_value("-12.5") == "-12.5"
    assert safe_spreadsheet_value("Acme") == "Acme"


def test_no_api_key_in_source():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "app"
    for path in root.rglob("*.py"):
        assert "sk-ant-" not in path.read_text(encoding="utf-8"), path
