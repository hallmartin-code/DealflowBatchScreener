"""One-page "DEALFLOW BATCH SCREEN" PDF.

Structure (section titles, field labels, column widths, character limits, footnotes, footer text
and the reduction ladder) comes from the report template
(``app/reports/templates/dealflow_batch_screen.template.json``); this module fills it with run data.
One page is an invariant: the story is built, measured, and rebuilt with the next ladder rung
(fewer rows, no reason lines, fewer flags, no histogram) until it fits.
"""

from __future__ import annotations

import io
from datetime import datetime
from xml.sax.saxutils import escape

import pymupdf
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.extraction.normalization import format_money, format_money_range
from app.models.enums import ConfidenceLevel, ConflictLabel, FilterStatus, Priority, Severity
from app.models.screening import ScreeningRun
from app.reports import theme as th
from app.reports.charts import fit_histogram_png
from app.reports.template import FieldSpec, ReportTemplate, Rung, Section, load_template
from app.utils.text import truncate

TEMPLATE: ReportTemplate = load_template()
PAGE_W, PAGE_H = letter
_MARGINS = TEMPLATE.page["margins_pt"]
MARGIN_X = _MARGINS["left"]
TOP = _MARGINS["top"]
BOTTOM = _MARGINS["bottom"]
CONTENT_W = TEMPLATE.content_width
COL_GAP = TEMPLATE.page["column_gap_pt"]
LEFT_W = TEMPLATE.page["left_column_pt"]
RIGHT_W = CONTENT_W - LEFT_W - COL_GAP
TITLE = TEMPLATE.document_title
Layout = Rung
LADDER: list[Rung] = TEMPLATE.reduction_ladder


def _sec(section_id: str) -> Section:
    return TEMPLATE.section(section_id)


def _styles() -> dict[str, ParagraphStyle]:
    f = th.font
    return {
        "title": ParagraphStyle("title", fontName=f("OpenSans-Bold"), fontSize=18, leading=21, textColor=th.NAVY),
        "subtitle": ParagraphStyle("subtitle", fontName=f("OpenSans"), fontSize=7.5, leading=10, textColor=th.INK_2),
        "h2": ParagraphStyle("h2", fontName=f("OpenSans-Bold"), fontSize=8.5, leading=11, textColor=th.NAVY,
                             spaceAfter=3),
        "body": ParagraphStyle("body", fontName=f("OpenSans"), fontSize=7.2, leading=9.2, textColor=th.INK),
        "small": ParagraphStyle("small", fontName=f("OpenSans"), fontSize=6.2, leading=7.8, textColor=th.INK_2),
        "cell": ParagraphStyle("cell", fontName=f("OpenSans"), fontSize=7, leading=8.6, textColor=th.INK),
        "cell_b": ParagraphStyle("cell_b", fontName=f("OpenSans-SemiBold"), fontSize=7.2, leading=8.8,
                                 textColor=th.INK),
        "head": ParagraphStyle("head", fontName=f("OpenSans-SemiBold"), fontSize=6.6, leading=8, textColor=th.WHITE),
        "kv_k": ParagraphStyle("kv_k", fontName=f("OpenSans-SemiBold"), fontSize=6.8, leading=8.6,
                               textColor=th.INK_2),
        "tile_v": ParagraphStyle("tile_v", fontName=f("OpenSans-Bold"), fontSize=13, leading=15,
                                 textColor=th.INK, alignment=TA_CENTER),
        "tile_k": ParagraphStyle("tile_k", fontName=f("OpenSans"), fontSize=6, leading=7.5, textColor=th.INK_2,
                                 alignment=TA_CENTER),
        "callout": ParagraphStyle("callout", fontName=f("OpenSans"), fontSize=7.8, leading=10.4, textColor=th.INK),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(text, style)


def _e(text: object) -> str:
    return escape(str(text))


# ------------------------------------------------------------------------------ sections


def _investor_profile(run: ScreeningRun, s: dict) -> list:
    inv = run.investor
    c = inv.criteria
    hard = [h.value for h in c.hard_filters]
    stages = ", ".join(c.preferred_stages) or "Any"
    if len(c.preferred_stages) > 1 and all(x in c.preferred_stages for x in ("Seed", "Series A")):
        stages = f"{c.preferred_stages[0]}–{c.preferred_stages[-1]}"
    traction = "Required" if c.traction_required else ""
    if c.min_revenue:
        traction += f"; ≥ {format_money(c.min_revenue)} revenue"
    section = _sec("investor_profile")
    extra = section.model_extra or {}
    values = {
        "investor_type": inv.investor_type.value,
        "mandate": inv.mandate_summary or inv.thesis_text or "",
        "preferred_sectors": ", ".join(c.preferred_sectors),
        "excluded_sectors": ", ".join([*c.excluded_sectors,
                                       *(f"{x} (soft)" for x in c.inferred_exclusions.get("excluded_sectors", [])
                                         if x not in c.excluded_sectors)]),
        "stages": stages if c.preferred_stages else "",
        "check_range": format_money_range(c.min_check, c.max_check, none_text=""),
        "round_size": format_money_range(c.min_raise, c.max_raise, none_text=""),
        "geography": ", ".join(c.geographic_focus),
        "traction": traction,
        "hard_filters": ", ".join(hard),
    }
    data = []
    for field in section.fields:
        value = values.get(field.key) or field.empty_text or ""
        value = truncate(value, field.max_chars or extra.get("max_value_chars", 220))
        data.append([_p(_e(field.label), s["kv_k"]), _p(_e(value), s["cell"])])
    label_w = extra.get("label_width_pt", 64)
    table = Table(data, colWidths=[label_w, LEFT_W - label_w])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 0.8), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.8),
        ("LINEBELOW", (0, 0), (-1, -2), 0.3, th.RULE),
    ]))
    return [_p(_e(section.title), s["h2"]), table]


