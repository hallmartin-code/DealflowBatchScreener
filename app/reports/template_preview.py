"""Blank DEALFLOW BATCH SCREEN template: the report layout filled only with placeholders.

Rendered from the report template with the same geometry, styles and footer as the real PDF,
so it shows exactly which fields a generated report contains. It holds no company data.
"""

from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import letter
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.reports import pdf_report as pr
from app.reports import theme as th
from app.reports.template import ReportTemplate, load_template

PLACEHOLDER_INK = HexColor("#7A828C")


def _e(text: object) -> str:
    return escape(str(text))


def _ph(text: str) -> str:
    return f"<font color='#7A828C'>{_e(text)}</font>"


def _chart_box(width: float, height: float, label: str) -> Drawing:
    drawing = Drawing(width, height)
    drawing.add(Rect(0.5, 0.5, width - 1, height - 1, fillColor=th.ZEBRA, strokeColor=th.RULE,
                     strokeDashArray=[3, 2], strokeWidth=0.6))
    drawing.add(String(width / 2, height / 2 - 3, label, fontName=th.font("OpenSans"), fontSize=6.5,
                       fillColor=PLACEHOLDER_INK, textAnchor="middle"))
    return drawing


def _investor_profile(t: ReportTemplate, s: dict) -> list:
    section = t.section("investor_profile")
    extra = section.model_extra or {}
    data = [[Paragraph(_e(f.label), s["kv_k"]), Paragraph(_ph(f.placeholder), s["cell"])] for f in section.fields]
    label_w = extra.get("label_width_pt", 64)
    table = Table(data, colWidths=[label_w, pr.LEFT_W - label_w])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 0.8), ("BOTTOMPADDING", (0, 0), (-1, -1), 0.8),
        ("LINEBELOW", (0, 0), (-1, -2), 0.3, th.RULE),
    ]))
    return [Paragraph(_e(section.title), s["h2"]), table]


def _priority_legend(t: ReportTemplate, width: float) -> Drawing:
    bar = (t.section("batch_summary").model_extra or {}).get("priority_bar", {})
    drawing = Drawing(width, 26)
    drawing.add(Rect(0, 14, width, 9, fillColor=th.ZEBRA, strokeColor=th.RULE, strokeDashArray=[3, 2],
                     strokeWidth=0.6, rx=1.5, ry=1.5))
    drawing.add(String(width / 2, 16.2, "[Stacked priority bar]", fontName=th.font("OpenSans"), fontSize=6,
                       fillColor=PLACEHOLDER_INK, textAnchor="middle"))
    x = 0.0
    for category in bar.get("categories", []):
        color = t.page["priority_colors"].get(category, "#D5D9DF")
        drawing.add(Rect(x, 3, 6, 6, fillColor=HexColor(color), strokeColor=None, rx=1, ry=1))
        label = f"{bar.get('legend_labels', {}).get(category, category)} [N]"
        drawing.add(String(x + 8, 3.6, label, fontName=th.font("OpenSans"), fontSize=6.3, fillColor=th.INK_2))
        x += 12 + len(label) * 3.6
    return drawing


def _batch_summary(t: ReportTemplate, s: dict) -> list:
    section = t.section("batch_summary")
    extra = section.model_extra or {}
    tile_w = pr.RIGHT_W / len(section.tiles)
    cells = [[Paragraph(_ph(f.placeholder), s["tile_v"]) for f in section.tiles],
             [Paragraph(_e(f.label), s["tile_k"]) for f in section.tiles]]
    grid = Table(cells, colWidths=[tile_w] * len(section.tiles))
    grid.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), th.ZEBRA),
        ("LINEAFTER", (0, 0), (-2, -1), 1.5, th.WHITE),
        ("TOPPADDING", (0, 0), (-1, 0), 3), ("BOTTOMPADDING", (0, 1), (-1, 1), 3),
        ("TOPPADDING", (0, 1), (-1, 1), 0), ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
        ("LEFTPADDING", (0, 0), (-1, -1), 1), ("RIGHTPADDING", (0, 0), (-1, -1), 1),
    ]))
    line = extra.get("detail_line", {})
    detail = line.get("separator", " · ").join(f"{f['label']}: {f['placeholder']}" for f in line.get("fields", []))
    parts: list = [Paragraph(_e(section.title), s["h2"]), grid, Spacer(1, 4), _priority_legend(t, pr.RIGHT_W),
                   Paragraph(_e(detail), s["small"])]
    chart = extra.get("chart")
    if chart:
        label = f"[{chart['type'].title()} of fit scores · C / B / A thresholds marked]"
        parts += [Spacer(1, 2), _chart_box(pr.RIGHT_W, chart.get("height_in", 0.95) * 72, label)]
    return parts


