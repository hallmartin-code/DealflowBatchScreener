"""Charts: matplotlib PNGs for the PDF and plain data frames for the Streamlit views.

Single-series charts use one hue; thin bars; recessive axes; values labeled in ink.
"""

from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.ticker import MaxNLocator  # noqa: E402

from app.config import FONT_DIR  # noqa: E402
from app.reports.theme import BLUE_HEX  # noqa: E402

INK = "#1F2328"
MUTED = "#7A828C"
GRID = "#E3E6EA"
_FONT_READY = False


def _font_family() -> str:
    global _FONT_READY
    if not _FONT_READY:
        for name in ("OpenSans-Regular.ttf", "OpenSans-SemiBold.ttf"):
            path = FONT_DIR / name
            if path.is_file():
                font_manager.fontManager.addfont(str(path))
        _FONT_READY = True
    names = {f.name for f in font_manager.fontManager.ttflist}
    return "Open Sans" if "Open Sans" in names else "DejaVu Sans"


def fit_histogram_png(scores: list[float], thresholds: tuple[float, float, float], *,
                      width_in: float = 3.2, height_in: float = 1.05, dpi: int = 220) -> bytes:
    """Distribution of confidence-adjusted fit scores with the C/B/A thresholds marked."""
    family = _font_family()
    fig, ax = plt.subplots(figsize=(width_in, height_in), dpi=dpi)
    bins = list(range(0, 105, 5))
    ax.hist(scores or [0], bins=bins, color=BLUE_HEX if scores else "#FFFFFF", edgecolor="white",
            linewidth=0.8, rwidth=0.9)
    top = ax.get_ylim()[1] * 1.22
    ax.set_ylim(0, top)
    for value, label in zip(thresholds, ("C", "B", "A"), strict=True):
        ax.axvline(value, ymax=0.84, color=MUTED, linewidth=0.6, linestyle=(0, (2, 2)))
        ax.text(value, top * 0.9, f"{label} ≥ {value:g}", fontsize=5.3, color=MUTED, family=family,
                va="center", ha="center")
    ax.set_xlim(0, 100)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.tick_params(axis="both", labelsize=5.5, colors=MUTED, length=0, pad=1.5)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=3, integer=True))
    for label in ax.get_xticklabels() + ax.get_yticklabels():
        label.set_family(family)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.grid(axis="y", color=GRID, linewidth=0.4)
    ax.set_axisbelow(True)
    ax.set_xlabel("Confidence-adjusted fit score (companies passing hard filters)", fontsize=5.5,
                  color=MUTED, family=family, labelpad=1.5)
    fig.tight_layout(pad=0.2)
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", facecolor="white")
    plt.close(fig)
    return buffer.getvalue()