_BAR_LABELS: dict[str, str] = (_sec("batch_summary").model_extra or {}).get("priority_bar", {}).get(
    "legend_labels", {})


def _priority_bar(run: ScreeningRun, width: float) -> Drawing:
    counts = [(p, run.summary.count(p)) for p in Priority]
    total = sum(n for _p_, n in counts) or 1
    height = 26
    drawing = Drawing(width, height)
    x = 0.0
    gap = 1.5
    for priority, n in counts:
        if not n:
            continue
        w = max(width * n / total - gap, 1.5)
        drawing.add(Rect(x, 14, w, 9, fillColor=HexColor(th.PRIORITY_HEX[priority]), strokeColor=None, rx=1.5, ry=1.5))
        x += w + gap
    # Legend with counts: identity is never color-alone.
    lx = 0.0
    for priority, n in counts:
        drawing.add(Rect(lx, 3, 6, 6, fillColor=HexColor(th.PRIORITY_HEX[priority]), strokeColor=None, rx=1, ry=1))
        label = f"{_BAR_LABELS.get(priority.value, th.PRIORITY_SHORT[priority])} {n}"
        drawing.add(String(lx + 8, 3.6, label, fontName=th.font("OpenSans"), fontSize=6.3, fillColor=th.INK_2))
        lx += 12 + len(label) * 3.6
    return drawing


