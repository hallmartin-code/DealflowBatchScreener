"""PDF, XLSX, CSV and JSON exports."""

from __future__ import annotations

import io
import json

import pandas as pd
import pymupdf
import pytest
from openpyxl import load_workbook

from app.pipeline import load_profile
from app.reports.excel_report import RANKED_COLUMNS, render_csv, render_xlsx
from app.reports.json_report import render_json
from app.reports.pdf_report import page_count, render_pdf
from tests.conftest import SAMPLES, csv_bytes, screen_bytes, synthetic_rows


def _text(pdf: bytes) -> str:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc[0].get_text()


def test_pdf_is_one_page_with_required_sections(sample_run):
    pdf = render_pdf(sample_run)
    assert page_count(pdf) == 1
    text = _text(pdf)
    for heading in ("DEALFLOW BATCH SCREEN", "INVESTOR PROFILE", "BATCH SUMMARY", "TOP MATCHES",
                    "SCREEN-OUT ANALYSIS", "DILIGENCE FLAGS", "RECOMMENDED NEXT ACTION",
                    "Confidential – for recipients only.", "Compiled on", "TEN Capital Network"):
        assert heading in text, heading
    assert "VendorShield" in text


def test_pdf_footer_follows_ten_capital_standard(sample_run):
    with pymupdf.open(stream=render_pdf(sample_run), filetype="pdf") as doc:
        page = doc[0]
        assert page.get_images(), "TEN Capital logo missing"
        spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])
                 for s in line["spans"] if "Compiled on" in s["text"]]
        assert spans and abs(spans[0]["size"] - 7) < 0.1 and "OpenSans" in spans[0]["font"]


@pytest.mark.parametrize("count", [10, 1000])
def test_pdf_stays_one_page_for_small_and_large_batches(cfg, count):
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    rows = synthetic_rows(count)
    for row in rows[:5]:
        row["Company"] = "An Extremely Long Company Name That Keeps Going Well Past Any Reasonable Width Ltd"
    _batch, run = screen_bytes(cfg, profile, [("big.csv", csv_bytes(rows))])
    assert page_count(render_pdf(run)) == 1


def test_pdf_with_no_matches(cfg):
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    profile.criteria.preferred_stages = ["Growth"]
    _batch, run = screen_bytes(cfg, profile, [("s.csv", (SAMPLES / "synthetic_companies.csv").read_bytes())])
    pdf = render_pdf(run)
    assert page_count(pdf) == 1


def test_xlsx_has_ranked_columns_and_audit_sheets(sample_run):
    wb = load_workbook(io.BytesIO(render_xlsx(sample_run)))
    assert {"Ranked Screen", "Score Detail", "Hard Filters", "Data Confidence", "Anomalies", "Batch Summary",
            "Column Mapping", "Overrides", "Methodology", "Original Import"} <= set(wb.sheetnames)
    header = [c.value for c in wb["Ranked Screen"][1]]
    assert header == RANKED_COLUMNS
    for required in ("Rank", "Company", "Fit Score", "Confidence Score", "Adjusted Score", "Priority", "Sector",
                     "Stage", "Raise", "Revenue", "Geography", "Thesis Fit", "Stage Fit", "Check Fit",
                     "Traction Fit", "Hard Filter Result", "Pass / Hold Reason", "Key Strengths", "Key Concerns",
                     "Missing Data", "Recommended Action"):
        assert required in header
    assert wb["Ranked Screen"].max_row == len(sample_run.results) + 1


def test_csv_matches_results_and_blocks_formula_injection(cfg):
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    rows = synthetic_rows(3)
    rows[0]["Company"] = "=HYPERLINK(\"http://evil\")"
    _batch, run = screen_bytes(cfg, profile, [("inj.csv", csv_bytes(rows))])
    frame = pd.read_csv(io.BytesIO(render_csv(run)), encoding="utf-8-sig")
    assert len(frame) == 3
    assert frame["Company"].str.startswith("'=").any()
    wb = load_workbook(io.BytesIO(render_xlsx(run)))
    values = [c.value for c in wb["Ranked Screen"]["C"]]
    assert all(not (isinstance(v, str) and v.startswith("=")) for v in values)


def test_json_is_complete_and_auditable(sample_run, cfg):
    payload = json.loads(render_json(sample_run, cfg))
    assert payload["run"]["manifest"]["config_fingerprint"] == cfg.fingerprint()
    assert payload["run"]["manifest"]["input_files"][0]["sha256"]
    audits = payload["audits"]
    assert len(audits) == len(sample_run.results)
    audit = next(a for a in audits if a["company_name"] == "Stackwise")
    for key in ("source_files", "raw_import", "extracted", "normalized", "screening_rules", "hard_filters",
                "score_components", "confidence", "classification", "classification_path", "overrides",
                "adjustment_formula"):
        assert key in audit
    assert audit["raw_import"]["ARR"] == "$1.8M"
    assert audit["normalized"]["arr"]["confidence"] == "CONFLICTING"
    # confidential deck text is never exported in full
    assert "Revenue operations on autopilot" not in json.dumps(payload)
