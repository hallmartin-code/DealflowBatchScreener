"""Claude integration: deck extraction and thesis interpretation (company classification and report
narratives live in ``app/services/llm_analysis.py``).

Off by default. It runs only when ``DBS_LLM_ENABLED=true``, an ``ANTHROPIC_API_KEY`` is set, and the
user consents for the run (deck content leaves the machine). The model never produces scores,
thresholds, rankings or financial calculations — those stay in Python. Every response is
structured JSON validated with Pydantic, and each extracted value must be grounded:

* the cited slide must exist,
* the quoted evidence must overlap the slide text (≥ 60% of its words),
* numbers in the value must appear in the quote.

Ungrounded values are discarded; grounded values are labeled as model-extracted in the audit.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.config import Settings
from app.errors import LLMUnavailableError
from app.extraction import taxonomy as tx
from app.extraction.normalization import money_mentions, parse_count, parse_money, parse_months, parse_percent
from app.ingestion.documents import DeckDocument
from app.models.company import Observation, SourceEvidence
from app.models.enums import ConfidenceLevel, CriterionOrigin, LeadPreference, SourceType, Tolerance
from app.models.investor import InvestmentCriteria, ThesisInterpretation, ThesisRule
from app.utils.logging import get_logger
from app.utils.text import truncate

LOGGER = get_logger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-06-01"
FALLBACK_MODELS = [{"model": "claude-opus-4-8"}]
MAX_TOKENS = 16000
MAX_DECK_CHARS = 150_000
GROUNDING_THRESHOLD = 0.6

EXTRACTION_KINDS: dict[str, str] = {
    "amount_raising": "money", "amount_raised": "money", "amount_committed": "money", "valuation": "money",
    "revenue": "money", "arr": "money", "mrr": "money", "market_size": "money", "burn": "money",
    "revenue_growth": "percent", "gross_margin": "percent", "customers": "count", "pilots": "count",
    "lois": "count", "team_size": "count", "runway": "months", "stage": "stage", "headquarters": "location",
    "lead_investor": "text", "description": "text", "ip": "text", "regulatory_status": "text",
    "website": "text", "founders": "list", "existing_investors": "list", "business_model": "business_models",
    "customer_type": "customer_types", "sector": "sector",
}

EXTRACTION_SYSTEM = """You extract facts from a startup pitch deck for an investor's batch-screening tool.

Report only what the deck states. For each fact return the field name, the value as written, the slide number, and a short verbatim quote (under 30 words) copied from that slide. Omit any field the deck does not state; missing information is handled downstream and is always better than an estimate. Do not use outside knowledge.

A projection, target or plan is not a fact about the present: "revenue", "arr", "customers" and similar fields mean what has already been achieved. "amount_raising" is the size of the round being raised now; "amount_raised" is capital raised before it; "amount_committed" is money already committed to the current round. For "sector", use only these labels: {sectors}. For "stage", use one of: {stages}."""


class ExtractedFact(BaseModel):
    field: str
    value: str
    slide: int
    quote: str


class ExtractionResponse(BaseModel):
    facts: list[ExtractedFact] = Field(default_factory=list)


class LLMThesisRule(BaseModel):
    field: str
    value: Any
    origin: Literal["EXPLICIT", "INFERRED"]
    evidence: str


class LLMThesisResponse(BaseModel):
    rules: list[LLMThesisRule] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)
    unknown_criteria: list[str] = Field(default_factory=list)


THESIS_SYSTEM = """You convert an investor's written thesis into structured screening rules.

For each criterion the text supports, return the criterion field, its value, the sentence it came from, and an origin:
- EXPLICIT when the investor states it as a rule ("we only invest in", "we invest in", "must", "we do not invest in").
- INFERRED when it is a preference or tendency ("we prefer", "typically", "especially", "we rarely").
Never upgrade a preference to EXPLICIT. List the criteria the thesis does not address in unknown_criteria. Themes are short phrases (1-3 words) naming what the investor looks for.

Allowed fields and value formats:
- preferred_sectors, excluded_sectors: list drawn from {sectors}
- preferred_stages: list drawn from {stages}
- geographic_focus: list of countries, US states or regions (North America, Europe, Latin America, Asia-Pacific, Middle East & Africa, Global)
- min_check, max_check, min_raise, max_raise, min_revenue, min_market_size: number in USD
- traction_required: true
- customer_type_preference: list drawn from B2B, B2C, B2G
- product_type_preference: list drawn from Software, Hardware, Hybrid
- business_models, excluded_business_models: list drawn from {models}
- lead_preference: Lead, Follow or Either
- regulatory_tolerance, capital_intensity_tolerance: None, Low, Medium or High
- min_ownership_pct, follow_on_reserve_pct: number (percent)
- time_horizon_years: number
- strategic_priorities: list of short phrases"""


def _schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema acceptable to structured outputs (no free-form objects)."""
    schema = model.model_json_schema()

    def fix(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                node.setdefault("additionalProperties", False)
                if "properties" in node:
                    node["required"] = list(node["properties"])
            node.pop("default", None)
            node.pop("title", None)
            for value in node.values():
                fix(value)
        elif isinstance(node, list):
            for value in node:
                fix(value)

    fix(schema)
    return schema


def _thesis_schema() -> dict[str, Any]:
    value_any = {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"},
                           {"type": "array", "items": {"type": "string"}}]}
    return {
        "type": "object", "additionalProperties": False, "required": ["rules", "themes", "unknown_criteria"],
        "properties": {
            "rules": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["field", "value", "origin", "evidence"],
                "properties": {"field": {"type": "string"}, "value": value_any,
                               "origin": {"type": "string", "enum": ["EXPLICIT", "INFERRED"]},
                               "evidence": {"type": "string"}}}},
            "themes": {"type": "array", "items": {"type": "string"}},
            "unknown_criteria": {"type": "array", "items": {"type": "string"}},
        },
    }