def _batch_summary(run: ScreeningRun, s: dict, layout: Layout) -> list:
    sm = run.summary
    section = _sec("batch_summary")
    extra = section.model_extra or {}
    values = {
        "companies_screened": sm.total_companies, "priority_a": sm.count(Priority.A),
        "priority_b": sm.count(Priority.B), "priority_c": sm.count(Priority.C), "hold": sm.count(Priority.HOLD),
        "pass": sm.count(Priority.PASS), "median_fit": None if sm.median_fit is None else f"{sm.median_fit:.0f}",
        "passed_hard_filters": sm.passing_hard_filters, "failed_hard_filters": sm.failing_hard_filters,
        "duplicates_flagged": sm.duplicates_flagged,
        "average_confidence": None if sm.average_confidence is None else f"{sm.average_confidence:.0%}",
    }

    def shown(field: FieldSpec) -> str:
        value = values.get(field.key)
        return str(value) if value is not None else (field.empty_text or "–")

    tiles = [(shown(f), f.label or f.key) for f in section.tiles]
    tile_w = RIGHT_W / len(tiles)
    cells = [[_p(_e(v), s["tile_v"]) for v, _k in tiles], [_p(_e(k), s["tile_k"]) for _v, k in tiles]]
    grid = Table(cells, colWidths=[tile_w] * len(tiles))
    grid.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), th.ZEBRA),
        ("LINEAFTER", (0, 0), (-2, -1), 1.5, th.WHITE),
        ("TOPPADDING", (0, 0), (-1, 0), 3), ("BOTTOMPADDING", (0, 1), (-1, 1), 3),
        ("TOPPADDING", (0, 1), (-1, 1), 0), ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
        ("LEFTPADDING", (0, 0), (-1, -1), 1), ("RIGHTPADDING", (0, 0), (-1, -1), 1),
    ]))
    line = extra.get("detail_line", {})
    detail_fields = [FieldSpec.model_validate(f) for f in line.get("fields", [])]
    detail = line.get("separator", " · ").join(f"{f.label}: {shown(f)}" for f in detail_fields)
    parts: list = [_p(_e(section.title), s["h2"]), grid, Spacer(1, 4), _priority_bar(run, RIGHT_W),
                   _p(_e(detail), s["small"])]
    chart = extra.get("chart") or {}
    if layout.histogram and chart:
        scores = [r.final_score for r in run.results
                  if r.duplicate_of is None and r.components and r.final_hard_filter_outcome.value != "Failed"]
        cp = run.config.get("classification", {})
        png = fit_histogram_png(scores, (cp.get("c_threshold", 45), cp.get("b_threshold", 60),
                                         cp.get("a_threshold", 75)), width_in=RIGHT_W / 72,
                                height_in=chart.get("height_in", 0.95))
        image = Image(io.BytesIO(png), width=RIGHT_W, height=chart.get("height_in", 0.95) * 72)
        parts.extend([Spacer(1, 2), image])
    return parts


def _priority_chip(priority: Priority, overridden: bool, mark: str = "*") -> Drawing:
    drawing = Drawing(62, 9)
    drawing.add(Rect(0, 1, 7, 7, fillColor=HexColor(th.PRIORITY_HEX[priority]), strokeColor=None, rx=1, ry=1))
    label = priority.value.replace("PRIORITY ", "Priority ") if priority not in (Priority.HOLD, Priority.PASS) \
        else priority.value.title()
    drawing.add(String(10, 1.8, label + (mark if overridden else ""), fontName=th.font("OpenSans-SemiBold"),
                       fontSize=6.8, fillColor=th.INK))
    return drawing


