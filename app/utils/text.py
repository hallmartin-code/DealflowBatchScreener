"""Small text helpers shared across ingestion, extraction and reporting."""

from __future__ import annotations

import math
import re
import unicodedata
from urllib.parse import urlparse

_WS = re.compile("[ \t    ]+")
_BLANKS = re.compile(r"\n{3,}")
_LIST_SPLIT = re.compile(r"\s*[,;|\n•]\s*")
_ENTITY_SUFFIX = re.compile(
    r"\b(?:llc|l\.l\.c\.|lp|l\.p\.|llp|inc|inc\.|ltd|ltd\.|limited|corp|corporation|co|gmbh|plc|"
    r"sa|ag|bv|pbc|technologies|technology|labs|holdings|group|hq)\b\.?",
    re.IGNORECASE,
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
_WORD = re.compile(r"[a-z][a-z0-9+\-]{2,}")
_URL = re.compile(
    r"\b(?:https?://)?(?:www\.)?([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:com|io|ai|co|net|org|app|"
    r"health|bio|tech|dev|xyz|us|uk|de|fr|ca|eu|so|me|inc|energy|finance|care))\b",
    re.IGNORECASE,
)

STOPWORDS = frozenset("""
the and for with that this from into our their your are was were has have had not but all any
can will its also more most such than then them they which who whom what when where why how
a an of to in on by as at or be is we us you platform solution solutions company companies startup
startups based using use used help helps new first leading world global one two three via per
invest invests investing investment investments seek seeking focus focused stage stages round
rounds check checks prefer preferred typically primarily only must across within between
""".split())

NULL_TOKENS = {"nan", "none", "null", "n/a", "na", "-", "--", "tbd", "?", "nat", "unknown"}


def normalize_text(raw: str) -> str:
    """Collapse horizontal whitespace and runs of blank lines, preserving line structure."""
    lines = [_WS.sub(" ", line).strip() for line in raw.replace("\r\n", "\n").split("\n")]
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()


def clean_cell(value: object) -> str | None:
    """A spreadsheet cell as stripped text, or None when blank/NaN."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if not text or text.lower() in NULL_TOKENS:
        return None
    return text


def truncate(text: str | None, limit: int, *, ellipsis: str = "…") -> str:
    """Shorten to at most ``limit`` characters, breaking on a word boundary when possible."""
    if not text:
        return ""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    if limit <= len(ellipsis):
        return text[:limit]
    cut = text[: limit - len(ellipsis)]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,;:-–—") + ellipsis


def split_list(value: str | list[str] | None) -> list[str]:
    """Split "a, b; c" (or an existing list) into clean, de-duplicated items."""
    if value is None:
        return []
    items = value if isinstance(value, list) else _LIST_SPLIT.split(str(value))
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        cleaned = " ".join(str(item).split()).strip(" .-")
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def normalize_name(name: str | None) -> str:
    """Canonical key for an organization name ("Acme Labs, Inc." -> "acme")."""
    if not name:
        return ""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    stripped = _ENTITY_SUFFIX.sub(" ", ascii_name.lower())
    key = _NON_ALNUM.sub("", stripped)
    return key or _NON_ALNUM.sub("", ascii_name.lower())


def extract_domain(value: str | None) -> str | None:
    """Host without ``www.`` from a URL, bare host or email ("https://www.Acme.io/x" -> "acme.io")."""
    if not value:
        return None
    text = str(value).strip().lower()
    if "@" in text and " " not in text:
        text = text.split("@", 1)[1]
    if "://" not in text:
        text = "http://" + text
    try:
        host = urlparse(text).hostname or ""
    except ValueError:
        return None
    host = host.removeprefix("www.")
    if "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host):
        return None
    return host


def find_urls(text: str) -> list[str]:
    return [m.group(1).lower() for m in _URL.finditer(text)]


_SUFFIXES = ("ations", "ation", "ating", "ated", "ates", "ate", "ings", "ing", "ers", "er", "ed", "es", "s")


def stem(word: str) -> str:
    """Very light suffix stripping so 'automation'/'automate' and 'schedule'/'scheduling' meet."""
    if len(word) <= 4:
        return word
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4 and not word.endswith("ss"):
            word = word[: -len(suffix)]
            break
    if len(word) > 4 and word.endswith("e"):
        word = word[:-1]
    return word


def keywords(text: str | None) -> set[str]:
    """Stemmed content words for overlap comparisons (lowercase, stopwords removed)."""
    if not text:
        return set()
    out: set[str] = set()
    for word in _WORD.findall(text.lower()):
        word = word.strip("-+")
        if len(word) < 3 or word in STOPWORDS:
            continue
        out.add(stem(word))
    return out


def sanitize_filename(name: str, *, max_length: int = 100) -> str:
    """Strip directories and unsafe characters from an uploaded filename."""
    base = name.replace("\\", "/").split("/")[-1]
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    base = _UNSAFE_FILENAME.sub("_", base).strip("._")
    if not base:
        base = "upload"
    if len(base) > max_length:
        stem, dot, ext = base.rpartition(".")
        if dot and len(ext) <= 8:
            base = stem[: max_length - len(ext) - 1] + "." + ext
        else:
            base = base[:max_length]
    return base


def slugify(text: str, *, max_length: int = 60) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", ascii_text).strip("_")
    return (slug or "screen")[:max_length]


def first_sentence(text: str | None, limit: int = 200) -> str:
    if not text:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", " ".join(text.split()), maxsplit=1)
    return truncate(parts[0] if parts else text, limit)


def safe_spreadsheet_value(value: object) -> object:
    """Neutralize spreadsheet formula injection in exported text cells."""
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        if re.fullmatch(r"-\d[\d,.]*%?", value):
            return value
        return "'" + value
    return value
