"""Value normalization: money, currency, percentages, counts, durations, dates, stages.

Each parser returns a ``Parsed`` object holding the normalized value plus notes and flags,
so the caller can keep the original text, record how it was interpreted, and raise
anomalies instead of silently correcting data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

_MULTIPLIERS = {"k": 1e3, "m": 1e6, "mm": 1e6, "mn": 1e6, "mil": 1e6, "b": 1e9, "bn": 1e9}
_WORD_MULTIPLIERS = {"thousand": 1e3, "million": 1e6, "millions": 1e6, "billion": 1e9, "billions": 1e9}

# Currency markers -> ISO code. Longer markers first so "CA$" beats "$".
_CURRENCY_MARKERS: list[tuple[str, str]] = [
    ("US$", "USD"), ("USD", "USD"), ("CA$", "CAD"), ("C$", "CAD"), ("CAD", "CAD"), ("AU$", "AUD"),
    ("A$", "AUD"), ("AUD", "AUD"), ("NZ$", "NZD"), ("NZD", "NZD"), ("S$", "SGD"), ("SGD", "SGD"),
    ("R$", "BRL"), ("BRL", "BRL"), ("€", "EUR"), ("EUR", "EUR"), ("£", "GBP"), ("GBP", "GBP"),
    ("₹", "INR"), ("INR", "INR"), ("¥", "JPY"), ("JPY", "JPY"), ("₪", "ILS"), ("ILS", "ILS"),
    ("CHF", "CHF"), ("SEK", "SEK"), ("NOK", "NOK"), ("DKK", "DKK"), ("$", "USD"),
]
_CURRENCY_ALT = "|".join(re.escape(m) for m, _ in _CURRENCY_MARKERS)
_CURRENCY_CODE = dict(_CURRENCY_MARKERS)

_AMOUNT_RE = re.compile(
    rf"""(?P<neg>-|\()?\s*
        (?P<currency>{_CURRENCY_ALT})?\s*
        (?P<neg2>-)?
        (?P<number>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)
        (?:\s*(?P<suffix>mm|mn|mil|bn|[kmb])(?![a-z]))?
        (?:\s*(?P<word>thousand|millions?|billions?))?
        \s*(?P<currency_after>{_CURRENCY_ALT})?
    """,
    re.IGNORECASE | re.VERBOSE,
)
_RANGE_SPLIT = re.compile(r"\s*(?:--|–|—|\bto\b|\bthrough\b|(?<=[\dkKmMbB])\s*-\s*(?=[$€£\d]))\s*", re.I)
_PERCENT_RE = re.compile(r"(?P<number>-?\d+(?:\.\d+)?)\s*%")
_MULTIPLE_RE = re.compile(r"(?P<number>\d+(?:\.\d+)?)\s*x\b", re.I)
_HEADER_UNIT_RE = re.compile(
    r"\(\s*(?:[$€£]|usd|eur|gbp)?\s*(?P<u1>k|000s?|thousands?|m|mm|mn|millions?|b|bn|billions?)\s*\)"
    r"|\bin\s+(?P<u2>thousands|millions|billions)\b"
    r"|\b(?:usd|eur|gbp|\$)\s*(?P<u3>k|m|mm|mn|bn)\b",
    re.I,
)
_HEADER_UNIT_VALUES = {"k": 1e3, "000": 1e3, "000s": 1e3, "thousand": 1e3, "thousands": 1e3,
                       "m": 1e6, "mm": 1e6, "mn": 1e6, "million": 1e6, "millions": 1e6,
                       "b": 1e9, "bn": 1e9, "billion": 1e9, "billions": 1e9}
_FORMULA_ERRORS = {"#REF!", "#VALUE!", "#DIV/0!", "#N/A", "#NAME?", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"}
_PRE_REVENUE = re.compile(r"\bpre[\s-]?revenue\b|\bno\s+revenue\b|^\s*none\s*$|^\s*0\s*$|^\s*\$\s*0\s*$", re.I)


@dataclass
class Parsed:
    value: Any = None
    unit: str | None = None
    notes: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)  # anomaly codes
    exact: bool = True

    @property
    def ok(self) -> bool:
        return self.value is not None


def is_formula_error(text: str | None) -> bool:
    return bool(text) and str(text).strip().upper() in _FORMULA_ERRORS


def header_unit_multiplier(header: str | None) -> float | None:
    """Scale implied by a column header such as 'Raise ($M)' or 'Revenue (in thousands)'."""
    if not header:
        return None
    match = _HEADER_UNIT_RE.search(header)
    if not match:
        return None
    unit = (match.group("u1") or match.group("u2") or match.group("u3") or "").lower()
    return _HEADER_UNIT_VALUES.get(unit)


def detect_currency(text: str | None) -> str | None:
    if not text:
        return None
    raw = str(text)
    for marker, code in _CURRENCY_MARKERS:
        if marker.isalpha():
            if re.search(rf"(?<![A-Za-z]){re.escape(marker)}(?![A-Za-z])", raw, re.I):
                return code
        elif marker in raw:
            return code
    return None


def _is_year(number: float, raw_number: str) -> bool:
    return "." not in raw_number and "," not in raw_number and 1900 <= number <= 2100


def parse_money(
    text: Any,
    *,
    fx_to_usd: dict[str, float] | None = None,
    default_currency: str | None = None,
    header_multiplier: float | None = None,
    strict: bool = False,
    allow_negative: bool = False,
) -> Parsed:
    """Parse the first monetary amount and convert it to USD.

    ``strict`` (deck text) requires a currency marker or magnitude, so "Series 3" or "2026"
    are never read as money. ``header_multiplier`` applies only to bare numbers.
    """
    fx = fx_to_usd or {"USD": 1.0}
    out = Parsed(unit="USD")
    if text is None or isinstance(text, bool):
        return Parsed()
    if isinstance(text, (int, float)):
        amount = float(text)
        if amount != amount:  # NaN
            return Parsed()
        if header_multiplier and abs(amount) < 100_000:
            amount *= header_multiplier
            out.notes.append(f"scaled ×{header_multiplier:,.0f} from column header")
        elif 0 < abs(amount) < 1000:
            return Parsed(flags=["AMBIGUOUS_UNIT"],
                          notes=[f"{amount:g} has no currency or magnitude; not interpreted"])
        currency = default_currency or "USD"
        return _finish(amount, currency, fx, out, allow_negative)
    raw = str(text).strip()
    if not raw:
        return Parsed()
    if is_formula_error(raw):
        return Parsed(flags=["FORMULA_ERROR"], notes=[f"spreadsheet error value {raw}"])

    for match in _AMOUNT_RE.finditer(raw):
        raw_number = match.group("number")
        number = float(raw_number.replace(",", ""))
        suffix = (match.group("suffix") or "").lower()
        word = (match.group("word") or "").lower()
        marker = match.group("currency") or match.group("currency_after")
        negative = bool(match.group("neg") or match.group("neg2"))
        if suffix:
            amount = number * _MULTIPLIERS[suffix]
        elif word:
            amount = number * _WORD_MULTIPLIERS[word]
        else:
            if not marker and (strict or (_is_year(number, raw_number) and not header_multiplier)):
                continue
            amount = number
            if header_multiplier and number < 100_000:
                amount = number * header_multiplier
                out.notes.append(f"scaled ×{header_multiplier:,.0f} from column header")
            elif not marker and 0 < number < 1000:
                return Parsed(flags=["AMBIGUOUS_UNIT"],
                              notes=[f"'{raw[:30]}' has no currency or magnitude; not interpreted"])
        currency = (_CURRENCY_CODE.get(marker.upper()) if marker else None) or default_currency or "USD"
        if negative:
            amount = -amount
        return _finish(amount, currency, fx, out, allow_negative)
    if strict:
        return Parsed()
    return Parsed(flags=["INVALID_CURRENCY"], notes=[f"could not read an amount from '{raw[:40]}'"])


def _finish(amount: float, currency: str, fx: dict[str, float], out: Parsed, allow_negative: bool) -> Parsed:
    if amount < 0:
        if allow_negative:
            out.notes.append("negative value read as a magnitude")
            amount = abs(amount)
        else:
            out.flags.append("NEGATIVE_VALUE")
            out.notes.append("negative amount")
    if currency != "USD":
        rate = fx.get(currency)
        if rate is None:
            out.flags.append("UNKNOWN_CURRENCY")
            out.notes.append(f"no FX rate for {currency}; value left unconverted")
            out.unit = currency
            out.value = amount
            return out
        out.notes.append(f"converted {currency} {amount:,.0f} at {rate} USD/{currency}")
        out.value = round(amount * rate, 2)
        out.exact = False
        return out
    out.value = amount
    return out


def parse_money_range(text: Any, **kwargs: Any) -> tuple[Parsed, Parsed]:
    """'$1M-$3M', '$1-3M', '500k to 2M' -> (low, high). A bare low side inherits the high suffix."""
    if text is None or isinstance(text, (int, float)):
        single = parse_money(text, **kwargs)
        return single, single
    raw = str(text).strip()
    parts = _RANGE_SPLIT.split(raw, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        high = parse_money(parts[1], **kwargs)
        low_text = parts[0]
        suffix = re.search(r"(mm|mn|bn|[kmb])\s*$", parts[1].strip(), re.I)
        if suffix and not re.search(r"[kmb]|million|thousand|billion", low_text, re.I):
            low_text = f"{low_text.strip()}{suffix.group(1)}"
        low = parse_money(low_text, **kwargs)
        if low.ok and high.ok and low.value > high.value:
            low, high = high, low
        return low, high
    single = parse_money(raw, **kwargs)
    return single, single


def parse_percent(text: Any) -> Parsed:
    """'140% YoY' -> 140.0; a bare fraction 0.65 in a percent column -> 65.0 (noted)."""
    if text is None or isinstance(text, bool):
        return Parsed()
    if isinstance(text, (int, float)):
        value = float(text)
        if value != value:
            return Parsed()
        if -1.0 <= value <= 1.0 and value != 0:
            return Parsed(value * 100, "%", notes=["fraction converted to percent"])
        return Parsed(value, "%")
    raw = str(text).strip()
    if is_formula_error(raw):
        return Parsed(flags=["FORMULA_ERROR"])
    match = _PERCENT_RE.search(raw)
    if match:
        return Parsed(float(match.group("number")), "%")
    multiple = _MULTIPLE_RE.search(raw)
    if multiple:
        value = (float(multiple.group("number")) - 1) * 100
        return Parsed(value, "%", notes=[f"{multiple.group(0)} growth read as {value:.0f}%"])
    bare = re.fullmatch(r"-?\d+(?:\.\d+)?", raw)
    if bare:
        return parse_percent(float(raw))
    return Parsed()


_COUNT_RE = re.compile(r"(?P<number>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<suffix>k\b|\+)?", re.I)
_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10, "a dozen": 12, "dozens": 24, "several": 3}


def parse_count(text: Any) -> Parsed:
    """'12 paying customers' -> 12; '1.2k users' -> 1200; 'none' -> 0; 'yes' -> 1 (inexact)."""
    if text is None or isinstance(text, bool):
        return Parsed()
    if isinstance(text, (int, float)):
        if text != text:
            return Parsed()
        if text < 0:
            return Parsed(int(text), flags=["NEGATIVE_VALUE"])
        return Parsed(int(text))
    raw = str(text).strip()
    if is_formula_error(raw):
        return Parsed(flags=["FORMULA_ERROR"])
    low = raw.lower()
    if low in {"none", "no", "0", "zero"}:
        return Parsed(0)
    match = _COUNT_RE.search(raw)
    if match:
        number = float(match.group("number").replace(",", ""))
        if (match.group("suffix") or "").lower() == "k":
            number *= 1000
        result = Parsed(int(number))
        if match.group("suffix") == "+":
            result.notes.append("reported as a lower bound")
        return result
    for word, number in _WORD_NUMBERS.items():
        if re.search(rf"\b{word}\b", low):
            return Parsed(number, exact=False, notes=[f"'{word}' read as {number}"])
    if low in {"yes", "y", "true", "active"}:
        return Parsed(1, exact=False, notes=["'yes' read as at least one"])
    return Parsed()


def parse_months(text: Any) -> Parsed:
    """Runway: '18 months' -> 18; '1.5 years' -> 18; bare 18 -> 18."""
    if text is None or isinstance(text, bool):
        return Parsed()
    if isinstance(text, (int, float)):
        return Parsed(float(text), "months") if text == text else Parsed()
    raw = str(text).strip().lower()
    match = re.search(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|months?|mos?)?", raw)
    if not match:
        return Parsed()
    number = float(match.group(1))
    unit = match.group(2) or "months"
    if unit.startswith("y"):
        return Parsed(number * 12, "months", notes=[f"{number:g} years = {number * 12:g} months"])
    return Parsed(number, "months")


def parse_date(text: Any) -> Parsed:
    if text is None:
        return Parsed()
    if isinstance(text, datetime):
        return Parsed(text.date().isoformat())
    if isinstance(text, date):
        return Parsed(text.isoformat())
    raw = str(text).strip()
    if not raw or is_formula_error(raw):
        return Parsed(flags=["FORMULA_ERROR"] if raw else [])
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y", "%m/%d/%y", "%d.%m.%Y", "%b %d, %Y",
                "%B %d, %Y", "%d %b %Y", "%Y/%m/%d", "%b %Y", "%B %Y", "%Y-%m"):
        try:
            return Parsed(datetime.strptime(raw, fmt).date().isoformat())
        except ValueError:
            continue
    return Parsed(notes=[f"unrecognized date '{raw[:30]}'"])


def parse_bool(text: Any) -> bool | None:
    if isinstance(text, bool):
        return text
    if text is None:
        return None
    low = str(text).strip().lower()
    if low in {"yes", "y", "true", "1", "x"}:
        return True
    if low in {"no", "n", "false", "0"}:
        return False
    return None


def is_pre_revenue(text: Any) -> bool:
    return text is not None and bool(_PRE_REVENUE.search(str(text)))


def money_mentions(text: str, fx_to_usd: dict[str, float] | None = None) -> list[tuple[str, float]]:
    """Every strict money mention in text as (matched text, USD value)."""
    out: list[tuple[str, float]] = []
    for match in _AMOUNT_RE.finditer(text):
        if not (match.group("currency") or match.group("currency_after") or match.group("suffix")
                or match.group("word")):
            continue
        parsed = parse_money(match.group(0), fx_to_usd=fx_to_usd, strict=True)
        if parsed.ok:
            out.append((match.group(0).strip(), float(parsed.value)))
    return out


def format_money(value: float | None, *, none_text: str = "Unknown") -> str:
    if value is None:
        return none_text
    magnitude = abs(value)
    sign = "-" if value < 0 else ""
    if magnitude >= 1e9:
        return f"{sign}${magnitude / 1e9:.2f}B".replace(".00B", "B")
    if magnitude >= 1e6:
        return f"{sign}${magnitude / 1e6:.1f}M".replace(".0M", "M")
    if magnitude >= 1e3:
        return f"{sign}${magnitude / 1e3:.0f}K"
    return f"{sign}${magnitude:,.0f}"


def format_money_range(low: float | None, high: float | None, *, none_text: str = "Any") -> str:
    if low is None and high is None:
        return none_text
    if low is not None and high is not None:
        return format_money(low) if abs(low - high) < 1e-6 else f"{format_money(low)}–{format_money(high)}"
    if high is None:
        return f"{format_money(low)}+"
    return f"up to {format_money(high)}"


def raise_bucket(value: float | None) -> str:
    if value is None:
        return "Unknown"
    for limit, label in ((5e5, "<$500K"), (1e6, "$500K–$1M"), (3e6, "$1M–$3M"), (5e6, "$3M–$5M"),
                         (1e7, "$5M–$10M"), (2.5e7, "$10M–$25M")):
        if value < limit:
            return label
    return "$25M+"


RAISE_BUCKET_ORDER = ["<$500K", "$500K–$1M", "$1M–$3M", "$3M–$5M", "$5M–$10M", "$10M–$25M", "$25M+", "Unknown"]