def _top_matches(run: ScreeningRun, s: dict, layout: Layout) -> list:
    ranked = [r for r in run.results if r.rank is not None and r.final_classification in (Priority.A, Priority.B,
                                                                                            Priority.C)]
    section = _sec("top_matches")
    company_col, sector_col = section.col("company"), section.col("sector")
    sub_line = company_col.sub_line or {}
    low_mark = section.col("confidence").markers.get("low_evidence", " †")
    override_mark = section.col("priority").markers.get("analyst_override", "*")
    rows = ranked[: min(layout.rows, section.max_rows or layout.rows)]
    data: list[list] = [[_p(_e(h), s["head"]) for h in section.column_labels()]]
    marks = False
    for r in rows:
        name = f"<b>{_e(truncate(r.company_name, company_col.max_chars or 34))}</b>"
        if layout.reason_lines:
            # The template's sub-line limit keeps it to one line in the company column.
            line = truncate(r.ai_headline or (r.reasons_fit[0] if r.reasons_fit else r.primary_action),
                            sub_line.get("max_chars", 46))
            size = sub_line.get("size_pt", 5.8)
            name += f"<br/><font size='{size}' color='#4A5360'>{_e(line)}</font>"
        conf = f"{r.data_confidence.score:.0%} {r.data_confidence.label}"
        if r.low_evidence:
            conf += low_mark
            marks = True
        data.append([
            _p(str(r.rank), s["cell"]), _p(name, s["cell"]), _p(_e(truncate(r.sector, sector_col.max_chars or 30)), s["cell"]),
            _p(_e(r.stage), s["cell"]), _p(_e(r.raise_display), s["cell"]),
            _p(f"<b>{r.final_score:.0f}</b>", s["cell"]), _p(_e(conf), s["cell"]),
            _priority_chip(r.final_classification, r.effective_classification is not None, override_mark),
        ])
    if not rows:
        data.append([_p("", s["cell"]), _p(_e(section.empty_text or ""), s["cell"])] +
                    [_p("", s["cell"])] * (len(section.columns) - 2))
    table = Table(data, colWidths=section.column_widths(), repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), th.NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 1.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, th.RULE),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), th.ZEBRA))
    table.setStyle(TableStyle(style))
    active = {"low_evidence": marks, "override": any(r.effective_classification is not None for r in rows)}
    note = " ".join(n.text for n in section.footnotes if n.always or active.get(n.key))
    suffix = (section.title_suffix or "").format(shown=len(rows), total=len(ranked))
    title = f"{_e(section.title)}  <font size='6.5' color='#4A5360'>{_e(suffix)}</font>"
    return [_p(title, s["h2"]), table, Spacer(1, 1.5), _p(_e(note), s["small"])]


def _screen_out(run: ScreeningRun, s: dict, layout: Layout) -> list:
    section = _sec("screen_out_analysis")
    extra = section.model_extra or {}
    reasons = run.summary.exclusion_reasons[: min(layout.reasons, section.max_items or layout.reasons)]
    parts: list = [_p(_e(section.title), s["h2"])]
    passed = run.summary.count(Priority.PASS)
    if not reasons:
        parts.append(_p(_e(section.empty_text or ""), s["body"]))
        return parts
    label_w, value_w = extra.get("label_width_pt", 128), extra.get("value_width_pt", 44)
    reason_limit = next((f.max_chars for f in section.item_fields if f.key == "reason" and f.max_chars), 34)
    bar_w = LEFT_W - label_w - value_w
    row_h = 12
    drawing = Drawing(LEFT_W, row_h * len(reasons))
    top = row_h * len(reasons)
    peak = max(r.pct for r in reasons) or 1
    for i, reason in enumerate(reasons):
        y = top - (i + 1) * row_h + 3
        drawing.add(String(0, y + 0.6, truncate(reason.reason, reason_limit), fontName=th.font("OpenSans"), fontSize=6.8,
                           fillColor=th.INK))
        width = max(bar_w * reason.pct / peak, 1.5)
        drawing.add(Rect(label_w, y, width, 6.5, fillColor=th.NAVY, strokeColor=None, rx=1.5, ry=1.5))
        drawing.add(String(label_w + width + 3, y + 0.6, f"{reason.pct:.0f}% ({reason.count})",
                           fontName=th.font("OpenSans-SemiBold"), fontSize=6.6, fillColor=th.INK_2))
    parts.append(drawing)
    parts.append(Spacer(1, 2))
    if section.footnote:
        parts.append(_p(_e(section.footnote.format(pass_count=passed)), s["small"]))
    return parts


