"""Claude analysis stages that run inside a screen when the model is enabled.

1. ``classify_records`` — reads each company's own description and assigns canonical sector,
   customer type, product type and business model where the CRM left them missing or only
   keyword-inferred. Labels must come from the taxonomy and cite a quote from the company's text;
   results are INFERRED (they can lower scores or trigger REVIEW, never a hard FAIL).
2. ``write_narratives`` — writes the report's words: a one-sentence company summary, the one-line
   reason shown under each Top Match, the main concern, and the batch's recommended next action.
   The model only rephrases computed facts: any number or proper noun that is not in the facts
   it was given causes the text to be rejected and the deterministic wording to be kept.

Scores, filters, classifications and rankings are never produced here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.config import ScreeningConfig
from app.errors import LLMUnavailableError
from app.extraction import taxonomy as tx
from app.extraction.records import _derive
from app.models.company import CompanyRecord, FieldValue, SourceEvidence
from app.models.enums import ConfidenceLevel, Priority, SourceType
from app.models.screening import ScreeningRun
from app.reports.template import load_template
from app.services.llm import GROUNDING_THRESHOLD, ClaudeClient, overlap_ratio
from app.utils.logging import get_logger
from app.utils.text import truncate

LOGGER = get_logger(__name__)
Progress = Callable[[str, float, str], None]

CUSTOMER_TYPES = ["B2B", "B2C", "B2G"]
PRODUCT_TYPES = ["Software", "Hardware", "Hybrid", "Unknown"]
CLASSIFY_FIELDS = ("sector", "customer_type", "product_type", "business_model")


@dataclass
class StageReport:
    name: str
    requested: int = 0
    applied: int = 0
    rejected: int = 0
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------------------ classification

CLASSIFY_SYSTEM = f"""You classify startups for an investor's dealflow screen, using only the text given for each company.

For every company return:
- sectors: 1-3 labels, most specific first, chosen only from: {", ".join(tx.SECTOR_BY_NAME)}. Use "B2B Software" for software sold to businesses. Return an empty list if the text does not say what the company does.
- customer_types: any of {", ".join(CUSTOMER_TYPES)} that the text supports; empty if unclear.
- product_type: one of {", ".join(PRODUCT_TYPES)}.
- business_models: any of {", ".join(tx.BUSINESS_MODELS)} that the text states; empty if not stated.
- evidence: a verbatim quote (under 25 words) from the company's text that supports the classification; empty if you returned no sectors.

