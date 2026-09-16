"""Spec §28 acceptance test: a Pipedrive export with 100+ companies, the specified investor, confirmed
mappings, auditable scores, confidence handling, ranking, and both exports."""

from __future__ import annotations

import io

from openpyxl import load_workbook

from app.models.enums import (
    ComponentStatus,
    ConfidenceLevel,
    FilterStatus,
    HardFilterOutcome,
    HardFilterType,
    Priority,
)
from app.reports.excel_report import render_xlsx
from app.reports.pdf_report import page_count, render_pdf


def test_acceptance_workflow(acceptance_run, acceptance_profile):
    batch, run = acceptance_run
    table = batch.tables[0]

    # 1. Pipedrive export with at least 100 companies
    assert batch.source_systems[table.label] == "Pipedrive"
    assert len(table.rows) >= 100

    # 2. Investor: Seed–Series A, B2B software, US, $250K–$1M checks, $1M–$5M rounds, traction required
    c = acceptance_profile.criteria
    assert c.preferred_stages == ["Seed", "Series A"] and c.preferred_sectors == ["B2B Software"]
    assert c.geographic_focus == ["United States"]
    assert (c.min_check, c.max_check, c.min_raise, c.max_raise) == (250_000, 1_000_000, 1_000_000, 5_000_000)
    assert c.traction_required is True

    # 3-4. Fields mapped, then confirmed by the user
    mapping = {m.source_column: m for m in batch.mappings[table.label]}
    assert mapping["Organization - Name"].target_field == "name"
    assert mapping["Deal - Value"].target_field == "amount_raising"
    assert mapping["Deal - Stage"].target_field == "crm_status"  # pipeline stage, not funding stage
    assert all(m.method == "user" for m in mapping.values() if m.target_field)

    # 5. Every company screened
    assert len(run.results) == len(table.rows)
    assert run.summary.total_companies + run.summary.duplicates_flagged == len(table.rows)

    # 6. Hard exclusions identified with specific reasons
    failed = [r for r in run.results if r.hard_filter_outcome == HardFilterOutcome.FAILED]
    assert failed
    reasons = {f.filter for r in failed for f in r.failed_filters()}
    assert {HardFilterType.SECTOR, HardFilterType.STAGE, HardFilterType.GEOGRAPHY, HardFilterType.RAISE_RANGE,
            HardFilterType.TRACTION} <= reasons

    # 7. Remaining companies get auditable 0–100 scores
    survivors = [r for r in run.results if r.hard_filter_outcome != HardFilterOutcome.FAILED]
    assert survivors
    for r in survivors:
        assert 0 <= r.raw_score <= 100 and 0 <= r.adjusted_score <= 100
        for comp in r.components:
            if comp.status != ComponentStatus.NOT_CONFIGURED:
                assert comp.basis and comp.max_points > 0
        assert r.classification_path

    # 8. Missing information reduces confidence but does not cause rejection
    for record in run.records:
        result = run.result(record.record_id)
        missing_only = [f for f in result.hard_filters if f.is_hard and f.status == FilterStatus.UNKNOWN]
        failed_filters = [f for f in result.failed_filters() if f.is_hard]
        for f in failed_filters:
            assert all(record.confidence(field) in (ConfidenceLevel.VERIFIED, ConfidenceLevel.HIGH_CONFIDENCE)
                       for field in f.fields if record.has(field))
        if missing_only and not failed_filters and result.classification == Priority.PASS:
            assert "low overall fit" in result.classification_path[-1]
    unknown_stage = [r for r in run.results if r.stage == "Unknown" and r.duplicate_of is None]
    assert unknown_stage and any(r.classification != Priority.PASS for r in unknown_stage)

    # 9. Ranked into A/B/C/Hold/Pass
    counts = run.summary.priority_counts
    assert counts[Priority.A.value] > 0 and counts[Priority.PASS.value] > 0
    assert sum(counts.values()) == run.summary.total_companies

    # 10. The reason behind every score is inspectable
    top = next(r for r in run.results if r.rank == 1)
    assert top.reasons_fit and top.next_actions
    assert all(comp.rules or comp.status in (ComponentStatus.NOT_CONFIGURED, ComponentStatus.MISSING)
               for comp in top.components)

    # 11. Ranked Excel file
    wb = load_workbook(io.BytesIO(render_xlsx(run)))
    ranks = [row[0].value for row in wb["Ranked Screen"].iter_rows(min_row=2)]
    numbered = [x for x in ranks if x is not None]
    assert numbered == sorted(numbered) and numbered[0] == 1

    # 12. One-page PDF
    assert page_count(render_pdf(run)) == 1


def test_formula_error_and_anomalies_are_surfaced(acceptance_run):
    _batch, run = acceptance_run
    codes = {a.code for a in run.batch_anomalies} | {a.code for r in run.records for a in r.anomalies}
    assert {"FORMULA_ERROR", "NEGATIVE_VALUE", "RAISE_EXCEEDS_VALUATION"} <= codes


def test_duplicates_in_export_are_flagged(acceptance_run):
    _batch, run = acceptance_run
    dups = [r for r in run.results if r.duplicate_of]
    assert len(dups) == 6
    assert all(r.rank is None for r in dups)
