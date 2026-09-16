"""Altair charts for the Streamlit results view (dark TEN Capital theme).

Single-series charts use one hue; priority uses an ordinal palette validated against the dark
card surface (#101E33): pairwise OKLab ΔE ≥ 17 under normal, protan, deutan and tritan vision.
The PASS step is deliberately recessive, so every chart labels its values; every chart has
tooltips, and identity is never color alone. The PDF keeps the light print palette.
"""

from __future__ import annotations

import altair as alt
import pandas as pd

from app.models.enums import Priority
from app.models.screening import BatchSummary

#: Dark-surface ordinal palette (see module docstring).
PRIORITY_DARK = {Priority.A: "#CFE2FB", Priority.B: "#79A9E3", Priority.C: "#3D6AA8",
                 Priority.HOLD: "#F3A22A", Priority.PASS: "#283548"}
BAR = "#79A9E3"
BAR_STRONG = "#CFE2FB"
INK = "#F3F6FA"
INK_300 = "#C4D0E0"
INK_500 = "#7E90A8"
AXIS = {"labelColor": INK_300, "titleColor": INK_500, "gridColor": "#1E354F", "domainColor": "#1E354F",
        "tickColor": "#1E354F", "labelFontSize": 11, "titleFontSize": 11, "labelFont": "Inter",
        "titleFont": "Inter"}


def _style(chart: alt.Chart) -> alt.Chart:
    return chart.configure_axis(**AXIS).configure_view(strokeWidth=0).configure(
        background="transparent").configure_legend(labelColor=INK, titleColor=INK_500, orient="top")


def priority_chart(summary: BatchSummary) -> alt.Chart:
    order = [p.value for p in Priority]
    frame = pd.DataFrame({"Priority": order, "Companies": [summary.priority_counts.get(p, 0) for p in order]})
    bars = alt.Chart(frame).mark_bar(cornerRadiusEnd=4, height=18).encode(
        y=alt.Y("Priority:N", sort=order, title=None, axis=alt.Axis(labelOverlap=False, labelLimit=160)),
        x=alt.X("Companies:Q", title="Companies", axis=alt.Axis(tickMinStep=1)),
        color=alt.Color("Priority:N", scale=alt.Scale(domain=order, range=[PRIORITY_DARK[p] for p in Priority]),
                        legend=None),
        tooltip=["Priority", "Companies"],
    )
    labels = bars.mark_text(align="left", dx=4, color=INK).encode(text="Companies:Q", color=alt.value(INK))
    return _style((bars + labels).properties(height=36 * len(order)))


def score_histogram(scores: list[float], thresholds: tuple[float, float, float]) -> alt.Chart:
    frame = pd.DataFrame({"Fit score": scores})
    hist = alt.Chart(frame).mark_bar(color=BAR, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X("Fit score:Q", bin=alt.Bin(extent=[0, 100], step=5), title="Confidence-adjusted fit score"),
        y=alt.Y("count():Q", title="Companies"),
        tooltip=[alt.Tooltip("count():Q", title="Companies"),
                 alt.Tooltip("Fit score:Q", bin=alt.Bin(extent=[0, 100], step=5), title="Score band")],
    )
    rules = pd.DataFrame({"x": list(thresholds), "label": ["C", "B", "A"]})
    lines = alt.Chart(rules).mark_rule(strokeDash=[3, 3], color=INK_500).encode(x="x:Q")
    text = alt.Chart(rules).mark_text(dy=-6, color=INK_300, baseline="bottom").encode(
        x="x:Q", y=alt.value(0), text="label:N")
    return _style((hist + lines + text).properties(height=200))


def reasons_chart(summary: BatchSummary) -> alt.Chart | None:
    if not summary.exclusion_reasons:
        return None
    frame = pd.DataFrame([r.model_dump() for r in summary.exclusion_reasons])
    bars = alt.Chart(frame).mark_bar(color=BAR_STRONG, cornerRadiusEnd=4, height=16).encode(
        y=alt.Y("reason:N", sort="-x", title=None, axis=alt.Axis(labelOverlap=False, labelLimit=260)),
        x=alt.X("pct:Q", title="% of screened-out companies"),
        tooltip=[alt.Tooltip("reason:N", title="Reason"), alt.Tooltip("count:Q", title="Companies"),
                 alt.Tooltip("pct:Q", title="% of passes", format=".1f")],
    )
    labels = bars.mark_text(align="left", dx=4, color=INK).encode(text=alt.Text("pct:Q", format=".0f"))
    return _style((bars + labels).properties(height=max(120, 28 * len(frame))))


def distribution_chart(counts: dict[str, int], title: str) -> alt.Chart:
    frame = pd.DataFrame({"Group": list(counts), "Companies": list(counts.values())})
    bars = alt.Chart(frame).mark_bar(color=BAR, cornerRadiusEnd=4, height=14).encode(
        y=alt.Y("Group:N", sort=list(counts), title=None, axis=alt.Axis(labelOverlap=False, labelLimit=200)),
        x=alt.X("Companies:Q", title=title, axis=alt.Axis(tickMinStep=1)),
        tooltip=["Group", "Companies"],
    )
    labels = bars.mark_text(align="left", dx=4, color=INK).encode(text="Companies:Q")
    return _style((bars + labels).properties(height=max(110, 24 * len(frame))))