Do not use outside knowledge about a company name. Return every id you were given."""


class Classification(BaseModel):
    id: str
    sectors: list[str] = Field(default_factory=list)
    customer_types: list[str] = Field(default_factory=list)
    product_type: str = "Unknown"
    business_models: list[str] = Field(default_factory=list)
    evidence: str = ""


class ClassificationResponse(BaseModel):
    companies: list[Classification] = Field(default_factory=list)


def _classify_schema() -> dict[str, Any]:
    return {
        "type": "object", "additionalProperties": False, "required": ["companies"],
        "properties": {"companies": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "sectors", "customer_types", "product_type", "business_models", "evidence"],
            "properties": {
                "id": {"type": "string"},
                "sectors": {"type": "array", "items": {"type": "string", "enum": list(tx.SECTOR_BY_NAME)}},
                "customer_types": {"type": "array", "items": {"type": "string", "enum": CUSTOMER_TYPES}},
                "product_type": {"type": "string", "enum": PRODUCT_TYPES},
                "business_models": {"type": "array", "items": {"type": "string",
                                                                "enum": list(tx.BUSINESS_MODELS)}},
                "evidence": {"type": "string"},
            }}}},
    }


def _weak(record: CompanyRecord, name: str) -> bool:
    fv = record.fields.get(name)
    if fv is None or not fv.present:
        return True
    return all(s.source_type in (SourceType.DERIVED, SourceType.LLM_CLASSIFICATION) for s in fv.sources)


def _company_text(record: CompanyRecord) -> str:
    parts = []
    for name in ("description", "technology", "traction"):
        value = record.value(name)
        if value:
            parts.append(str(value))
    for name in ("sector", "subsector", "business_model", "customer_type"):
        fv = record.fields.get(name)
        if fv and fv.original:
            parts.append(str(fv.original))
    return truncate(" | ".join(parts), 700)


def classification_candidates(records: list[CompanyRecord]) -> list[CompanyRecord]:
    return [r for r in records if not r.duplicate_of and any(_weak(r, f) for f in CLASSIFY_FIELDS)
            and len(_company_text(r)) >= 15]


def _apply(record: CompanyRecord, item: Classification, text: str, model: str, cfg: ScreeningConfig) -> bool:
    if not item.evidence or overlap_ratio(item.evidence, text) < GROUNDING_THRESHOLD:
        return False
    source = SourceEvidence(source_type=SourceType.LLM_CLASSIFICATION, method=f"model classification ({model})",
                            excerpt=truncate(item.evidence, 160))
    values = {
        "sector": [s for s in item.sectors if s in tx.SECTOR_BY_NAME][:3],
        "customer_type": [c for c in item.customer_types if c in CUSTOMER_TYPES],
        "product_type": item.product_type if item.product_type in PRODUCT_TYPES[:3] else None,
        "business_model": [m for m in item.business_models if m in tx.BUSINESS_MODELS],
    }
    changed = False
    for name, value in values.items():
        if not value or not _weak(record, name):
            continue
        record.fields[name] = FieldValue(field=name, original=", ".join(value) if isinstance(value, list) else value,
                                         normalized=value, confidence=ConfidenceLevel.INFERRED, sources=[source],
                                         note="classified by the model from the company's own description")
        changed = True
    if changed:
        for derived in ("capital_intensity", "regulatory_intensity"):
            record.fields.pop(derived, None)
        _derive(record, cfg)
    return changed


def classify_records(records: list[CompanyRecord], client: ClaudeClient, cfg: ScreeningConfig,
                     progress: Progress | None = None) -> StageReport:
    settings = client.settings
    candidates = classification_candidates(records)[: settings.llm_max_classifications]
    report = StageReport("classification", requested=len(candidates))
    if not candidates:
        return report
    size = max(1, settings.llm_classify_batch)
    batches = [candidates[i:i + size] for i in range(0, len(candidates), size)]
    texts = {r.record_id: _company_text(r) for r in candidates}
    by_id = {r.record_id: r for r in candidates}
    schema = _classify_schema()

    def run(batch: list[CompanyRecord]) -> list[Classification]:
        payload = [{"id": r.record_id, "name": r.name, "text": texts[r.record_id]} for r in batch]
        data = client.structured(CLASSIFY_SYSTEM, json.dumps({"companies": payload}, ensure_ascii=False),
                                 schema, effort="low")
        return ClassificationResponse.model_validate(data).companies

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, settings.llm_workers)) as pool:
        futures = [pool.submit(run, batch) for batch in batches]
        for future in futures:
            try:
                items = future.result()
            except (LLMUnavailableError, ValidationError) as exc:
                report.warnings.append(f"Model classification batch failed: {exc}")
                continue
            for item in items:
                record = by_id.get(item.id)
                if record is None:
                    continue
                if _apply(record, item, texts[item.id], client.model, cfg):
                    report.applied += 1
                else:
                    report.rejected += 1
            done += 1
            if progress:
                progress("Model classification", done / len(batches), f"{report.applied} companies classified")
    return report


# ------------------------------------------------------------------------------ narratives

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9&'’\-]*")
_ALLOWED_CAPS = set("""
The This That These Its It Strong Clear Solid Good Fit Fits Priority Review Confirm Request Schedule Resolve
Monitor Pass Hold Then Start Next Lead Company Companies Seed Series Pre-Seed Growth Round Revenue ARR
B2B B2C B2G SaaS AI US USA United States Software Hardware Hybrid High Medium Low Missing Unknown No None
Before After Once While With Without Both Only Main Key Top First Second Third Also However But And Or
""".split())


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def novel_claims(output: str, source: str) -> list[str]:
    """Numbers and capitalized words in ``output`` that the facts do not contain."""
    source_numbers = _numbers(source)
    source_words = {w.lower().strip("'’") for w in _WORD.findall(source)}
    novel = [n for n in _numbers(output) if n not in source_numbers]
    for match in _WORD.finditer(output):
        word = match.group(0).strip("'’")
        if not word[:1].isupper() or word in _ALLOWED_CAPS:
            continue
        bare = re.sub(r"['’]s$", "", word).lower()
        if bare not in source_words and word.lower() not in source_words:
            novel.append(word)
    return novel


NARRATIVE_SYSTEM = """You write the wording of a one-page investor dealflow report. Each company comes with facts computed by a screening engine. Rewrite them into plain, specific investor language.

For each company return:
- summary: one sentence (at most {summary} characters) saying what the company does and how it fits the investor's mandate.
- headline: the single strongest reason for fit, at most {headline} characters, no ending period.
- concern: the most important concern or open question, at most {concern} characters; use the missing information if there is no concern.

Use only the facts given. Every number and every name you write must appear in that company's facts; do not add figures, customers, investors or claims. Do not restate the priority label or the score. Return every id you were given."""

ACTION_SYSTEM = """You write the "Recommended next action" box of a one-page investor dealflow report, at most {limit} characters, in two to four short sentences addressed to the investment team.

Say which companies to review first and what must be confirmed before founder outreach, using only the counts and names in the facts. Every number and name you write must appear in the facts. No preamble."""


class Narrative(BaseModel):
    id: str
    summary: str
    headline: str
    concern: str


class NarrativeResponse(BaseModel):
    companies: list[Narrative] = Field(default_factory=list)


class ActionResponse(BaseModel):
    recommended_action: str


def _limits() -> dict[str, int]:
    template = load_template()
    company = template.section("top_matches").col("company")
    extra = template.section("recommended_next_action").model_extra or {}
    return {"headline": int((company.sub_line or {}).get("max_chars", 46)), "summary": 180, "concern": 110,
            "action": int(extra.get("max_chars", 420))}


