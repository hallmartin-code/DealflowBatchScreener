"""Ranked XLSX workbook and CSV export of the structured analysis.

Text cells are neutralized against spreadsheet formula injection.
"""

from __future__ import annotations

import io

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.extraction.normalization import format_money
from app.extraction.quality import FIELD_LABELS
from app.models.enums import FilterStatus, Priority
from app.models.screening import ScreeningResult, ScreeningRun
from app.reports.theme import PRIORITY_HEX
from app.utils.text import safe_spreadsheet_value

RANKED_COLUMNS = [
    "Rank", "Record ID", "Company", "Fit Score", "Confidence Score", "Adjusted Score", "Priority",
    "System Priority", "Sector", "Stage", "Raise", "Revenue", "Geography", "Thesis Fit", "Stage Fit",
    "Check Fit", "Traction Fit", "Sector Fit", "Geography Fit", "Business Model Fit", "Market Fit",
    "Strategic Fit", "Hard Filter Result", "Pass / Hold Reason", "Key Strengths", "Key Concerns", "Missing Data",
    "Diligence Flags", "Recommended Action", "All Actions", "Low Evidence", "Duplicate Of", "Portfolio Conflict",
    "Founder Meeting", "Analyst Notes", "Description", "AI Summary", "AI Concern", "Source Files",
]


def _component(result: ScreeningResult, key: str) -> str:
    comp = result.component(key)
    return comp.display if comp else ""


def _reason(result: ScreeningResult) -> str:
    final = result.final_classification
    if final == Priority.PASS:
        failed = [f.reason for f in result.hard_filters if f.is_hard and f.status == FilterStatus.FAIL]
        if failed:
            return "; ".join(failed)
        if result.effective_classification == Priority.PASS:
            return "Analyst marked as pass"
        return result.classification_path[-1] if result.classification_path else "Low overall fit"
    if final == Priority.HOLD:
        return next((p for p in result.classification_path if "HOLD" in p), "Insufficient information")
    return ""


def ranked_frame(run: ScreeningRun) -> pd.DataFrame:
    records = {r.record_id: r for r in run.records}
    rows = []
    for r in run.results:
        rec = records.get(r.record_id)
        conflicts = "; ".join(f"{c.label.value}: {c.portfolio_company} ({c.relation})" for c in r.portfolio_conflicts)
        rows.append({
            "Rank": r.rank,
            "Record ID": r.record_id,
            "Company": r.company_name,
            "Fit Score": r.raw_score,
            "Confidence Score": round(r.data_confidence.score * 100, 1),
            "Adjusted Score": r.final_score,
            "Priority": r.final_classification.value,
            "System Priority": r.classification.value,
            "Sector": r.sector,
            "Stage": r.stage,
            "Raise": r.raise_amount,
            "Revenue": r.revenue_amount,
            "Geography": r.geography,
            "Thesis Fit": _component(r, "thesis"),
            "Stage Fit": _component(r, "stage"),
            "Check Fit": _component(r, "check_round"),
            "Traction Fit": _component(r, "traction"),
            "Sector Fit": _component(r, "sector"),
            "Geography Fit": _component(r, "geography"),
            "Business Model Fit": _component(r, "business_model"),
            "Market Fit": _component(r, "market"),
            "Strategic Fit": _component(r, "strategic"),
            "Hard Filter Result": r.final_hard_filter_outcome.value,
            "Pass / Hold Reason": _reason(r),
            "Key Strengths": " | ".join(r.reasons_fit),
            "Key Concerns": " | ".join(r.concerns),
            "Missing Data": ", ".join(r.missing_info),
            "Diligence Flags": " | ".join(r.diligence_flags),
            "Recommended Action": r.primary_action,
            "All Actions": ", ".join(r.next_actions),
            "Low Evidence": "Yes" if r.low_evidence else "",
            "Duplicate Of": r.duplicate_of or "",
            "Portfolio Conflict": conflicts,
            "Founder Meeting": "Yes" if r.founder_meeting else "",
            "Analyst Notes": " | ".join(r.analyst_notes),
            "Description": r.description,
            "AI Summary": r.ai_summary or "",
            "AI Concern": r.ai_concern or "",
            "Source Files": ", ".join(rec.source_files) if rec else "",
        })
    frame = pd.DataFrame(rows, columns=RANKED_COLUMNS)
    return frame


