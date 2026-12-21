"""Deterministic investment-thesis interpretation.

Each sentence (and each "but/except" clause) is read for criteria. Its wording decides the
origin of every rule it yields:

* EXPLICIT — "we only invest in", "we invest in", "must", "require", "we do not invest in"
* INFERRED — "we prefer", "typically", "tend to", "especially", "we rarely"

Inferred exclusions never become hard filters (see InvestorProfile.apply_thesis). Criteria
the thesis never mentions are listed as unknown.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.extraction import taxonomy as tx
from app.extraction.normalization import parse_money
from app.models.enums import CriterionOrigin, LeadPreference, Tolerance
from app.models.investor import ThesisInterpretation, ThesisRule
from app.utils.text import STOPWORDS, keywords, truncate

EXPLICIT = CriterionOrigin.EXPLICIT
INFERRED = CriterionOrigin.INFERRED

_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")
_CLAUSES = re.compile(r"\b(?:but|except(?:\s+for)?|excluding|other\s+than|however|while\s+we\s+avoid)\b", re.I)
_NEG_EXPLICIT = re.compile(
    r"\b(?:do\s+not|don't|does\s+not|never|will\s+not|won't|cannot|can't)\s+(?:invest|back|fund|consider|do|look\s+at)"
    r"|\bexclud\w*|\bnot\s+(?:interested|a\s+fit|in\s+scope)|\bno\s+(?=[a-z])|\boutside\s+(?:our|the)\s+mandate"
    r"|\bexcept(?:\s+for)?\b|\bother\s+than\b|\bnot\b", re.I)
_NEG_INFERRED = re.compile(r"\b(?:rarely|generally\s+avoid|tend\s+to\s+avoid|less\s+interested|typically\s+(?:do\s+not|don't|avoid)"
                           r"|usually\s+(?:not|avoid)|shy\s+away|avoid|cautious\s+(?:about|with)|wary\s+of)\b", re.I)
_EXPLICIT_CUE = re.compile(r"\b(?:only|exclusively|must|required?|requirement|mandate|minimum|at\s+least|"
                           r"we\s+(?:invest|back|fund|write|lead|target|focus)|our\s+(?:focus|mandate)|"
                           r"strictly|always|need\s+to)\b", re.I)
_INFERRED_CUE = re.compile(r"\b(?:prefer\w*|typically|often|tend\s+to|favou?r\w*|ideally|especially|particularly|"
                           r"may|open\s+to|interested\s+in|like\s+to\s+see|usually|generally|lean|opportunistic\w*|"
                           r"sweet\s+spot|primarily|mostly)\b", re.I)
_M = r"(?:US\$|USD|\$|€|£)?\s?\d[\d,]*(?:\.\d+)?\s?(?:mm|mn|bn|[kmb]|million|billion|thousand)?(?![a-z%])"
_RANGE = re.compile(rf"(?P<low>{_M})\s*(?:-|–|—|to|and|through)\s*(?P<high>{_M})", re.I)
_UP_TO = re.compile(rf"\b(?:up\s+to|as\s+much\s+as|maximum\s+(?:of\s+)?|max\.?\s+|no\s+more\s+than)\s*(?P<v>{_M})", re.I)
_AT_LEAST = re.compile(rf"\b(?:at\s+least|minimum\s+(?:of\s+)?|min\.?\s+|more\s+than|over|above|north\s+of)\s*(?P<v>{_M})", re.I)
_PLUS = re.compile(rf"(?P<v>{_M})\s*\+")
_CHECK_WORDS = re.compile(r"\b(?:checks?|tickets?|cheques?|write|allocations?|commit(?:ment)?s?|invest(?:ing|ment)?\s+(?:of|between)|per\s+company|initial\s+investment)\b", re.I)
_ROUND_WORDS = re.compile(r"\b(?:rounds?|raises?|raising|financings?|round\s+sizes?)\b", re.I)
_REVENUE_WORDS = re.compile(r"\b(?:revenue|arr|mrr|sales)\b", re.I)
_MARKET_WORDS = re.compile(r"\b(?:tam|market(?:s)?\s+(?:size|opportunit\w+|larger|of)|addressable|billion[\s-]dollar\s+markets?)\b", re.I)
_TRACTION = re.compile(r"\b(?:post[\s-]?revenue|revenue[\s-]generating|commercial\s+traction|paying\s+customers|"
                       r"proven\s+traction|product[\s-]market\s+fit|customer\s+traction|traction\s+(?:is\s+)?required|"
                       r"generating\s+revenue|early\s+revenue)\b", re.I)
_PRE_REVENUE_OK = re.compile(r"\bpre[\s-]?revenue\b", re.I)
_PCT = r"\d+(?:\.\d+)?"
_OWNERSHIP = re.compile(
    rf"(?P<p>{_PCT})\s*%?\s*(?:(?:-|–|—|to)\s*{_PCT}\s*)?%\s*(?:\w+\s+){{0,3}}ownership"
    rf"|ownership\s+(?:of|target\s+of|target|between)?\s*(?P<q>{_PCT})\s*%?(?:\s*(?:-|–|—|to|and)\s*{_PCT}\s*%)?", re.I)
_RESERVE = re.compile(r"(?P<p>\d+(?:\.\d+)?)\s*%\s*(?:\w+\s+){0,3}(?:reserve|follow[\s-]on)", re.I)
_HORIZON = re.compile(r"(?P<a>\d+)\s*(?:-|–|to)?\s*(?P<b>\d+)?\s*[\s-]years?\s*(?:\w+\s+){0,3}(?:horizon|hold|exit|liquidity)|"
                      r"(?:horizon|hold(?:ing)?\s+period)\s*(?:of)?\s*(?P<c>\d+)\s*(?:-|–|to)?\s*(?P<d>\d+)?\s*years?", re.I)
_LEAD = re.compile(r"\b(?:we\s+(?:typically\s+|prefer\s+to\s+|like\s+to\s+|always\s+)?lead|lead\s+investor\s+role|"
                   r"take\s+the\s+lead|as\s+lead|lead(?:ing)?\s+(?:pre[\s-]?seed\s+|seed\s+|series\s+\w\s+)?rounds?)\b", re.I)
_FOLLOW = re.compile(r"\b(?:follow(?:-on)?\s+investors?|we\s+follow|co[\s-]?invest\w*|alongside\s+(?:a|an|the)\s+lead|"
                     r"do\s+not\s+lead|don't\s+lead|not\s+lead|syndicate\s+partner)\b", re.I)
_CO_LEAD = re.compile(r"\bco[\s-]?lead\w*", re.I)
_CAPITAL_LIGHT = re.compile(r"\b(?:capital[\s-](?:light|efficient)|asset[\s-]light)\b", re.I)
_CAPITAL_HEAVY = re.compile(r"\bcapital[\s-]intensive\b|\bheavy\s+capex\b", re.I)
_REGULATORY = re.compile(r"\b(?:regulat\w+|fda|clinical\s+trials?|approval\s+risk)\b", re.I)
_STRATEGIC = re.compile(r"\b(?:strategic|synerg\w+|portfolio\s+compan\w+|our\s+(?:business|operations|customers)|"
                        r"corporate\s+parent|commercial\s+partnership)\b", re.I)
_STAGE_RANGE = re.compile(r"(pre[\s-]?seed|seed|series\s*[a-c]|growth)\s*(?:-|–|—|to|through|thru|and)\s*"
                          r"(pre[\s-]?seed|seed|series\s*[a-c]|growth)", re.I)
_GENERIC_THEME_WORDS = set("""
company companies startups founders founder team teams market markets business businesses capital fund funds
revenue revenues round rounds check checks stage stages series seed investor investors invest investing
investment investments million billion year years ownership mandate thesis focus portfolio product products
technology technologies customers customer growth early late strong great good best world region regions
united states america north europe typically generally prefer preference include including particularly
especially looking back backing opportunities opportunity strategic value values time horizon return returns
least most venture ventures partners partner group holdings fund funds firm annual recurring target targets
range between about around roughly approximately within based
""".split())


_CRITERIA_WORDS = re.compile(
    r"^(?:through|alongside|commercial|traction|avoid\w*|state[sd]?|target\w*|typical\w*|generally|prefer\w*|"
    r"requir\w*|minimum|maximum|between|within|across|write|writes|writing|round\w*|raise\w*|raising|"
    r"series?|serie|seed|stage\w*|sweet|spot|heavily|strong\w*|check\w*|ticket\w*|ownership|reserve\w*|follow\w*|co-invest\w*|lead\w*|"
    r"horizon|exit\w*|liquidity|million|billion|thousand|dollar\w*|revenue\w*|paying|customer\w*|"
    r"geograph\w*|region\w*|country|countries|based|headquarter\w*|america\w*|canada|europe\w*|"
    r"b2b|b2c|b2g|capital|intensive|regulat\w*|primarily|mostly|especially|particularly|ideally|usually|"
    r"interested|focus\w*|backing|partner\w*|early|later|growth|scale|scaling|value|company|"
    r"businesse?|sector\w*|industr\w*|market\w*|opportunit\w*)$", re.I)


def _is_criteria_word(word: str) -> bool:
    return bool(_CRITERIA_WORDS.match(word)) or word.lower() in {s.lower() for s in tx.US_STATES.values()}


_FIRM_AVOID = re.compile(r"\b(?:we|fund|firm)\s+(?:will\s+|always\s+|strictly\s+)?avoid\b", re.I)
_HEDGE = re.compile(r"\b(?:generally|typically|usually|tend\s+to|often|mostly|prefer\s+to|try\s+to|rarely|may|"
                    r"cautious|wary|shy\s+away|less\s+interested)\b", re.I)


def _origin(clause: str, *, negative: bool) -> CriterionOrigin:
    if negative:
        if re.search(r"\b(?:do\s+not|never|exclud)", clause, re.I):
            return EXPLICIT
        if _FIRM_AVOID.search(clause) and not _HEDGE.search(clause):
            return EXPLICIT  # "We avoid crypto, gambling" is a stated policy, not a soft preference
        return INFERRED if _NEG_INFERRED.search(clause) else EXPLICIT
    if _INFERRED_CUE.search(clause):
        return INFERRED
    return EXPLICIT if _EXPLICIT_CUE.search(clause) else INFERRED


def _money(text: str) -> float | None:
    parsed = parse_money(text, strict=False)
    return float(parsed.value) if parsed.ok and parsed.value and parsed.value >= 1000 else None


def _amount_spans(clause: str) -> list[tuple[float | None, float | None, int]]:
    """Every amount range / bound in a clause as (low, high, start offset)."""
    spans: list[tuple[float | None, float | None, int]] = []
    taken: list[tuple[int, int]] = []

    def free(match: re.Match[str]) -> bool:
        return all(match.end() <= a or match.start() >= b for a, b in taken)

    for match in _RANGE.finditer(clause):
        low_text, high_text = match.group("low"), match.group("high")
        suffix = re.search(r"(mm|mn|bn|[kmb]|million|billion)\s*$", high_text.strip(), re.I)
        if suffix and not re.search(r"[kmb]|million|billion|thousand", low_text, re.I):
            low_text = low_text.strip() + suffix.group(1)
        low, high = _money(low_text), _money(high_text)
        if low and high:
            spans.append((min(low, high), max(low, high), match.start()))
            taken.append((match.start(), match.end()))
    for pattern, is_upper in ((_UP_TO, True), (_AT_LEAST, False), (_PLUS, False)):
        for match in pattern.finditer(clause):
            value = _money(match.group("v"))
            if value and free(match):
                spans.append((None, value, match.start()) if is_upper else (value, None, match.start()))
                taken.append((match.start(), match.end()))
    return sorted(spans, key=lambda s: s[2])


def _nearest_topic(clause: str, position: int) -> str | None:
    """Which quantity an amount refers to: the closest topic word, preferring one that precedes it."""
    best: tuple[str | None, float] = (None, float("inf"))
    for topic, pattern in (("check", _CHECK_WORDS), ("round", _ROUND_WORDS), ("revenue", _REVENUE_WORDS),
                           ("market", _MARKET_WORDS)):
        for match in pattern.finditer(clause):
            gap = position - match.end()
            distance = gap if gap >= 0 else abs(match.start() - position) * 1.5 + 5
            if distance < best[1]:
                best = (topic, distance)
    return best[0]


def _stage_list(clause: str) -> list[str]:
    match = _STAGE_RANGE.search(clause)
    if match:
        a, _ = tx.parse_stage(match.group(1))
        b, _ = tx.parse_stage(match.group(2))
        if a and b:
            lo, hi = sorted((tx.STAGE_ORDER[a], tx.STAGE_ORDER[b]))
            return tx.STAGES[lo:hi + 1]
    return tx.stages_in_text(clause)


_GEO_TERMS: list[str] = sorted(
    {*(k for k in tx._REGION_ALIASES if len(k) > 2), *tx.US_SUBREGIONS, *(c.lower() for c in tx.COUNTRIES),
     *(a for _c, (_r, aliases, _ci) in tx.COUNTRIES.items() for a in aliases if len(a) > 3),
     *(s.lower() for s in tx.US_STATES.values()), "us-based", "u.s.", "usa", "us"},
    key=len, reverse=True,
)


def _geographies(clause: str) -> list[str]:
    found: list[str] = []
    low = clause.lower()
    consumed = low
    for term in _GEO_TERMS:
        if term == "us":
            if re.search(r"(?<![A-Za-z])U\.?S\.?(?![A-Za-z])", clause):
                label = "United States"
            else:
                continue
        elif re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", consumed):
            label = term.removesuffix("-based")
            consumed = re.sub(rf"(?<![a-z]){re.escape(term)}(?![a-z])", " ", consumed)
        else:
            continue
        focus = tx.parse_geo_focus("United States" if label in {"us", "u.s.", "usa"} else label)
        if focus:
            canonical = focus.value if focus.kind in {"country", "region", "global"} else focus.label.title()
            if focus.kind == "state":
                canonical = tx.US_STATES.get(focus.value, focus.label)
            if canonical not in found:
                found.append(canonical)
    if re.search(r"\b(?:global(?:ly)?|worldwide|anywhere)\b", low):
        found.append("Global")
    return found


_FIRM_SUFFIX = (r"(?:Ventures?|Capital|Partners|Fund|Investments?|Holdings|Group|Angels?|VC|Equity|"
                r"Growth|Labs|Management|Advisors|Network)")
_INVESTOR_NAME = re.compile(
    rf"\b((?:[A-Z][\w&'.-]*\s+){{0,4}}{_FIRM_SUFFIX}(?:\s+(?:[IVX]+|Fund\s+[IVX\d]+))?)\b")


def investor_name_in(text: str) -> str | None:
    """The firm the thesis is written for ("Acme Ventures invests in…"), if it names one."""
    for match in _INVESTOR_NAME.finditer(text[:600]):
        name = match.group(1).strip()
        words = name.split()
        while words and words[0].lower() in {"the", "at", "we", "our", "and", "a", "an"}:
            words = words[1:]
        if len(words) >= 2:  # a suffix alone ("Capital") is not a name
            return " ".join(words)
    return None


def interpret_thesis(text: str | None) -> ThesisInterpretation:
    result = ThesisInterpretation(method="rules")
    if not text or not text.strip():
        result.unknown_criteria = ["all criteria (no thesis provided)"]
        return result
    result.investor_name = investor_name_in(text)
    name_words = {w.lower() for w in (result.investor_name or "").split()}
    rules: list[ThesisRule] = []
    seen: set[tuple[str, str, bool]] = set()

    def add(field: str, value: Any, origin: CriterionOrigin, evidence: str, exclusion: bool = False) -> None:
        key = (field, repr(value), exclusion)
        if key in seen:
            return
        seen.add(key)
        rules.append(ThesisRule(field=field, value=value, origin=origin, evidence=truncate(evidence, 200),
                                as_exclusion=exclusion))

    positive_text: list[str] = []
    negative_words: set[str] = set()
    for sentence in (s.strip() for s in _SENTENCES.split(text) if s.strip()):
        parts = _CLAUSES.split(sentence)
        connectors = _CLAUSES.findall(sentence)
        for index, clause in enumerate(parts):
            clause = clause.strip(" ,;")
            if not clause:
                continue
            joined = f"{connectors[index - 1]} {clause}" if index > 0 else clause
            negative = bool(_NEG_EXPLICIT.search(joined) or _NEG_INFERRED.search(joined))
            if index == 0 and negative and not re.search(r"\b(?:not|no|never|avoid|exclud|rarely)\b", clause, re.I):
                negative = False
            origin = _origin(joined if index else sentence, negative=negative)

            sectors = tx.classify_sectors(clause, max_sectors=6).sectors
            models = tx.classify_business_models(clause)
            if negative:
                negative_words |= keywords(clause)
            else:
                positive_text.append(clause)
            if negative:
                if sectors:
                    add("excluded_sectors", sectors, origin, sentence, exclusion=True)
                if models:
                    add("excluded_business_models", models, origin, sentence, exclusion=True)
                if re.search(r"\bb2c\b|\bconsumer", clause, re.I) and "Consumer" not in " ".join(sectors):
                    add("customer_type_preference", ["B2B"], origin, sentence)
                if re.search(r"\bhardware\b", clause, re.I):
                    add("product_type_preference", ["Software"], origin, sentence)
                if _CAPITAL_HEAVY.search(clause):
                    add("capital_intensity_tolerance", Tolerance.LOW, origin, sentence)
                if _REGULATORY.search(clause):
                    add("regulatory_tolerance", Tolerance.LOW, origin, sentence)
                if _PRE_REVENUE_OK.search(clause):
                    add("traction_required", True, origin, sentence)
                if _FOLLOW.search(clause) and re.search(r"\blead", clause, re.I):
                    add("lead_preference", LeadPreference.FOLLOW, origin, sentence)
                continue

            if sectors:
                add("preferred_sectors", sectors, origin, sentence)
            if models:
                add("business_models", models, origin, sentence)
            stages = _stage_list(clause)
            if stages:
                add("preferred_stages", stages, origin, sentence)
            geos = _geographies(clause)
            if geos:
                add("geographic_focus", geos, origin, sentence)
            customer = tx.classify_customer_type(clause) if re.search(r"\bb2[bcg]|enterprise|consumer", clause, re.I) else []
            if customer:
                add("customer_type_preference", customer, origin if re.search(r"\bb2[bcg]\b", clause, re.I) else INFERRED,
                    sentence)
            if re.search(r"\bsoftware\b|\bsaas\b", clause, re.I) and not re.search(r"hardware", clause, re.I):
                add("product_type_preference", ["Software"], INFERRED if not re.search(r"\bonly\b", clause, re.I)
                    else EXPLICIT, sentence)
            elif re.search(r"\bhardware\b", clause, re.I) and not re.search(r"software", clause, re.I):
                add("product_type_preference", ["Hardware"], origin, sentence)

            # A plainly stated amount or percentage is explicit unless the wording hedges it, so
            # "Checks of $250K–$1M" and "rounds of $1M–$5M" get the same origin.
            num_origin = INFERRED if _INFERRED_CUE.search(clause) else EXPLICIT
            for low, high, position in _amount_spans(clause):
                origin_amt = num_origin
                topic = _nearest_topic(clause, position)
                if topic == "check":
                    if low is not None:
                        add("min_check", low, origin_amt, sentence)
                    if high is not None:
                        add("max_check", high, origin_amt, sentence)
                elif topic == "round":
                    if low is not None:
                        add("min_raise", low, origin_amt, sentence)
                    if high is not None:
                        add("max_raise", high, origin_amt, sentence)
                elif topic == "revenue" and low is not None:
                    add("min_revenue", low, origin_amt, sentence)
                    add("traction_required", True, origin_amt, sentence)
                elif topic == "market" and low is not None:
                    add("min_market_size", low, origin_amt, sentence)
            if re.search(r"billion[\s-]dollar\s+(?:markets?|opportunit)", clause, re.I):
                add("min_market_size", 1e9, INFERRED if not _EXPLICIT_CUE.search(clause) else origin, sentence)
            if _TRACTION.search(clause):
                add("traction_required", True, origin, sentence)
            ownership = _OWNERSHIP.search(clause)
            if ownership:
                add("min_ownership_pct", float(ownership.group("p") or ownership.group("q")), num_origin, sentence)
            reserve = _RESERVE.search(clause)
            if reserve:
                add("follow_on_reserve_pct", float(reserve.group("p")), num_origin, sentence)
            horizon = _HORIZON.search(clause)
            if horizon:
                values = [int(v) for v in horizon.groups() if v]
                add("time_horizon_years", float(max(values)), origin, sentence)
            if _CO_LEAD.search(clause) or re.search(r"\blead\s+or\s+follow|\bfollow\s+or\s+lead", clause, re.I):
                add("lead_preference", LeadPreference.EITHER, origin, sentence)
            elif _FOLLOW.search(clause):
                add("lead_preference", LeadPreference.FOLLOW, origin, sentence)
            elif _LEAD.search(clause):
                add("lead_preference", LeadPreference.LEAD, origin, sentence)
            if _CAPITAL_LIGHT.search(clause):
                add("capital_intensity_tolerance", Tolerance.LOW, INFERRED, sentence)
            if re.search(r"\bcomfortable\s+with\s+regulat|\bregulated\s+(?:markets|industries)\b", clause, re.I):
                add("regulatory_tolerance", Tolerance.HIGH, INFERRED, sentence)
            if _STRATEGIC.search(clause):
                terms = [w for w in re.findall(r"[a-z][a-z0-9\-]{4,}", clause.lower())
                         if w not in _GENERIC_THEME_WORDS and w not in STOPWORDS and not _is_criteria_word(w)
                         and not _STRATEGIC.fullmatch(w)][:4]
                if terms:
                    add("strategic_priorities", terms, INFERRED, sentence)

    # Collapse duplicate list rules by field+origin+exclusion.
    merged: dict[tuple[str, CriterionOrigin, bool], ThesisRule] = {}
    ordered: list[ThesisRule] = []
    for rule in rules:
        if isinstance(rule.value, list):
            key = (rule.field, rule.origin, rule.as_exclusion)
            if key in merged:
                existing = merged[key]
                existing.value = list(dict.fromkeys([*existing.value, *rule.value]))
                continue
            merged[key] = rule
        ordered.append(rule)
    # An explicit value supersedes an inferred duplicate.
    explicit_values = {(r.field, repr(v)) for r in ordered if r.origin == EXPLICIT
                       for v in (r.value if isinstance(r.value, list) else [r.value])}
    final: list[ThesisRule] = []
    for rule in ordered:
        if rule.origin == INFERRED:
            if isinstance(rule.value, list):
                rule.value = [v for v in rule.value if (rule.field, repr(v)) not in explicit_values]
                if not rule.value:
                    continue
            elif (rule.field, repr(rule.value)) in explicit_values or any(
                    r.field == rule.field and r.origin == EXPLICIT and not isinstance(r.value, list) for r in ordered):
                continue
        final.append(rule)
    result.rules = final

    themes: list[str] = []
    for rule in final:
        if rule.field in {"preferred_sectors", "preferred_subsectors", "business_models"} and not rule.as_exclusion:
            themes.extend(rule.value)
    theme_keys = {k for t in themes for k in keywords(t)}
    counts: Counter[str] = Counter()
    theme_text = re.sub(r"\b(?:at\s+(?:least|most)|no\s+less\s+than|no\s+more\s+than)\b", " ",
                        " ".join(positive_text).lower())
    for raw in re.findall(r"[a-z][a-z0-9\-]{4,}", theme_text):
        if raw in _GENERIC_THEME_WORDS or raw in STOPWORDS or _is_criteria_word(raw) or raw in name_words:
            continue
        key = next(iter(keywords(raw)), None)
        if key and key not in negative_words and key not in theme_keys:
            counts[raw] += 1
    themes.extend(w for w, _n in counts.most_common(8))
    result.themes = list(dict.fromkeys(themes))[:16]

    covered = {r.field for r in final}
    labels = {
        "preferred_sectors": "sector focus", "preferred_stages": "stage", "geographic_focus": "geography",
        "min_check": "check size", "min_raise": "round size", "traction_required": "traction requirement",
        "min_revenue": "revenue minimum", "lead_preference": "lead/follow preference",
        "customer_type_preference": "B2B/B2C preference", "min_market_size": "market size minimum",
        "min_ownership_pct": "ownership target", "regulatory_tolerance": "regulatory tolerance",
        "capital_intensity_tolerance": "capital intensity tolerance",
    }
    pairs = {"min_check": {"min_check", "max_check"}, "min_raise": {"min_raise", "max_raise"}}
    result.unknown_criteria = [label for name, label in labels.items() if not (pairs.get(name, {name}) & covered)]
    if any(r.as_exclusion and r.origin == INFERRED for r in final):
        result.warnings.append("Some exclusions were inferred from soft language; they lower scores but are not "
                               "hard filters unless you confirm them.")
    return result
