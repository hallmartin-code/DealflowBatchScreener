"""TEN Capital house style: palette, priority colors, Open Sans registration.

Priority colors are an ordinal blue ramp (A → C), amber for HOLD and a light neutral for PASS.
The set was checked for pairwise OKLab ΔE ≥ 15 under normal vision and simulated protan,
deutan and tritan vision. The lighter fills are below 3:1 contrast on white, so every
use pairs them with a text label; text itself always uses ink colors.
"""

from __future__ import annotations

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from app.config import FONT_DIR, LOGO_PATH
from app.models.enums import Priority
from app.utils.logging import get_logger

LOGGER = get_logger(__name__)

NAVY_HEX = "#1F3864"
BLUE_HEX = "#2E75B6"
NAVY = HexColor(NAVY_HEX)
BLUE = HexColor(BLUE_HEX)
INK = HexColor("#1F2328")
INK_2 = HexColor("#4A5360")
MUTED = HexColor("#7A828C")
RULE = HexColor("#D9DDE3")
ZEBRA = HexColor("#F5F7FA")
CALLOUT = HexColor("#EEF3FA")
WHITE = HexColor("#FFFFFF")
ALERT = HexColor("#8C1D18")

PRIORITY_HEX: dict[Priority, str] = {
    Priority.A: "#1F3864",
    Priority.B: "#2E75B6",
    Priority.C: "#7FA7D6",
    Priority.HOLD: "#C98A1B",
    Priority.PASS: "#D5D9DF",
}
PRIORITY_SHORT = {Priority.A: "A", Priority.B: "B", Priority.C: "C", Priority.HOLD: "Hold", Priority.PASS: "Pass"}

FONT_FILES = {
    "OpenSans": "OpenSans-Regular.ttf",
    "OpenSans-SemiBold": "OpenSans-SemiBold.ttf",
    "OpenSans-Bold": "OpenSans-Bold.ttf",
    "OpenSans-Italic": "OpenSans-Italic.ttf",
}
FALLBACKS = {"OpenSans": "Helvetica", "OpenSans-SemiBold": "Helvetica-Bold",
             "OpenSans-Bold": "Helvetica-Bold", "OpenSans-Italic": "Helvetica-Oblique"}
_resolved: dict[str, str] | None = None


def register_fonts() -> dict[str, str]:
    global _resolved
    if _resolved is not None:
        return _resolved
    resolved: dict[str, str] = {}
    for name, filename in FONT_FILES.items():
        try:
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / filename)))
            resolved[name] = name
        except Exception:  # noqa: BLE001 - a missing font must not stop a report
            LOGGER.warning("Font %s unavailable; using %s", filename, FALLBACKS[name])
            resolved[name] = FALLBACKS[name]
    if resolved["OpenSans"] == "OpenSans":
        pdfmetrics.registerFontFamily("OpenSans", normal="OpenSans", bold=resolved["OpenSans-Bold"],
                                      italic=resolved["OpenSans-Italic"], boldItalic=resolved["OpenSans-Bold"])
    _resolved = resolved
    return resolved


def font(name: str) -> str:
    return register_fonts().get(name, FALLBACKS.get(name, "Helvetica"))


def logo_path():
    return LOGO_PATH if LOGO_PATH.is_file() else None