def diligence_flag_lines(run: ScreeningRun) -> list[str]:
    unique = [r for r in run.results if r.duplicate_of is None]
    records = {r.record_id: r for r in run.records}
    lines: list[tuple[int, str]] = []

    conflicted = []
    for res in unique:
        rec = records.get(res.record_id)
        if rec is None:
            continue
        fields = [n for n, fv in rec.fields.items() if fv.confidence == ConfidenceLevel.CONFLICTING]
        if fields:
            conflicted.append((res, rec, fields))
    if conflicted:
        res, rec, fields = sorted(conflicted, key=lambda x: (x[0].final_classification.order, x[0].rank or 999))[0]
        note = rec.fields[fields[0]].note or ""
        example = truncate(note.replace("Sources disagree — ", ""), 70)
        lines.append((0, f"<b>{len(conflicted)} conflicting-data record(s)</b> — e.g. {_e(res.company_name)}: "
                         f"{_e(fields[0].replace('_', ' '))} ({_e(example)})"))
    top_needs = [r for r in unique if r.final_classification in (Priority.A, Priority.B)
                 and {"Confirm revenue", "Confirm round size"} & set(r.next_actions)]
    if top_needs:
        names = ", ".join(r.company_name for r in top_needs[:3])
        lines.append((1, f"<b>{len(top_needs)} Priority A/B</b> need revenue or round-size confirmation "
                         f"({_e(truncate(names, 60))})"))
    port = [(r, c) for r in unique for c in r.portfolio_conflicts if c.label != ConflictLabel.NONE]
    if port:
        r, c = port[0]
        lines.append((0, f"<b>{len({x[0].record_id for x in port})} portfolio conflict/review</b> — "
                         f"{_e(r.company_name)} vs {_e(c.portfolio_company)} ({_e(c.relation)})"))
    review = [r for r in unique if any(f.is_hard and f.status == FilterStatus.REVIEW for f in r.hard_filters)
              and r.final_classification != Priority.PASS]
    if review:
        kinds: dict[str, int] = {}
        for r in review:
            for f in r.hard_filters:
                if f.is_hard and f.status == FilterStatus.REVIEW:
                    kinds[f.filter.value] = kinds.get(f.filter.value, 0) + 1
        top = ", ".join(f"{k.lower()} ({v})" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:2])
        lines.append((1, f"<b>{len(review)} probable mandate breaches</b> on unconfirmed data — {_e(top)}"))
    dups = [r for r in run.results if r.duplicate_of]
    if dups:
        lines.append((2, f"<b>{len(dups)} probable duplicate record(s)</b> flagged, not counted separately"))
    hold = [r for r in unique if r.final_classification == Priority.HOLD]
    if hold:
        lines.append((2, f"<b>{len(hold)} on Hold</b> for missing core data (sector, stage or round size)"))
    anomalies = [a for rec in run.records for a in rec.anomalies
                 if a.severity in (Severity.WARNING, Severity.ERROR) and not a.code.startswith("CONFLICTING")]
    record_codes = {a.code for a in anomalies}
    anomalies += [a for a in run.batch_anomalies
                  if a.severity in (Severity.WARNING, Severity.ERROR) and a.code not in record_codes]
    if anomalies:
        codes: dict[str, int] = {}
        for a in anomalies:
            codes[a.code] = codes.get(a.code, 0) + 1
        top = ", ".join(f"{k.replace('_', ' ').lower()} ({v})" for k, v in sorted(codes.items(), key=lambda kv: -kv[1])[:3])
        lines.append((2, f"<b>{len(anomalies)} data-quality anomalies</b> — {_e(top)}"))
    low = [r for r in unique if r.low_evidence and r.final_classification in (Priority.A, Priority.B, Priority.C)]
    if low:
        lines.append((3, f"<b>{len(low)} ranked compan{'y' if len(low) == 1 else 'ies'}</b> with low data "
                         "confidence (&lt; 60%)"))
    if not lines:
        lines.append((9, _e(_sec("diligence_flags").empty_text or "")))
    return [text for _prio, text in sorted(lines, key=lambda x: x[0])]


def _diligence(run: ScreeningRun, s: dict, layout: Layout) -> list:
    section = _sec("diligence_flags")
    items = diligence_flag_lines(run)[: min(layout.flags, section.max_items or layout.flags)]
    parts: list = [_p(_e(section.title), s["h2"])]
    for item in items:
        parts.append(_p(f"• {item}", s["body"]))
    return parts


def _two_column(left: list, right: list) -> Table:
    table = Table([[left, "", right]], colWidths=[LEFT_W, COL_GAP, RIGHT_W])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return table