def component_frame(run: ScreeningRun) -> pd.DataFrame:
    rows = []
    for r in run.results:
        for c in r.components:
            rows.append({"Record ID": r.record_id, "Company": r.company_name, "Component": c.label,
                         "Status": c.status.value, "Points": c.points, "Max Points": c.max_points,
                         "Nominal Weight": c.nominal_max, "Fraction": c.fraction, "Basis": c.basis,
                         "Rules": " | ".join(c.rules), "Sources": " | ".join(c.sources),
                         "Missing": ", ".join(c.missing), "Component Confidence": c.confidence,
                         "Confidence Note": c.confidence_note})
    return pd.DataFrame(rows)


def filter_frame(run: ScreeningRun) -> pd.DataFrame:
    rows = []
    for r in run.results:
        for f in r.hard_filters:
            rows.append({"Record ID": r.record_id, "Company": r.company_name, "Filter": f.filter.value,
                         "Enforced as Hard": "Yes" if f.is_hard else "No (scoring only)", "Status": f.status.value,
                         "Reason": f.reason, "Evidence": " | ".join(f.evidence)})
    return pd.DataFrame(rows)


def field_frame(run: ScreeningRun) -> pd.DataFrame:
    rows = []
    for rec in run.records:
        for name, fv in rec.fields.items():
            normalized = fv.normalized
            if isinstance(normalized, float) and fv.unit == "USD":
                normalized_text = f"{normalized:,.0f} USD ({format_money(normalized)})"
            elif isinstance(normalized, dict):
                normalized_text = ", ".join(f"{k}={v}" for k, v in normalized.items() if v)
            elif isinstance(normalized, list):
                normalized_text = ", ".join(map(str, normalized))
            else:
                normalized_text = "" if normalized is None else str(normalized)
            rows.append({"Record ID": rec.record_id, "Company": rec.name,
                         "Field": FIELD_LABELS.get(name, name.replace("_", " ")), "Original Value": fv.original,
                         "Normalized Value": normalized_text, "Unit": fv.unit, "Confidence": fv.confidence.value,
                         "Sources": fv.source_summary(), "Note": fv.note})
    return pd.DataFrame(rows)


def anomaly_frame(run: ScreeningRun) -> pd.DataFrame:
    rows = [{"Record ID": "(batch)", "Company": "", "Code": a.code, "Severity": a.severity.value,
             "Field": a.field, "Message": a.message} for a in run.batch_anomalies]
    for rec in run.records:
        rows.extend({"Record ID": rec.record_id, "Company": rec.name, "Code": a.code, "Severity": a.severity.value,
                     "Field": a.field, "Message": a.message} for a in rec.anomalies)
    return pd.DataFrame(rows, columns=["Record ID", "Company", "Code", "Severity", "Field", "Message"])


def summary_frame(run: ScreeningRun) -> pd.DataFrame:
    s = run.summary
    rows: list[tuple[str, object]] = [
        ("Investor", run.investor.name), ("Run ID", run.manifest.run_id),
        ("Screened at (UTC)", run.manifest.created_at.strftime("%Y-%m-%d %H:%M")),
        ("Config fingerprint", run.manifest.config_fingerprint),
        ("Criteria fingerprint", run.manifest.criteria_fingerprint),
        ("Records imported", s.total_records), ("Companies (excluding duplicates)", s.total_companies),
        ("Duplicates flagged", s.duplicates_flagged), ("Passing hard filters", s.passing_hard_filters),
        ("Failing hard filters", s.failing_hard_filters), ("Needing diligence on a hard filter", s.needing_diligence),
        ("Insufficient information (Hold)", s.insufficient_information),
    ]
    rows += [(p, n) for p, n in s.priority_counts.items()]
    rows += [("Average fit (adjusted)", s.average_fit), ("Median fit (adjusted)", s.median_fit),
             ("Average fit (raw)", s.average_raw_fit), ("Median fit (raw)", s.median_raw_fit),
             ("Average data confidence", s.average_confidence),
             ("Companies with conflicting data", s.conflicting_data_companies),
             ("Portfolio conflicts / reviews", s.portfolio_conflicts), ("Anomalies", s.anomaly_count),
             ("Recommended next action", s.final_recommended_action),
             ("Model analysis stages", "; ".join(run.manifest.llm_stages) or "not used")]
    rows += [(f"Exclusion: {r.reason}", f"{r.count} ({r.pct:.1f}%)") for r in s.exclusion_reasons]
    for title, dist in (("Stage", s.by_stage), ("Sector", s.by_sector), ("Geography", s.by_geography),
                        ("Raise", s.by_raise)):
        rows += [(f"{title}: {k}", v) for k, v in dist.items()]
    return pd.DataFrame(rows, columns=["Metric", "Value"])