def _top_matches(t: ReportTemplate, s: dict) -> list:
    section = t.section("top_matches")
    data: list[list] = [[Paragraph(_e(c.label or c.key), s["head"]) for c in section.columns]]
    for _ in range(section.max_rows or 10):
        row = []
        for column in section.columns:
            text = _ph(column.placeholder)
            if column.key == "company":
                text = f"<b>{text}</b>"
                if column.sub_line:
                    sub = column.sub_line
                    text += (f"<br/><font size='{sub.get('size_pt', 5.8)}' color='#7A828C'>"
                             f"{_e(sub.get('placeholder', ''))}</font>")
            row.append(Paragraph(text, s["cell"]))
        data.append(row)
    table = Table(data, colWidths=section.column_widths(), repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), th.NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 1.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, th.RULE),
    ]
    for i in range(2, len(data), 2):
        style.append(("BACKGROUND", (0, i), (-1, i), th.ZEBRA))
    table.setStyle(TableStyle(style))
    suffix = (section.title_suffix or "").format(shown="[n]", total="[N]")
    title = f"{_e(section.title)}  <font size='6.5' color='#4A5360'>{_e(suffix)}</font>"
    note = " ".join(n.text for n in section.footnotes)
    return [Paragraph(title, s["h2"]), table, Spacer(1, 1.5), Paragraph(_e(note), s["small"])]


def _screen_out(t: ReportTemplate, s: dict) -> list:
    section = t.section("screen_out_analysis")
    extra = section.model_extra or {}
    reason = next(f for f in section.item_fields if f.key == "reason")
    count = next(f for f in section.item_fields if f.key == "count")
    share = next(f for f in section.item_fields if f.key == "share")
    items = section.max_items or 5
    label_w, value_w = extra.get("label_width_pt", 128), extra.get("value_width_pt", 44)
    bar_w = pr.LEFT_W - label_w - value_w
    row_h = 12
    drawing = Drawing(pr.LEFT_W, row_h * items)
    for i in range(items):
        y = row_h * items - (i + 1) * row_h + 3
        width = bar_w * (1 - i * 0.18)
        drawing.add(String(0, y + 0.6, reason.placeholder, fontName=th.font("OpenSans"), fontSize=6.8,
                           fillColor=PLACEHOLDER_INK))
        drawing.add(Rect(label_w, y, width, 6.5, fillColor=th.ZEBRA, strokeColor=th.RULE, strokeDashArray=[3, 2],
                         strokeWidth=0.5, rx=1.5, ry=1.5))
        drawing.add(String(label_w + width + 3, y + 0.6, f"{share.placeholder} {count.placeholder}",
                           fontName=th.font("OpenSans-SemiBold"), fontSize=6.6, fillColor=PLACEHOLDER_INK))
    footnote = (section.footnote or "").format(pass_count="[N]")
    return [Paragraph(_e(section.title), s["h2"]), drawing, Spacer(1, 2), Paragraph(_e(footnote), s["small"])]


def _diligence(t: ReportTemplate, s: dict) -> list:
    section = t.section("diligence_flags")
    parts: list = [Paragraph(_e(section.title), s["h2"])]
    items = sorted(section.items, key=lambda i: i.priority)[: section.max_items or 6]
    for item in items:
        parts.append(Paragraph(f"• {_ph(item.placeholder)}", s["body"]))
    return parts


def _callout(t: ReportTemplate, s: dict) -> Table:
    section = t.section("recommended_next_action")
    text = f"<b>{_e(section.title)}</b><br/>{_ph(section.placeholder or '')}"
    table = Table([[Paragraph(text, s["callout"])]], colWidths=[pr.CONTENT_W])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), th.CALLOUT),
        ("LINEBEFORE", (0, 0), (0, -1), 2.5, th.NAVY),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def render_blank_template(template: ReportTemplate | None = None) -> bytes:
    """One-page PDF showing the report structure with placeholders only."""
    t = template or load_template()
    th.register_fonts()
    s = pr._styles()  # noqa: SLF001 - share the report's typography
    subtitle = t.header["subtitle"]
    fields = subtitle["fields"]
    sub_text = subtitle.get("separator", " · ").join(
        f"{f.get('prefix', '')}{f['placeholder']}{f.get('suffix', '')}" for f in fields)
    story = [
        Paragraph(_e(t.title), s["title"]),
        Paragraph(_ph(sub_text), s["subtitle"]),
        Spacer(1, 7),
        pr._two_column(_investor_profile(t, s), _batch_summary(t, s)),  # noqa: SLF001
        Spacer(1, 8),
        *_top_matches(t, s),
        Spacer(1, 8),
        pr._two_column(_screen_out(t, s), _diligence(t, s)),  # noqa: SLF001
        Spacer(1, 8),
        _callout(t, s),
    ]
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, leftMargin=pr.MARGIN_X, rightMargin=pr.MARGIN_X,
                            topMargin=pr.TOP, bottomMargin=pr.BOTTOM,
                            title=f"{t.document_title} — Template", author=t.footer["ten_capital"]["compiled_by"],
                            subject="Report structure template (no data)", creator="Dealflow Batch Screener")
    footer = pr._footer("[DATE]", page_label="[PAGE#]")  # noqa: SLF001
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