def _next_action(run: ScreeningRun, s: dict) -> Table:
    text = f"<b>{_e(_sec('recommended_next_action').title)}</b><br/>{_e(run.summary.final_recommended_action)}"
    table = Table([[_p(text, s["callout"])]], colWidths=[CONTENT_W])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), th.CALLOUT),
        ("LINEBEFORE", (0, 0), (0, -1), 2.5, th.NAVY),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _story(run: ScreeningRun, layout: Layout) -> list:
    s = _styles()
    m = run.manifest
    sources = ", ".join(f["name"] for f in m.input_files[:3])
    if len(m.input_files) > 3:
        sources += f" +{len(m.input_files) - 3} more"
    subtitle = (f"{_e(run.investor.name)} · screened {m.created_at:%B %d, %Y} · {run.summary.total_companies} companies "
                f"from {_e(sources or 'uploaded files')} · run {m.run_id}")
    if m.llm_used:
        subtitle += f" · analysis assisted by {_e(m.llm_model or 'Claude')}"
    return [
        _p(_e(TEMPLATE.title), s["title"]),
        _p(subtitle, s["subtitle"]),
        Spacer(1, 7),
        _two_column(_investor_profile(run, s), _batch_summary(run, s, layout)),
        Spacer(1, 8),
        *_top_matches(run, s, layout),
        Spacer(1, 8),
        _two_column(_screen_out(run, s, layout), _diligence(run, s, layout)),
        Spacer(1, 8),
        _next_action(run, s),
    ]


def _footer(compiled: datetime | str, page_label: str | None = None):
    def draw(canvas, doc) -> None:
        canvas.saveState()
        regular = th.font("OpenSans")
        canvas.setFont(th.font("OpenSans-Italic"), 7)
        canvas.setFillColor(th.INK_2)
        canvas.drawCentredString(PAGE_W / 2, 38, TEMPLATE.footer["confidentiality"]["text"])
        canvas.setStrokeColor(th.RULE)
        canvas.setLineWidth(0.4)
        canvas.line(MARGIN_X, 32, PAGE_W - MARGIN_X, 32)
        # TEN Capital footer: [Title]   [PAGE#]   Compiled on [DATE] by TEN Capital Network   [Logo]
        ten = TEMPLATE.footer["ten_capital"]
        size = ten["size_pt"]
        parts = [ten["document_title"], page_label or f"{doc.page}",
                 f"Compiled on {compiled if isinstance(compiled, str) else compiled.strftime(ten['date_format'])} "
                 f"by {ten['compiled_by']}"]
        gaps = 22
        logo = th.logo_path()
        logo_w, logo_h = (ten["logo"]["width_pt"], ten["logo"]["height_pt"]) if logo else (0, 0)
        widths = [canvas.stringWidth(p, regular, size) for p in parts]
        total = sum(widths) + gaps * len(parts) + logo_w - (0 if logo else gaps)
        x = (PAGE_W - total) / 2
        canvas.setFont(regular, size)
        canvas.setFillColor(th.INK)
        y = 16
        for part, width in zip(parts, widths, strict=True):
            canvas.drawString(x, y, part)
            x += width + gaps
        if logo:
            canvas.drawImage(ImageReader(str(logo)), x, y - 6, width=logo_w, height=logo_h, mask="auto")
        canvas.restoreState()
    return draw


def _build(run: ScreeningRun, layout: Layout) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=MARGIN_X, rightMargin=MARGIN_X, topMargin=TOP,
                            bottomMargin=BOTTOM, title=TITLE, author=TEMPLATE.footer["ten_capital"]["compiled_by"],
                            subject=f"Batch screen for {run.investor.name}", creator="Dealflow Batch Screener")
    footer = _footer(run.manifest.created_at)
    doc.build(_story(run, layout), onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def page_count(pdf: bytes) -> int:
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return document.page_count


def render_pdf(run: ScreeningRun) -> bytes:
    """Render the one-page report, stepping down the layout ladder until it fits."""
    th.register_fonts()
    pdf = b""
    for layout in LADDER:
        pdf = _build(run, layout)
        if page_count(pdf) == 1:
            return pdf
    raise RuntimeError("The batch screen could not be fitted on one page.")