class ClaudeClient:
    def __init__(self, settings: Settings) -> None:
        if not settings.llm_available:
            raise LLMUnavailableError("Model extraction is disabled. Set DBS_LLM_ENABLED=true and ANTHROPIC_API_KEY.")
        try:
            import anthropic
        except ImportError as exc:
            raise LLMUnavailableError("The 'anthropic' package is not installed.") from exc
        self._anthropic = anthropic
        self.model = settings.llm_model
        self.settings = settings
        self.client = anthropic.Anthropic(api_key=settings.anthropic_api_key.get_secret_value(),
                                          timeout=300.0, max_retries=3)

    def structured(self, system: str, user: str, schema: dict[str, Any], *, effort: str = "medium") -> dict[str, Any]:
        """One structured-output request. The system prompt is stable, so it is cached across calls."""
        anthropic = self._anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_config={"format": {"type": "json_schema", "schema": schema}, "effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks=FALLBACK_MODELS,
            )
        except anthropic.RateLimitError as exc:
            raise LLMUnavailableError("Model rate limit reached; try again shortly.") from exc
        except anthropic.APIStatusError as exc:
            raise LLMUnavailableError(f"Model request failed (HTTP {exc.status_code}).") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError("Could not reach the model API.") from exc
        if response.stop_reason == "refusal":
            raise LLMUnavailableError("The model declined this request.")
        if response.stop_reason == "max_tokens":
            raise LLMUnavailableError("The model response was truncated.")
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMUnavailableError("The model returned invalid JSON.") from exc


_TOKEN = re.compile(r"[a-z0-9]+")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def overlap_ratio(quote: str, text: str) -> float:
    quote_tokens = set(_TOKEN.findall(quote.lower()))
    if not quote_tokens:
        return 0.0
    return len(quote_tokens & set(_TOKEN.findall(text.lower()))) / len(quote_tokens)


def value_grounded(value: str, quote: str, kind: str, fx: dict[str, float]) -> bool:
    if kind == "money":
        parsed = parse_money(value, fx_to_usd=fx)
        if not parsed.ok:
            return False
        return any(abs(m - parsed.value) <= 0.02 * parsed.value for _t, m in money_mentions(quote, fx)) or \
            bool(set(_NUMBER.findall(value.replace(",", ""))) & set(_NUMBER.findall(quote.replace(",", ""))))
    numbers = set(_NUMBER.findall(value.replace(",", "")))
    return not numbers or bool(numbers & set(_NUMBER.findall(quote.replace(",", ""))))


def _normalize(kind: str, value: str, fx: dict[str, float]) -> Any:
    if kind == "money":
        return parse_money(value, fx_to_usd=fx).value
    if kind == "percent":
        return parse_percent(value).value
    if kind == "count":
        return parse_count(value).value
    if kind == "months":
        return parse_months(value).value
    if kind == "stage":
        return tx.parse_stage(value)[0]
    if kind == "location":
        loc = tx.parse_location(value)
        return loc.as_dict() if loc else None
    if kind == "list":
        return [v.strip() for v in re.split(r"[;,]", value) if v.strip()]
    if kind == "sector":
        names = [v.strip() for v in re.split(r"[;,]", value)]
        return [n for n in names if n in tx.SECTOR_BY_NAME] or None
    if kind == "customer_types":
        return tx.classify_customer_type(value) or None
    if kind == "business_models":
        return tx.classify_business_models(value) or None
    if value and kind == "text":
        return value.strip()
    return None


