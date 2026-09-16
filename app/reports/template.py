"""Report structure template: the single source of truth for the DEALFLOW BATCH SCREEN layout.

``templates/dealflow_batch_screen.template.json`` defines sections, fields, labels, column widths,
character limits, placeholders, footnotes, the footer and the one-page reduction ladder. It holds
no company or investor data. The PDF renderer, the blank template preview and the Markdown
specification (``docs/report_structure_template.md``) are all generated from it.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
DEFAULT_TEMPLATE = TEMPLATE_DIR / "dealflow_batch_screen.template.json"
REQUIRED_SECTIONS = ("investor_profile", "batch_summary", "top_matches", "screen_out_analysis",
                     "diligence_flags", "recommended_next_action")


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow")


class FieldSpec(_Model):
    key: str
    label: str | None = None
    source: str | None = None
    format: str | None = None
    placeholder: str = ""
    max_chars: int | None = None
    empty_text: str | None = None
    required: bool = False
    prefix: str = ""
    suffix: str = ""
    width_pt: float | None = None
    sub_line: dict[str, Any] | None = None
    markers: dict[str, str] = Field(default_factory=dict)


class Footnote(_Model):
    key: str
    text: str
    always: bool = False
    when: str | None = None


class FlagItem(_Model):
    key: str
    priority: int
    label: str
    pattern: str
    placeholder: str


class Section(_Model):
    id: str
    title: str
    row: int
    column: str  # left | right | full
    type: str
    description: str = ""
    fields: list[FieldSpec] = Field(default_factory=list)
    tiles: list[FieldSpec] = Field(default_factory=list)
    columns: list[FieldSpec] = Field(default_factory=list)
    item_fields: list[FieldSpec] = Field(default_factory=list)
    items: list[FlagItem] = Field(default_factory=list)
    footnotes: list[Footnote] = Field(default_factory=list)
    footnote: str | None = None
    empty_text: str | None = None
    max_rows: int | None = None
    min_rows: int | None = None
    max_items: int | None = None
    min_items: int | None = None
    title_suffix: str | None = None
    placeholder: str | None = None

    def column_widths(self) -> list[float]:
        return [c.width_pt or 0 for c in self.columns]

    def column_labels(self) -> list[str]:
        return [c.label or c.key for c in self.columns]

    def col(self, key: str) -> FieldSpec:
        return next(c for c in self.columns if c.key == key)


class Rung(_Model):
    rows: int
    reason_lines: bool
    flags: int
    reasons: int
    histogram: bool


class ReportTemplate(_Model):
    template_id: str
    version: str
    title: str
    document_title: str
    purpose: str
    page: dict[str, Any]
    header: dict[str, Any]
    sections: list[Section]
    footer: dict[str, Any]
    reduction_ladder: list[Rung]
    rules: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> ReportTemplate:
        ids = [s.id for s in self.sections]
        missing = [s for s in REQUIRED_SECTIONS if s not in ids]
        if missing:
            raise ValueError(f"Template is missing sections: {', '.join(missing)}")
        if len(set(ids)) != len(ids):
            raise ValueError("Section ids must be unique.")
        margins = self.page["margins_pt"]
        content = self.page["width_pt"] - margins["left"] - margins["right"]
        table = self.section("top_matches")
        if abs(sum(table.column_widths()) - content) > 0.5:
            raise ValueError(f"Top-matches column widths must sum to the content width ({content} pt).")
        if not self.reduction_ladder:
            raise ValueError("The reduction ladder needs at least one rung.")
        if self.page.get("max_pages") != 1:
            raise ValueError("The batch screen is a one-page report.")
        return self

    def section(self, section_id: str) -> Section:
        return next(s for s in self.sections if s.id == section_id)

    @property
    def content_width(self) -> float:
        m = self.page["margins_pt"]
        return self.page["width_pt"] - m["left"] - m["right"]


def load_template(path: Path | None = None) -> ReportTemplate:
    if path is None:
        return _default_template()
    return ReportTemplate.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def _default_template() -> ReportTemplate:
    return ReportTemplate.model_validate(json.loads(DEFAULT_TEMPLATE.read_text(encoding="utf-8")))


# ------------------------------------------------------------------------------ Markdown spec


def _cell(value: object) -> str:
    return str(value if value is not None else "").replace("|", r"\|")


def _field_rows(fields: list[FieldSpec], *, width: bool = False) -> list[str]:
    head = "| Field | Label | Source | Format | Limit | Placeholder | If empty |"
    if width:
        head = "| Column | Label | Width (pt) | Source | Format | Limit | Placeholder |"
    rows = [head, "|" + "---|" * (head.count("|") - 1)]
    for f in fields:
        limit = f"{f.max_chars} chars" if f.max_chars else ""
        if width:
            rows.append(f"| `{f.key}` | {_cell(f.label)} | {f.width_pt:g} | `{_cell(f.source)}` | {_cell(f.format)} | "
                        f"{limit} | {_cell(f.placeholder)} |")
            if f.sub_line:
                sub = f.sub_line
                rows.append(f"| ↳ sub-line | | | `{_cell(sub.get('source'))}` | {sub.get('size_pt', '')} pt | "
                            f"{sub.get('max_chars', '')} chars | {_cell(sub.get('placeholder'))} |")
        else:
            rows.append(f"| `{f.key}` | {_cell(f.label)} | `{_cell(f.source)}` | {_cell(f.format)} | {limit} | "
                        f"{_cell(f.placeholder)} | {_cell(f.empty_text)} |")
    return rows


def render_markdown(template: ReportTemplate | None = None) -> str:
    t = template or load_template()
    page = t.page
    m = page["margins_pt"]
    lines = [
        f"# {t.title} — Report Structure Template",
        "",
        "<!-- Generated from app/reports/templates/dealflow_batch_screen.template.json by "
        "`python -m app.cli template`. Edit the JSON, not this file. -->",
        "",
        f"Template `{t.template_id}` v{t.version}. {t.purpose}",
        "",
        "This template contains structure only: sections, fields, formats, limits and placeholders. "
        "It holds no company, investor or batch data. Every value is filled from a screening run.",
        "",
        "## Page",
        "",
        "| Property | Value |",
        "|---|---|",
        f"| Size | {page['size']} {page['orientation']} ({page['width_pt']} × {page['height_pt']} pt) |",
        f"| Margins | left {m['left']} · right {m['right']} · top {m['top']} · bottom {m['bottom']} pt |",
        f"| Columns | left {page['left_column_pt']} pt · gap {page['column_gap_pt']} pt · right "
        f"{t.content_width - page['left_column_pt'] - page['column_gap_pt']:g} pt |",
        f"| Pages | exactly {page['max_pages']} |",
        f"| Font | {page['font_family']} |",
        "| Priority colors | " + ", ".join(f"{k} `{v}`" for k, v in page["priority_colors"].items()) + " |",
        "",
        "## Layout",
        "",
        "```text",
    ]
    rows: dict[int, list] = {}
    for s in t.sections:
        rows.setdefault(s.row, []).append(s)
    lines.append(f"{t.title}")
    subtitle = t.header["subtitle"]
    lines.append(subtitle.get("separator", " · ").join(
        f"{f.get('prefix', '')}{f['placeholder']}{f.get('suffix', '')}" for f in subtitle["fields"]))
    for number in sorted(rows):
        parts = [f"{s.title} ({s.column})" for s in rows[number]]
        lines.append(f"Row {number}: " + " | ".join(parts))
    lines.append(t.footer["confidentiality"]["text"])
    lines.append(t.footer["ten_capital"]["pattern"])
    lines += ["```", "", "## Header", "", f"**Title:** `{t.header['title']['text']}` "
              f"({t.header['title']['font']}, {t.header['title']['size_pt']} pt)", "",
              "**Subtitle** (fields joined with ` · `):", ""]
    lines += _field_rows([FieldSpec.model_validate(f) for f in t.header["subtitle"]["fields"]])
    for number, s in enumerate(t.sections, start=1):
        lines += ["", f"## {number}. {s.title}", "", f"*Row {s.row}, {s.column} column · type `{s.type}`.* "
                  f"{s.description}", ""]
        if s.fields:
            lines += _field_rows(s.fields)
        if s.tiles:
            lines += ["**KPI tiles** (left to right):", ""] + _field_rows(s.tiles)
            extra = s.model_extra or {}
            bar = extra.get("priority_bar")
            if bar:
                lines += ["", f"**Priority bar:** {bar['description']} Categories: {', '.join(bar['categories'])}."]
            detail = extra.get("detail_line")
            if detail:
                lines += ["", "**Detail line:**", ""]
                lines += _field_rows([FieldSpec.model_validate(f) for f in detail["fields"]])
            chart = extra.get("chart")
            if chart:
                lines += ["", f"**Chart `{chart['id']}`** ({chart['type']}, "
                          f"{'optional' if chart.get('optional') else 'required'}): {chart['description']}"]
        if s.columns:
            extra = s.model_extra or {}
            lines += [f"**Rows:** {extra.get('row_source', '')}; {s.min_rows}–{s.max_rows} rows. "
                      f"Title suffix: `{s.title_suffix}`.", ""]
            lines += _field_rows(s.columns, width=True)
            markers = [f"`{v.strip()}` = {k.replace('_', ' ')}" for c in s.columns for k, v in c.markers.items()]
            if markers:
                lines += ["", "**Markers:** " + "; ".join(markers)]
            lines += ["", "**Footnotes:**", ""]
            lines += [f"- {n.text} ({'always' if n.always else 'when ' + (n.when or '')})" for n in s.footnotes]
        if s.item_fields:
            extra = s.model_extra or {}
            lines += [f"**Items:** {extra.get('row_source', '')}; {s.min_items}–{s.max_items} items.", ""]
            lines += _field_rows(s.item_fields)
            lines += ["", "**Allowed reasons:** " + ", ".join(extra.get("allowed_reasons", []))]
        if s.items:
            lines += [f"**Items:** {s.min_items}–{s.max_items}, highest priority first.", "",
                      "| Priority | Flag | Pattern |", "|---|---|---|"]
            lines += [f"| {i.priority} | `{i.key}` | {_cell(i.placeholder)} |"
                      for i in sorted(s.items, key=lambda x: x.priority)]
        if s.type == "callout":
            extra = s.model_extra or {}
            lines += [f"**Source:** `{extra.get('source', '')}`", "", f"**Placeholder:** {s.placeholder}", "",
                      "**Sentence rules:**", ""]
            lines += [f"- {rule}" for rule in extra.get("sentence_rules", [])]
        if s.footnote:
            lines += ["", f"**Footnote:** {s.footnote}"]
        if s.empty_text:
            lines += ["", f"**If empty:** {s.empty_text}"]
    footer = t.footer
    lines += ["", "## Footer", "",
              f"1. `{footer['confidentiality']['text']}` — {footer['confidentiality']['font']}, "
              f"{footer['confidentiality']['size_pt']} pt, centered.",
              f"2. TEN Capital footer: `{footer['ten_capital']['pattern']}` — "
              f"{footer['ten_capital']['font']} {footer['ten_capital']['size_pt']} pt, centered; logo "
              f"`{footer['ten_capital']['logo']['file']}` at {footer['ten_capital']['logo']['width_pt']} × "
              f"{footer['ten_capital']['logo']['height_pt']} pt.",
              "", "## One-page reduction ladder", "",
              "Tried in order until the report fits on one page.", "",
              "| Step | Top-match rows | Reason sub-lines | Diligence flags | Screen-out reasons | Histogram |",
              "|---|---|---|---|---|---|"]
    for index, rung in enumerate(t.reduction_ladder, start=1):
        lines.append(f"| {index} | {rung.rows} | {'yes' if rung.reason_lines else 'no'} | {rung.flags} | "
                     f"{rung.reasons} | {'yes' if rung.histogram else 'no'} |")
    lines += ["", "## Rules", ""] + [f"- {rule}" for rule in t.rules]
    return "\n".join(lines) + "\n"