def mapping_frame(run: ScreeningRun) -> pd.DataFrame:
    return pd.DataFrame([m.model_dump() for m in run.manifest.column_mapping],
                        columns=["source_column", "target_field", "method", "score", "sample"])


def overrides_frame(run: ScreeningRun) -> pd.DataFrame:
    return pd.DataFrame([{"Record ID": o.record_id, "Type": o.override_type.value,
                          "Original": str(o.original_value), "New": str(o.new_value), "Reason": o.reason,
                          "User": o.user, "Timestamp (UTC)": o.timestamp.strftime("%Y-%m-%d %H:%M:%S")}
                         for o in run.overrides],
                        columns=["Record ID", "Type", "Original", "New", "Reason", "User", "Timestamp (UTC)"])


def original_frame(run: ScreeningRun) -> pd.DataFrame:
    rows = []
    for rec in run.records:
        if rec.raw:
            rows.append({"Record ID": rec.record_id, "Source": ", ".join(rec.source_files[:1]),
                         "Source Row": rec.source_row, **rec.raw})
    return pd.DataFrame(rows)


def _safe(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    for column in out.columns:
        if pd.api.types.is_object_dtype(out[column]) or pd.api.types.is_string_dtype(out[column]):
            out[column] = out[column].map(safe_spreadsheet_value)
    return out


def _format_sheet(ws, frame: pd.DataFrame, *, wrap: set[str] | None = None) -> None:
    header_fill = PatternFill("solid", fgColor="1F3864")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for index, column in enumerate(frame.columns, start=1):
        sample = frame[column].head(200).tolist()
        width = min(max([len(str(column))] + [len(str(v)) for v in sample if v is not None]) + 2, 60)
        ws.column_dimensions[get_column_letter(index)].width = max(width, 8)
        if wrap and column in wrap:
            for cell in ws[get_column_letter(index)][1:]:
                cell.alignment = Alignment(wrap_text=True, vertical="top")


def render_xlsx(run: ScreeningRun) -> bytes:
    buffer = io.BytesIO()
    ranked = ranked_frame(run)
    sheets = [
        ("Ranked Screen", ranked),
        ("Score Detail", component_frame(run)),
        ("Hard Filters", filter_frame(run)),
        ("Data Confidence", field_frame(run)),
        ("Anomalies", anomaly_frame(run)),
        ("Batch Summary", summary_frame(run)),
        ("Column Mapping", mapping_frame(run)),
        ("Overrides", overrides_frame(run)),
        ("Methodology", pd.DataFrame({"Rule": run.manifest.methodology + run.warnings})),
        ("Original Import", original_frame(run)),
    ]
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets:
            _safe(frame).to_excel(writer, sheet_name=name, index=False)
            ws = writer.sheets[name]
            _format_sheet(ws, frame, wrap={"Key Strengths", "Key Concerns", "Basis", "Reason", "Rules"})
        ws = writer.sheets["Ranked Screen"]
        priority_col = RANKED_COLUMNS.index("Priority") + 1
        for index in (RANKED_COLUMNS.index("Raise") + 1, RANKED_COLUMNS.index("Revenue") + 1):
            for cell in ws[get_column_letter(index)][1:]:
                cell.number_format = '"$"#,##0'
        for row in ws.iter_rows(min_row=2):
            cell = row[priority_col - 1]
            try:
                color = PRIORITY_HEX[Priority(cell.value)].lstrip("#")
            except ValueError:
                continue
            dark = cell.value in {Priority.A.value, Priority.B.value}
            cell.fill = PatternFill("solid", fgColor=color)
            cell.font = Font(bold=True, color="FFFFFF" if dark else "1F2328")
    return buffer.getvalue()


def render_csv(run: ScreeningRun) -> bytes:
    return _safe(ranked_frame(run)).to_csv(index=False).encode("utf-8-sig")