def extract_deck_fields(deck: DeckDocument, client: ClaudeClient, fx: dict[str, float]) -> dict[str, list[Observation]]:
    text = deck.full_text
    if len(text) > MAX_DECK_CHARS:
        raise LLMUnavailableError(f"{deck.filename} is too long for model extraction ({len(text):,} characters).")
    if not text.strip():
        return {}
    system = EXTRACTION_SYSTEM.format(sectors=", ".join(tx.SECTOR_BY_NAME), stages=", ".join(tx.STAGES))
    schema = _schema(ExtractionResponse)
    schema["properties"]["facts"]["items"] = {
        "type": "object", "additionalProperties": False, "required": ["field", "value", "slide", "quote"],
        "properties": {"field": {"type": "string", "enum": list(EXTRACTION_KINDS)}, "value": {"type": "string"},
                       "slide": {"type": "integer"}, "quote": {"type": "string"}},
    }
    schema.pop("$defs", None)
    data = client.structured(system, f"Deck file: {deck.filename}\n\n{text}", schema, effort="medium")
    try:
        response = ExtractionResponse.model_validate(data)
    except ValidationError as exc:
        raise LLMUnavailableError("The model response did not match the extraction schema.") from exc
    pages = {p.number: p.content for p in deck.pages}
    out: dict[str, list[Observation]] = {}
    for fact in response.facts:
        kind = EXTRACTION_KINDS.get(fact.field)
        page_text = pages.get(fact.slide)
        if kind is None or page_text is None:
            continue
        if overlap_ratio(fact.quote, page_text) < GROUNDING_THRESHOLD:
            continue
        if not value_grounded(fact.value, fact.quote, kind, fx):
            continue
        normalized = _normalize(kind, fact.value, fx)
        if normalized in (None, [], ""):
            continue
        if kind == "text" and fact.field == "website":
            from app.utils.text import extract_domain

            normalized = extract_domain(fact.value)
            if not normalized:
                continue
        classification = kind in {"sector", "customer_types", "business_models"}
        strength = ConfidenceLevel.INFERRED if classification else ConfidenceLevel.HIGH_CONFIDENCE
        out.setdefault(fact.field, []).append(Observation(
            original=fact.value, normalized=normalized, strength=strength,
            source=SourceEvidence(source_type=SourceType.LLM_DECK, source_file=deck.filename,
                                  locator=f"slide {fact.slide}", method=f"model extraction ({client.model}), "
                                                                        "quote verified against slide text",
                                  excerpt=truncate(fact.quote, 160))))
    LOGGER.info("Model extraction for a deck kept %d grounded facts", sum(len(v) for v in out.values()))
    return out


_LIST_FIELDS = {"preferred_sectors", "excluded_sectors", "preferred_stages", "geographic_focus",
                "customer_type_preference", "product_type_preference", "business_models",
                "excluded_business_models", "strategic_priorities"}


def _coerce_rule(rule: LLMThesisRule) -> ThesisRule | None:
    name = rule.field
    if name not in InvestmentCriteria.model_fields or name in {"origins", "hard_filters", "key_terms",
                                                               "inferred_exclusions"}:
        return None
    value = rule.value
    if name in _LIST_FIELDS:
        items = value if isinstance(value, list) else [value]
        items = [str(v) for v in items]
        if name in {"preferred_sectors", "excluded_sectors"}:
            items = [v for v in items if v in tx.SECTOR_BY_NAME]
        elif name == "preferred_stages":
            items = [v for v in items if v in tx.STAGE_ORDER]
        elif name == "customer_type_preference":
            items = [v for v in items if v in {"B2B", "B2C", "B2G"}]
        elif name == "product_type_preference":
            items = [v for v in items if v in {"Software", "Hardware", "Hybrid"}]
        elif name in {"business_models", "excluded_business_models"}:
            items = [v for v in items if v in tx.BUSINESS_MODELS]
        elif name == "geographic_focus":
            items = [v for v in items if tx.parse_geo_focus(v)]
        if not items:
            return None
        value = items
    elif name == "lead_preference":
        if str(value) not in {p.value for p in LeadPreference}:
            return None
        value = LeadPreference(str(value))
    elif name in {"regulatory_tolerance", "capital_intensity_tolerance"}:
        if str(value) not in {t.value for t in Tolerance}:
            return None
        value = Tolerance(str(value))
    elif name == "traction_required":
        if value is not True:
            return None
    elif name in {"liquidity_objectives", "return_objectives"}:
        value = str(value)
    else:
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        if value < 0:
            return None
    exclusion = name in {"excluded_sectors", "excluded_business_models"}
    return ThesisRule(field=name, value=value, origin=CriterionOrigin(rule.origin),
                      evidence=truncate(rule.evidence, 200), as_exclusion=exclusion)


def interpret_thesis_llm(text: str, client: ClaudeClient) -> ThesisInterpretation:
    system = THESIS_SYSTEM.format(sectors=", ".join(tx.SECTOR_BY_NAME), stages=", ".join(tx.STAGES),
                                  models=", ".join(tx.BUSINESS_MODELS))
    data = client.structured(system, text, _thesis_schema(), effort="high")
    try:
        response = LLMThesisResponse.model_validate(data)
    except ValidationError as exc:
        raise LLMUnavailableError("The model response did not match the thesis schema.") from exc
    rules: list[ThesisRule] = []
    dropped = 0
    for raw in response.rules:
        # The evidence must come from the thesis, or the rule is not grounded.
        if overlap_ratio(raw.evidence, text) < GROUNDING_THRESHOLD:
            dropped += 1
            continue
        rule = _coerce_rule(raw)
        if rule is None:
            dropped += 1
            continue
        rules.append(rule)
    result = ThesisInterpretation(method="llm", rules=rules, themes=[t for t in response.themes if t][:16],
                                  unknown_criteria=response.unknown_criteria)
    if dropped:
        result.warnings.append(f"{dropped} model-proposed rule(s) were discarded as ungrounded or invalid.")
    return result
