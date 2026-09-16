"""Pattern-based extraction of company facts from deck slides and CRM free text.

Every slide is read (not just the opening ones). Each hit becomes an ``Observation`` carrying
the slide number and the line it came from. Labeled statements ("ARR of $1.3M") are HIGH
CONFIDENCE; keyword classifications (sector, business model) are INFERRED. Lines that talk
about plans, targets or projections are skipped for financial facts, because a forecast is not
traction.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from app.extraction import taxonomy as tx
from app.extraction.normalization import parse_count, parse_money, parse_months, parse_percent
from app.ingestion.documents import DeckDocument, DeckPage
from app.models.company import Observation, SourceEvidence
from app.models.enums import ConfidenceLevel, SourceType
from app.utils.text import find_urls, first_sentence, normalize_name, split_list, truncate

HIGH = ConfidenceLevel.HIGH_CONFIDENCE
INFERRED = ConfidenceLevel.INFERRED

_M = r"(?P<money>(?:US\$|USD|CA\$|C\$|A\$|€|£|\$|EUR|GBP)\s?\d[\d,]*(?:\.\d+)?\s?(?:mm|mn|bn|[kmb]|million|billion|thousand)?(?![a-z])" \
     r"|\d[\d,]*(?:\.\d+)?\s?(?:mm|mn|bn|[kmb]|million|billion)(?![a-z])(?:\s?(?:USD|EUR|GBP))?)"
_PROJECTION = re.compile(
    r"\b(project(?:ed|ion)s?|forecast(?:ed)?|target(?:ing|ed)?|expect(?:ed|s)?|plan(?:ned|s)?|goal|"
    r"by\s+(?:end\s+of\s+)?20\d\d|20(?:2[6-9]|3\d)e?\b|outlook|pro\s*forma|potential|could|will\s+reach|"
    r"estimated\s+to)\b", re.I)

_MONEY_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "amount_raising": [
        re.compile(rf"\b(?:raising|seeking(?:\s+to\s+raise)?|round\s+size|funding\s+ask|the\s+ask|ask|"
                   rf"investment\s+sought|opening\s+a|raise\s+of|current\s+raise|we\s+are\s+raising)\b"
                   rf"\s*(?:a|an|of|:|is|-|—)?\s*(?:up\s+to\s+)?{_M}", re.I),
        re.compile(rf"{_M}\s+(?:pre[\s-]?seed|seed|series\s+[a-c])\s+(?:round|raise|financing)", re.I),
    ],
    "amount_raised": [
        re.compile(rf"\b(?:raised|funding\s+to\s+date|total\s+raised|capital\s+raised|previously\s+raised)"
                   rf"\s*(?:to\s+date)?\s*(?:of|:|over|nearly|approximately|~)?\s*{_M}", re.I),
        re.compile(rf"{_M}\s+(?:raised\s+to\s+date|raised\s+(?:from|in)\s+(?:prior|previous|pre[\s-]?seed|seed))", re.I),
    ],
    "amount_committed": [
        re.compile(rf"{_M}\s+(?:already\s+)?(?:committed|soft[\s-]?circled|secured|closed)(?:\s+(?:in|of|toward|to))?", re.I),
        re.compile(rf"\b(?:committed|soft[\s-]?circled|commitments?)\s*(?:of|:|-)?\s*{_M}", re.I),
    ],
    "valuation": [
        re.compile(rf"{_M}\s+(?:pre[\s-]?money|post[\s-]?money|valuation(?:\s+cap)?|cap)\b", re.I),
        re.compile(rf"\b(?:pre[\s-]?money|post[\s-]?money|valuation\s+cap|valuation|cap)"
                   rf"\s*(?:valuation)?\s*(?:of|:|at|-)?\s*{_M}", re.I),
    ],
    "arr": [
        re.compile(rf"{_M}\s+(?:in\s+)?(?:ARR|annual\s+recurring\s+revenue)\b", re.I),
        re.compile(rf"\b(?:ARR|annual\s+recurring\s+revenue)\s*(?:of|:|is|at|reached|-)?\s*{_M}", re.I),
    ],
    "mrr": [
        re.compile(rf"{_M}\s+(?:in\s+)?(?:MRR|monthly\s+recurring\s+revenue)\b", re.I),
        re.compile(rf"\b(?:MRR|monthly\s+recurring\s+revenue)\s*(?:of|:|is|at|-)?\s*{_M}", re.I),
    ],
    "revenue": [
        re.compile(rf"{_M}\s+(?:in\s+)?(?:(?:annual|ttm|ltm|trailing|20[12]\d)\s+)?(?:revenue|sales)\b", re.I),
        re.compile(rf"\b(?:revenue|sales)\s*(?:\(\w+\))?\s*(?:of|:|was|is|reached|totaled|-)?\s*{_M}", re.I),
    ],
    "market_size": [
        re.compile(rf"\b(?:TAM|total\s+addressable\s+market|addressable\s+market|market\s+size|market\s+opportunity)"
                   rf"\s*(?:of|:|is|-|=)?\s*{_M}", re.I),
        re.compile(rf"{_M}\s+(?:TAM|total\s+addressable\s+market|addressable\s+market|global\s+market|market)\b", re.I),
    ],
    "burn": [
        re.compile(rf"\b(?:monthly\s+)?(?:net\s+)?burn(?:\s+rate)?\s*(?:of|:|is|-)?\s*{_M}", re.I),
        re.compile(rf"{_M}\s*(?:/\s*mo(?:nth)?|per\s+month)?\s+(?:monthly\s+)?burn\b", re.I),
    ],
}

_COUNT_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "customers": [re.compile(r"(?P<n>\d[\d,]*\+?)\s+(?:paying\s+|enterprise\s+|active\s+|b2b\s+)?"
                             r"(?:customers|clients|health\s+systems|hospitals|enterprise\s+accounts|brands)\b", re.I)],
    "pilots": [re.compile(r"(?P<n>\d+)\s+(?:paid\s+|active\s+|ongoing\s+)?(?:pilots?|pocs?|proofs?\s+of\s+concept)\b", re.I)],
    "lois": [re.compile(r"(?P<n>\d+)\s+(?:signed\s+)?(?:lois?|letters?\s+of\s+intent|mous?)\b", re.I)],
    "team_size": [re.compile(r"(?P<n>\d+)\s+(?:full[\s-]time\s+)?(?:employees|ftes?|team\s+members|people\s+on\s+the\s+team)\b", re.I)],
    "users": [re.compile(r"(?P<n>\d[\d,.]*\s?[kKmM]?\+?)\s+(?:monthly\s+active\s+|active\s+|registered\s+)?users\b", re.I)],
}
_PERCENT_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "gross_margin": [re.compile(r"(?P<p>\d+(?:\.\d+)?)\s*%\s+gross\s+margins?", re.I),
                     re.compile(r"gross\s+margins?\s*(?:of|:|is|at)?\s*(?P<p>\d+(?:\.\d+)?)\s*%", re.I)],
    "revenue_growth": [re.compile(r"(?P<p>\d+(?:\.\d+)?)\s*%\s+(?:yoy|y/y|year[\s-]over[\s-]year|annual|revenue)\s+growth", re.I),
                       re.compile(r"(?:revenue\s+)?growth\s*(?:rate)?\s*(?:of|:)?\s*(?P<p>\d+(?:\.\d+)?)\s*%\s*(?:yoy|y/y|year)", re.I),
                       re.compile(r"(?P<x>\d+(?:\.\d+)?)x\s+(?:yoy|y/y|year[\s-]over[\s-]year)\s*(?:revenue\s+)?growth", re.I),
                       re.compile(r"grew\s+(?:revenue\s+)?(?P<p>\d+(?:\.\d+)?)\s*%", re.I)],
}
_RUNWAY = [re.compile(r"(?P<n>\d+(?:\.\d+)?)\s*(?:\+\s*)?months?\s+(?:of\s+)?runway", re.I),
           re.compile(r"runway\s*(?:of|:|through)?\s*(?P<n>\d+(?:\.\d+)?)\s*months", re.I)]
_HQ = re.compile(r"\b(?:headquartered|based|hq|headquarters|located)\s*(?:in|:)\s*(?P<loc>[A-Z][A-Za-z .'\-]+(?:,\s*[A-Z][A-Za-z .]+){0,2})")
_LEAD = re.compile(r"\b(?:led\s+by|lead\s+investor\s*(?:is|:)?)\s+(?P<name>[A-Z][\w&'.\-]*(?:\s+[A-Z][\w&'.\-]*){0,4})")
_BACKED = re.compile(r"\b(?:backed\s+by|investors\s+include|existing\s+investors\s*:?|our\s+investors\s*:?)\s+"
                     r"(?P<names>[A-Z][^.\n]{3,160})")
_FOUNDER_LINE = re.compile(r"^(?P<name>[A-Z][a-z]+(?:[\s-][A-Z][a-z'\-]+){1,2})\s*(?:[,|–—-]\s*|\n)\s*"
                           r"(?:Co[\s-]?Founder|Founder|CEO|Chief\s+Executive)", re.M)
_TITLE_ONLY = re.compile(r"^(?:Co[\s-]?Founder|Founder|CEO|CTO|COO|Chief\s+\w+\s+Officer)\b", re.I)
_PATENT = re.compile(r"\b(?:\d+\s+(?:issued|granted|pending|provisional|filed)?\s*patents?(?:\s+(?:pending|filed|granted|issued))?"
                     r"|patent[\s-]pending|patents?\s+(?:filed|granted|issued|pending)|exclusive\s+licen[cs]e)\b", re.I)
_DESCRIPTION_VERB = re.compile(r"\b(is|are|helps?|provides?|enables?|builds?|delivers?|offers?|develops?|"
                               r"makes?|automates?|connects?|uses?)\b", re.I)
_PRE_REVENUE = re.compile(r"\bpre[\s-]?revenue\b", re.I)
_SKIP_DOMAINS = {"linkedin.com", "docsend.com", "google.com", "youtube.com", "twitter.com", "x.com",
                 "facebook.com", "instagram.com", "crunchbase.com", "pitchbook.com", "gmail.com",
                 "calendly.com", "zoom.us", "dropbox.com", "notion.so", "medium.com", "apple.com", "fda.gov",
                 "nih.gov", "who.int", "statista.com", "gartner.com", "mckinsey.com", "cdc.gov"}
_FILENAME_NOISE = re.compile(r"\b(pitch|deck|investor|presentation|teaser|overview|final|draft|confidential|"
                             r"v\d+(?:\.\d+)*|\d{4}[-_]?\d{0,2}[-_]?\d{0,2}|q[1-4]|seed|series\s?[a-c]|copy|"
                             r"one[\s-]?pager|company|update|round)\b", re.I)


@dataclass
class TextSource:
    """A block of text with provenance (a slide, or a CRM notes cell)."""

    text: str
    source_type: SourceType
    source_file: str | None
    locator: str | None
    title: str | None = None


def _evidence(src: TextSource, line: str, method: str) -> SourceEvidence:
    return SourceEvidence(source_type=src.source_type, source_file=src.source_file, locator=src.locator,
                          method=method, excerpt=truncate(line, 160))


def _lines(text: str) -> Iterable[str]:
    for line in re.split(r"\n|(?<=[.!?])\s+(?=[A-Z])", text):
        line = line.strip()
        if line:
            yield line


def _windowed(text: str) -> Iterable[str]:
    """Lines plus adjacent-line pairs, since slides often split a label and its value."""
    lines = list(_lines(text))
    yield from lines
    for a, b in zip(lines, lines[1:], strict=False):
        if len(a) < 60 and len(b) < 60:
            yield f"{a} {b}"


def extract_from_text(src: TextSource, fx: dict[str, float], *, base_strength: ConfidenceLevel = HIGH,
                      ) -> dict[str, list[Observation]]:
    """Pattern hits for one text block. Returns field -> observations (first hit per field)."""
    out: dict[str, list[Observation]] = {}
    title = (src.title or "").lower()

    def add(field_name: str, original: str, normalized, line: str, method: str, *,
            strength: ConfidenceLevel = base_strength, unit: str | None = None, note: str | None = None) -> None:
        if field_name in out:
            return
        out[field_name] = [Observation(original=original, normalized=normalized, unit=unit, strength=strength,
                                       source=_evidence(src, line, method), note=note)]

    for line in _windowed(src.text):
        projection = bool(_PROJECTION.search(line))
        for field_name, patterns in _MONEY_PATTERNS.items():
            if field_name in out:
                continue
            if projection and field_name not in {"market_size", "amount_raising", "valuation"}:
                continue
            for pattern in patterns:
                match = pattern.search(line)
                if not match:
                    continue
                parsed = parse_money(match.group("money"), fx_to_usd=fx, strict=True, allow_negative=field_name == "burn")
                if not parsed.ok or parsed.value <= 0:
                    continue
                note = "; ".join(parsed.notes) or None
                unit = None
                if field_name == "valuation":
                    kind = re.search(r"pre[\s-]?money|post[\s-]?money|cap", match.group(0), re.I)
                    unit = kind.group(0).lower().replace(" ", "-") if kind else None
                add(field_name, match.group(0).strip(), parsed.value, line, f"deck pattern: {field_name}",
                    unit=unit, note=note)
                break
        if projection:
            continue
        for field_name, patterns in _COUNT_PATTERNS.items():
            if field_name in out:
                continue
            for pattern in patterns:
                match = pattern.search(line)
                if match:
                    parsed = parse_count(match.group("n"))
                    if parsed.ok and parsed.value > 0 and not re.search(rf"{re.escape(match.group('n'))}\s*%", line):
                        add(field_name, match.group(0).strip(), parsed.value, line, f"deck pattern: {field_name}")
                        break
        for field_name, patterns in _PERCENT_PATTERNS.items():
            if field_name in out:
                continue
            for pattern in patterns:
                match = pattern.search(line)
                if match:
                    if "x" in match.groupdict() and match.groupdict().get("x"):
                        parsed = parse_percent(f"{match.group('x')}x")
                    else:
                        parsed = parse_percent(f"{match.group('p')}%")
                    if parsed.ok:
                        add(field_name, match.group(0).strip(), parsed.value, line, f"deck pattern: {field_name}",
                            unit="%", note="; ".join(parsed.notes) or None)
                        break
        if "runway" not in out:
            for pattern in _RUNWAY:
                match = pattern.search(line)
                if match:
                    parsed = parse_months(f"{match.group('n')} months")
                    add("runway", match.group(0).strip(), parsed.value, line, "deck pattern: runway", unit="months")
                    break
        if "pre_revenue" not in out and _PRE_REVENUE.search(line):
            add("pre_revenue", "pre-revenue", True, line, "deck statement: pre-revenue")

    text = src.text
    # Stage of the current raise: exact stage words near raise language.
    for line in _lines(text):
        if re.search(r"\b(rais\w*|round|seeking|ask|financing|investment)\b", line, re.I):
            stages = tx.stages_in_text(line)
            if len(stages) == 1:
                add("stage", stages[0], stages[0], line, "deck pattern: stage near raise language")
                break
    if "stage" not in out:
        stages = tx.stages_in_text(text)
        if len(stages) == 1:
            line = next((ln for ln in _lines(text) if stages[0].lower().split()[0] in ln.lower()), stages[0])
            add("stage", stages[0], stages[0], line, "deck mention of a stage", strength=INFERRED)

    hq = _HQ.search(text)
    if hq:
        loc = tx.parse_location(hq.group("loc"))
        if loc:
            add("headquarters", hq.group("loc").strip(), loc.as_dict(), hq.group(0), "deck pattern: headquarters")
    lead = _LEAD.search(text)
    if lead and not _PROJECTION.search(lead.group(0)):
        add("lead_investor", lead.group("name").strip(), lead.group("name").strip(), lead.group(0),
            "deck pattern: led by")
    backed = _BACKED.search(text)
    if backed:
        names = [n for n in split_list(re.sub(r"\band\b", ",", backed.group("names"))) if len(n) > 2][:8]
        if names:
            add("existing_investors", backed.group("names").strip(), names, backed.group(0),
                "deck pattern: backed by", strength=INFERRED)
    founders = [m.group("name") for m in _FOUNDER_LINE.finditer(text)]
    if not founders and re.search(r"\bteam\b|\bfounders?\b|\bleadership\b", title):
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        for prev, cur in zip(lines, lines[1:], strict=False):
            if _TITLE_ONLY.match(cur) and re.fullmatch(r"[A-Z][a-z]+(?:[\s-][A-Z][a-z'\-]+){1,2}", prev):
                if re.search(r"founder|ceo", cur, re.I):
                    founders.append(prev)
    if founders:
        add("founders", ", ".join(founders), list(dict.fromkeys(founders)), founders[0],
            "deck pattern: founder titles", strength=INFERRED)
    patent = _PATENT.search(text)
    if patent:
        line = next((ln for ln in _lines(text) if patent.group(0) in ln), patent.group(0))
        add("ip", truncate(line, 120), truncate(line, 120), line, "deck pattern: patents")
    regulatory = tx.regulated_status_mentions(text)
    if regulatory:
        line = next((ln for ln in _lines(text) if any(r in ln for r in regulatory)), regulatory[0])
        add("regulatory_status", truncate(line, 140), truncate(line, 140), line, "deck pattern: regulatory terms")

    if src.source_type in {SourceType.DECK, SourceType.LLM_DECK}:
        if re.search(r"use\s+of\s+(?:funds|proceeds)", title):
            body = "; ".join(ln for ln in _lines(text) if not re.search(r"use\s+of\s+(?:funds|proceeds)", ln, re.I))
            if body:
                add("use_of_funds", truncate(body, 300), truncate(body, 300), body, "deck slide: use of funds")
        if re.search(r"\bexit\b|acquir", title):
            body = "; ".join(list(_lines(text))[1:])
            if body:
                add("exit_strategy", truncate(body, 300), truncate(body, 300), body, "deck slide: exit")
    return out


def _clean_filename(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^[0-9a-f]{12}_", "", stem)
    stem = re.sub(r"[_\-.]+", " ", stem)
    stem = _FILENAME_NOISE.sub(" ", stem)
    return " ".join(stem.split()).strip()


def deck_company_name(deck: DeckDocument) -> tuple[str, ConfidenceLevel, str]:
    """(name, confidence, basis) from the first slide title and the filename."""
    from_file = _clean_filename(deck.filename)
    first = deck.pages[0] if deck.pages else None
    candidates: list[str] = []
    if first:
        for line in first.text.split("\n")[:4]:
            line = line.strip()
            if 2 <= len(line) <= 40 and not re.search(r"\b(confidential|pitch|deck|investor|presentation|20\d\d)\b", line, re.I):
                candidates.append(line)
    for cand in candidates:
        if from_file and fuzz.token_set_ratio(normalize_name(cand), normalize_name(from_file)) >= 70:
            return cand, HIGH, "first slide title matches file name"
    if from_file:
        return from_file.title() if from_file.islower() else from_file, INFERRED, "derived from file name"
    if candidates:
        return candidates[0], INFERRED, "first line of the first slide"
    return Path(deck.filename).stem, INFERRED, "file name"


def deck_description(deck: DeckDocument) -> tuple[str, int] | None:
    for page in deck.pages[:4]:
        for line in _lines(page.text):
            words = line.split()
            if 8 <= len(words) <= 45 and _DESCRIPTION_VERB.search(line) and not _PROJECTION.search(line):
                return first_sentence(line, 240), page.number
    return None


def deck_domains(deck: DeckDocument) -> list[str]:
    pages = deck.pages[:3] + deck.pages[-3:]
    found: list[str] = []
    for page in pages:
        for domain in find_urls(page.content):
            if domain not in _SKIP_DOMAINS and not domain.endswith((".gov", ".edu")) and domain not in found:
                found.append(domain)
    return found


def extract_deck(deck: DeckDocument, fx: dict[str, float]) -> dict[str, list[Observation]]:
    """Field observations for a whole deck: first labeled hit per field, earliest slide first."""
    results: dict[str, list[Observation]] = {}
    for page in deck.pages:
        src = _page_source(deck, page)
        for field_name, observations in extract_from_text(src, fx).items():
            results.setdefault(field_name, []).extend(observations)

    def deck_obs(original: str, normalized, locator: str, method: str, strength: ConfidenceLevel,
                 excerpt: str | None = None) -> Observation:
        return Observation(original=original, normalized=normalized, strength=strength,
                           source=SourceEvidence(source_type=SourceType.DECK, source_file=deck.filename,
                                                 locator=locator, method=method, excerpt=excerpt))

    name, name_conf, basis = deck_company_name(deck)
    results["name"] = [deck_obs(name, name, "slide 1", basis, name_conf)]
    description = deck_description(deck)
    if description:
        results["description"] = [deck_obs(description[0], description[0], f"slide {description[1]}",
                                           "first descriptive sentence", HIGH, description[0])]
    domains = deck_domains(deck)
    if domains:
        results["website"] = [deck_obs(domains[0], domains[0], "opening/closing slides", "URL on slide", HIGH)]

    full = "\n".join(p.content for p in deck.pages)
    sector_match = tx.classify_sectors(full)
    if sector_match.sectors:
        terms = ", ".join(sorted({t for v in sector_match.hits.values() for t in v})[:6])
        results["sector"] = [deck_obs(", ".join(sector_match.sectors), sector_match.sectors, "whole deck",
                                      f"keyword classification ({terms})", INFERRED)]
    models = tx.classify_business_models(full)
    if models:
        results["business_model"] = [deck_obs(", ".join(models), models, "whole deck", "keyword classification", INFERRED)]
    customers = tx.classify_customer_type(full)
    if customers:
        results["customer_type"] = [deck_obs(", ".join(customers), customers, "whole deck",
                                             "keyword classification", INFERRED)]
    return results


def _page_source(deck: DeckDocument, page: DeckPage) -> TextSource:
    return TextSource(text=page.content, source_type=SourceType.DECK, source_file=deck.filename,
                      locator=f"slide {page.number}", title=page.title)