def _fit(text: str, limit: int) -> str | None:
    text = " ".join(text.split()).strip()
    if not text:
        return None
    if len(text) > limit * 1.15:
        return None
    return truncate(text, limit)


def _company_facts(result, record: CompanyRecord | None) -> dict[str, Any]:
    return {
        "id": result.record_id,
        "company": result.company_name,
        "description": result.description,
        "sector": result.sector,
        "stage": result.stage,
        "raise": result.raise_display,
        "traction": result.traction_display,
        "geography": result.geography,
        "reasons_for_fit": result.reasons_fit,
        "concerns": result.concerns,
        "missing_information": result.missing_info,
        "recommended_actions": result.next_actions,
        "business_model": ", ".join(record.value("business_model") or []) if record else "",
    }


def write_narratives(run: ScreeningRun, client: ClaudeClient, progress: Progress | None = None) -> StageReport:
    settings = client.settings
    limits = _limits()
    records = {r.record_id: r for r in run.records}
    targets = [r for r in run.results if r.rank is not None
               and r.final_classification in (Priority.A, Priority.B, Priority.C)][: settings.llm_max_narratives]
    report = StageReport("narratives", requested=len(targets))
    facts = {r.record_id: _company_facts(r, records.get(r.record_id)) for r in targets}
    system = NARRATIVE_SYSTEM.format(**limits)
    schema = {
        "type": "object", "additionalProperties": False, "required": ["companies"],
        "properties": {"companies": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "summary", "headline", "concern"],
            "properties": {k: {"type": "string"} for k in ("id", "summary", "headline", "concern")}}}},
    }

    def run_batch(batch: list) -> list[Narrative]:
        payload = [facts[r.record_id] for r in batch]
        data = client.structured(system, json.dumps({"companies": payload}, ensure_ascii=False), schema,
                                 effort="medium")
        return NarrativeResponse.model_validate(data).companies

    batches = [targets[i:i + 10] for i in range(0, len(targets), 10)]
    by_id = {r.record_id: r for r in targets}
    with ThreadPoolExecutor(max_workers=max(1, settings.llm_workers)) as pool:
        futures = [pool.submit(run_batch, b) for b in batches]
        for index, future in enumerate(futures, start=1):
            try:
                items = future.result()
            except (LLMUnavailableError, ValidationError) as exc:
                report.warnings.append(f"Narrative batch failed: {exc}")
                continue
            for item in items:
                result = by_id.get(item.id)
                if result is None:
                    continue
                source = json.dumps(facts[item.id], ensure_ascii=False)
                accepted = False
                for attr, text, limit in (("ai_summary", item.summary, limits["summary"]),
                                          ("ai_headline", item.headline, limits["headline"]),
                                          ("ai_concern", item.concern, limits["concern"])):
                    fitted = _fit(text, limit)
                    if fitted and not novel_claims(fitted, source):
                        setattr(result, attr, fitted)
                        accepted = True
                    else:
                        report.rejected += 1
                if accepted:
                    report.applied += 1
            if progress:
                progress("Writing report narrative", index / (len(batches) + 1), f"{report.applied} companies")

    # Batch-level recommended action.
    summary = run.summary
    top = [r for r in run.results if r.final_classification == Priority.A and r.rank is not None][:3]
    batch_facts = {
        "companies_screened": summary.total_companies,
        "priority_counts": summary.priority_counts,
        "hold": summary.count(Priority.HOLD),
        "priority_a_needing_confirmation": sum(
            1 for r in run.results if r.final_classification == Priority.A
            and {"Confirm revenue", "Confirm round size", "Resolve conflicting data"} & set(r.next_actions)),
        "records_with_conflicting_data": summary.conflicting_data_companies,
        "portfolio_conflicts": summary.portfolio_conflicts,
        "top_priority_a_companies": [r.company_name for r in top],
        "top_screen_out_reasons": [f"{x.reason} ({x.count})" for x in summary.exclusion_reasons[:3]],
        "deterministic_draft": summary.recommended_action,
    }
    try:
        data = client.structured(ACTION_SYSTEM.format(limit=limits["action"]),
                                 json.dumps(batch_facts, ensure_ascii=False),
                                 {"type": "object", "additionalProperties": False, "required": ["recommended_action"],
                                  "properties": {"recommended_action": {"type": "string"}}}, effort="medium")
        action = _fit(ActionResponse.model_validate(data).recommended_action, limits["action"])
        source = json.dumps(batch_facts, ensure_ascii=False)
        if action and not novel_claims(action, source):
            summary.ai_recommended_action = action
        else:
            report.rejected += 1
            report.warnings.append("Model-written next action introduced unsupported details; kept the "
                                   "deterministic wording.")
    except (LLMUnavailableError, ValidationError) as exc:
        report.warnings.append(f"Recommended-action narrative failed: {exc}")
    if progress:
        progress("Writing report narrative", 1.0, "done")
    return report
