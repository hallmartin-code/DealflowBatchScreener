"""The report structure template drives the PDF and holds no company data."""

from __future__ import annotations

import json
import re

import pymupdf
import pytest
from pydantic import ValidationError

from app.reports.pdf_report import render_pdf
from app.reports.template import DEFAULT_TEMPLATE, REQUIRED_SECTIONS, ReportTemplate, load_template, render_markdown
from app.reports.template_preview import render_blank_template
from tests.conftest import ROOT, SAMPLES

SAMPLE_NAMES = ["LedgerLoop", "Shipwise", "ClinicFlow", "VendorShield", "Stackwise", "Tidewater", "GlowBox",
                "PayablesPro", "Synthetic Seed Fund", "pipedrive_export", "decks.zip"]


def _text(pdf: bytes) -> str:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        assert doc.page_count == 1
        return doc[0].get_text()


def test_template_is_valid_and_complete():
    template = load_template()
    assert [s.id for s in template.sections] == list(REQUIRED_SECTIONS)
    table = template.section("top_matches")
    assert table.column_labels() == ["Rank", "Company", "Sector", "Stage", "Raise", "Fit", "Confidence", "Priority"]
    assert sum(table.column_widths()) == pytest.approx(template.content_width)
    assert template.footer["ten_capital"]["size_pt"] == 7


def test_template_contains_no_company_data():
    raw = DEFAULT_TEMPLATE.read_text(encoding="utf-8")
    for name in SAMPLE_NAMES:
        assert name not in raw
    assert not re.search(r"\$\d", raw)  # no concrete dollar figures


def test_invalid_templates_are_rejected():
    data = json.loads(DEFAULT_TEMPLATE.read_text(encoding="utf-8"))
    data["sections"] = [s for s in data["sections"] if s["id"] != "diligence_flags"]
    with pytest.raises(ValidationError, match="missing sections"):
        ReportTemplate.model_validate(data)
    data = json.loads(DEFAULT_TEMPLATE.read_text(encoding="utf-8"))
    next(s for s in data["sections"] if s["id"] == "top_matches")["columns"][0]["width_pt"] = 90
    with pytest.raises(ValidationError, match="column widths"):
        ReportTemplate.model_validate(data)


def test_generated_report_follows_the_template(sample_run):
    template = load_template()
    text = _text(render_pdf(sample_run))
    assert template.title in text
    for section in template.sections:
        assert section.title in text, section.title
    for label in template.section("top_matches").column_labels():
        assert label in text
    for field in template.section("investor_profile").fields:
        assert field.label in text
    for tile in template.section("batch_summary").tiles:
        assert tile.label.split()[0] in text
    assert template.footer["confidentiality"]["text"] in text


def test_blank_template_pdf_is_one_page_with_placeholders_only():
    template = load_template()
    text = _text(render_blank_template())
    for section in template.sections:
        assert section.title in text
    assert "[Company name]" in text and "[PAGE#]" in text and "[DATE]" in text
    for name in SAMPLE_NAMES:
        assert name not in text
    assert not re.search(r"\$\d", text)


def test_markdown_spec_is_in_sync_with_the_template():
    generated = render_markdown()
    committed = (ROOT / "docs" / "report_structure_template.md").read_text(encoding="utf-8")
    assert generated == committed, "Run `python -m app.cli template` to regenerate docs/"
    for section in load_template().sections:
        assert f". {section.title}" in generated
    for name in SAMPLE_NAMES:
        assert name not in generated
    assert (SAMPLES / "investor_acceptance.json").is_file()  # samples stay separate from the template
