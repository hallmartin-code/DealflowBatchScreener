"""Build CompanyRecords from mapped CRM rows and decks.

Original values are copied into ``CompanyRecord.raw`` and each ``Observation.original``
before anything is parsed; normalization writes only to new attributes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from app.config import ScreeningConfig
from app.extraction import taxonomy as tx
from app.extraction.company_extractor import TextSource, deck_domains, extract_deck, extract_from_text
from app.extraction.confidence import resolve
from app.extraction.normalization import (
    detect_currency,
    header_unit_multiplier,
    is_pre_revenue,
    parse_count,
    parse_date,
    parse_money,
    parse_months,
    parse_percent,
)
from app.ingestion.crm_mapper import FIELD_BY_NAME, mapping_confidence_is_high
from app.ingestion.documents import DeckDocument, ImportedTable
from app.models.company import Anomaly, CompanyRecord, DeckSummary, FieldValue, Observation, SourceEvidence
from app.models.enums import ConfidenceLevel, Severity, SourceType
from app.models.screening import ColumnMappingEntry
from app.utils.logging import get_logger
from app.utils.text import extract_domain, normalize_name, split_list

LOGGER = get_logger(__name__)
HIGH = ConfidenceLevel.HIGH_CONFIDENCE
INFERRED = ConfidenceLevel.INFERRED

#: Reconciliation kind per field (anything not listed is compared as text).
FIELD_KINDS: dict[str, str] = {
    "sector": "sectors", "subsector": "list", "business_model": "list", "customer_type": "list",
    "founders": "list", "existing_investors": "list", "geography_served": "list",
    "headquarters": "location", "stage": "stage", "pre_revenue": "bool",
    "product_type": "text", "website": "text", "name": "longtext",
    **{name: "longtext" for name in ("description", "technology", "traction", "team", "use_of_funds",
                                      "exit_strategy", "notes", "ip", "regulatory_status")},
    **{name: spec.kind for name, spec in FIELD_BY_NAME.items()
       if spec.kind in {"money", "percent", "count", "months"}},
}
_GENERIC_EMAIL_DOMAINS = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "aol.com",
                          "proton.me", "protonmail.com", "live.com", "me.com"}
_PRODUCT_TYPES = {"software": "Software", "saas": "Software", "hardware": "Hardware", "hybrid": "Hybrid",
                  "both": "Hybrid", "hardware + software": "Hybrid", "hardware and software": "Hybrid",
                  "hw": "Hardware", "sw": "Software", "device": "Hardware", "physical product": "Hardware"}

ObsMap = dict[str, list[Observation]]


@dataclass
class BuildResult:
    records: list[CompanyRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    deck_links: dict[str, str] = field(default_factory=dict)  # deck sha -> record id


def _add(obs: ObsMap, name: str, observation: Observation) -> None:
    obs.setdefault(name, []).append(observation)


def _valuation_type(header: str) -> str | None:
    low = header.lower()
    if "post" in low:
        return "post-money"
    if "pre" in low:
        return "pre-money"
    if "cap" in low:
        return "cap"
    return None


def _parse_crm_value(target: str, column: str, value: str, row_currency: str | None, cfg: ScreeningConfig,
                     evidence: SourceEvidence, strength: ConfidenceLevel, anomalies: list[Anomaly],
                     obs: ObsMap) -> None:
    spec = FIELD_BY_NAME[target]
    fx = cfg.fx_to_usd

    def record_flags(flags: list[str], notes: list[str]) -> None:
        for flag in flags:
            anomalies.append(Anomaly(code=flag, field=target,
                                     severity=Severity.ERROR if flag == "FORMULA_ERROR" else Severity.WARNING,
                                     message=f"{spec.label}: {'; '.join(notes) or flag.replace('_', ' ').lower()} "
                                             f"(column '{column}', value '{value[:40]}')"))

    def emit(normalized: Any, *, unit: str | None = None, note: str | None = None,
             weaker: bool = False) -> None:
        _add(obs, target, Observation(original=value, normalized=normalized, unit=unit,
                                      strength=INFERRED if weaker else strength, source=evidence, note=note))

    kind = spec.kind
    if kind == "money":
        if target in {"revenue", "arr", "mrr"} and is_pre_revenue(value):
            emit(0.0, unit="USD", note="stated as pre-revenue")
            _add(obs, "pre_revenue", Observation(original=value, normalized=True, strength=strength, source=evidence))
            return
        parsed = parse_money(value, fx_to_usd=fx, default_currency=row_currency,
                             header_multiplier=header_unit_multiplier(column), allow_negative=target == "burn")
        record_flags(parsed.flags, parsed.notes)
        unit = _valuation_type(column) if target == "valuation" else parsed.unit
        emit(parsed.value, unit=unit, note="; ".join(parsed.notes) or None)
    elif kind == "percent":
        parsed = parse_percent(value)
        record_flags(parsed.flags, parsed.notes)
        emit(parsed.value, unit="%", note="; ".join(parsed.notes) or None)
    elif kind == "count":
        parsed = parse_count(value)
        record_flags(parsed.flags, parsed.notes)
        emit(parsed.value, note="; ".join(parsed.notes) or None, weaker=not parsed.exact)
    elif kind == "months":
        parsed = parse_months(value)
        emit(parsed.value, unit="months", note="; ".join(parsed.notes) or None)
    elif kind == "date":
        parsed = parse_date(value)
        emit(parsed.value, note="; ".join(parsed.notes) or None)
    elif kind == "stage":
        stage, exact = tx.parse_stage(value)
        emit(stage, note=None if stage else f"'{value}' is not a recognized funding stage", weaker=not exact)
    elif kind == "url":
        emit(extract_domain(value))
    elif kind == "email":
        emit(value)
        domain = extract_domain(value)
        if domain and domain not in _GENERIC_EMAIL_DOMAINS:
            _add(obs, "website", Observation(original=value, normalized=domain, strength=INFERRED,
                                             source=evidence, note="domain taken from contact email"))
    elif target == "sector":
        match = tx.classify_sectors(value)
        weak = False
        if not match.sectors:
            # A stated sector the taxonomy does not know is still data, not a gap: keep the label as
            # stated (inferred, so it can never fail a hard filter on its own) so it scores as outside
            # the investor's sectors instead of earning neutral credit for "missing" data.
            label = re.sub(r"\s+", " ", value).strip()[:60]
            emit([label] if label else [], note=f"sector label '{value}' is not in the taxonomy; kept as stated",
                 weaker=True)
            return
        if len(value) > 60:  # a sentence, not a label
            weak = True
        emit(match.sectors, note=f"'{value}' → {', '.join(match.sectors)}", weaker=weak)
    elif target in {"subsector", "existing_investors"}:
        emit(split_list(value))
    elif target == "business_model":
        models = tx.classify_business_models(value)
        emit(models or [value.strip()])
    elif target == "customer_type":
        types = tx.classify_customer_type(value)
        emit(types or None, note=None if types else f"'{value}' is not a recognized customer type")
    elif target == "product_type":
        product = _PRODUCT_TYPES.get(value.strip().lower()) or tx.classify_product_type(value)
        emit(product, note=None if product else f"'{value}' is not a recognized product type")
    elif target == "geography_served":
        labels = [loc.country or loc.region for loc in tx.locations_in_text(value)]
        if re.search(r"\bglobal|worldwide\b", value, re.I):
            labels.append("Global")
        emit(list(dict.fromkeys(x for x in labels if x)) or None)
    else:
        emit(value.strip())


def build_crm_observations(table: ImportedTable, mapping: list[ColumnMappingEntry], row_index: int,
                           cfg: ScreeningConfig) -> tuple[ObsMap, list[Anomaly]]:
    row = table.rows[row_index]
    sheet_row = table.header_row + row_index + 2
    obs: ObsMap = {}
    anomalies: list[Anomaly] = []
    currency_col = next((m.source_column for m in mapping if m.target_field == "currency"), None)
    row_currency = detect_currency(row.get(currency_col)) if currency_col else None
    if currency_col and row.get(currency_col) and row_currency is None:
        code = (row.get(currency_col) or "").strip().upper()
        row_currency = code if re.fullmatch(r"[A-Z]{3}", code) else None
    hq_parts: list[tuple[str, str]] = []
    notes_parts: list[tuple[str, str]] = []

    for entry in mapping:
        target = entry.target_field
        if not target or target not in FIELD_BY_NAME:
            continue
        value = row.get(entry.source_column)
        if value is None or not str(value).strip():
            continue
        value = str(value)
        evidence = SourceEvidence(source_type=SourceType.CRM_FIELD, source_file=table.label,
                                  locator=f"column '{entry.source_column}', row {sheet_row}",
                                  method=f"{entry.method} column mapping")
        strength = HIGH if mapping_confidence_is_high(entry) else INFERRED
        if target == "headquarters":
            hq_parts.append((entry.source_column, value))
            continue
        if target in {"notes", "traction"}:
            notes_parts.append((entry.source_column, value))
            if target == "traction":
                _add(obs, "traction", Observation(original=value, normalized=value.strip(), strength=strength,
                                                  source=evidence))
            continue
        if target == "founders":
            _add(obs, "founders", Observation(original=value, normalized=split_list(value), strength=strength,
                                              source=evidence))
            continue
        if target == "deal_title":
            continue
        _parse_crm_value(target, entry.source_column, value, row_currency, cfg, evidence, strength, anomalies, obs)

    if hq_parts:
        joined = ", ".join(v for _c, v in hq_parts)
        loc = tx.parse_location(joined)
        evidence = SourceEvidence(source_type=SourceType.CRM_FIELD, source_file=table.label,
                                  locator=f"column(s) {', '.join(repr(c) for c, _ in hq_parts)}, row {sheet_row}",
                                  method="location columns")
        _add(obs, "headquarters", Observation(
            original=joined, normalized=loc.as_dict() if loc else None,
            strength=HIGH if loc and loc.country else INFERRED, source=evidence,
            note=None if loc else f"location '{joined}' not recognized"))
    if notes_parts:
        joined = "\n".join(v for _c, v in notes_parts)
        columns = ", ".join(repr(c) for c, _ in notes_parts)
        _add(obs, "notes", Observation(original=joined, normalized=joined, strength=HIGH, source=SourceEvidence(
            source_type=SourceType.CRM_FIELD, source_file=table.label, locator=f"column(s) {columns}, row {sheet_row}")))
        src = TextSource(text=joined, source_type=SourceType.CRM_NOTES, source_file=table.label,
                         locator=f"notes, row {sheet_row}")
        for name, items in extract_from_text(src, cfg.fx_to_usd, base_strength=INFERRED).items():
            for item in items:
                item.strength = INFERRED
                _add(obs, name, item)

    # Name fallback: a Pipedrive deal title such as "Acme Robotics deal".
    if "name" not in obs:
        title_col = next((m.source_column for m in mapping if m.target_field == "deal_title"), None)
        title = row.get(title_col) if title_col else None
        if title:
            cleaned = re.sub(r"\s*[-–:]?\s*(deal|opportunity|investment|round)\s*$", "", title, flags=re.I).strip()
            _add(obs, "name", Observation(original=title, normalized=cleaned or title, strength=INFERRED,
                                          source=SourceEvidence(source_type=SourceType.CRM_FIELD,
                                                                source_file=table.label,
                                                                locator=f"column '{title_col}', row {sheet_row}",
                                                                method="deal title"),
                                          note="company name taken from the deal title"))
    return obs, anomalies


def _reconcile_stage(obs: ObsMap, anomalies: list[Anomaly]) -> None:
    """Screening stage = the round being raised; company-stage labels are a fallback."""
    rounds = [o for o in obs.pop("current_round", []) if o.normalized]
    stages = obs.get("stage", [])
    crm_stage = [o for o in stages if o.source.source_type == SourceType.CRM_FIELD and o.normalized]
    others = [o for o in stages if o.source.source_type != SourceType.CRM_FIELD]
    if rounds:
        chosen = [rounds[0]]
        if crm_stage and crm_stage[0].normalized != rounds[0].normalized:
            gap = tx.stage_distance(crm_stage[0].normalized, rounds[0].normalized)
            if gap >= 2:
                anomalies.append(Anomaly(code="CONFLICTING_STAGE_LABELS", field="stage",
                                         message=f"Stage column says {crm_stage[0].original!r} but current round "
                                                 f"says {rounds[0].original!r}."))
                chosen.append(crm_stage[0].model_copy(update={"strength": INFERRED}))
            else:
                anomalies.append(Anomaly(code="STAGE_LABEL_DIFFERENCE", field="stage", severity=Severity.INFO,
                                         message=f"Company stage {crm_stage[0].original!r} differs from the round "
                                                 f"being raised {rounds[0].original!r}; the round is used."))
        obs["stage"] = chosen + others


def _derive(record: CompanyRecord, cfg: ScreeningConfig) -> None:
    """Fields computed from other fields. Confidence is never higher than the inputs."""
    f = record.fields

    def put(name: str, value: Any, confidence: ConfidenceLevel, basis: str, original: str | None = None) -> None:
        f[name] = FieldValue(field=name, original=original, normalized=value, confidence=confidence,
                             sources=[SourceEvidence(source_type=SourceType.DERIVED, method=basis)], note=basis)

    def weakest(*names: str) -> ConfidenceLevel:
        order = [ConfidenceLevel.MISSING, ConfidenceLevel.CONFLICTING, ConfidenceLevel.INFERRED,
                 ConfidenceLevel.HIGH_CONFIDENCE, ConfidenceLevel.VERIFIED]
        levels = [record.confidence(n) for n in names]
        return min(levels, key=order.index) if levels else ConfidenceLevel.MISSING

    text_blob = " ".join(str(record.value(n) or "") for n in ("description", "technology", "traction")) + " " + \
        " ".join(record.value("subsector") or [])
    stated = list(record.value("sector") or [])
    if not record.has("sector") or (stated and not any(x in tx.SECTOR_BY_NAME for x in stated)):
        match = tx.classify_sectors(text_blob)
        if match.sectors:
            terms = ", ".join(sorted({t for v in match.hits.values() for t in v})[:5])
            put("sector", match.sectors, INFERRED, f"classified from description keywords ({terms})")
    if not record.has("customer_type"):
        types = tx.classify_customer_type(text_blob)
        if types:
            put("customer_type", types, INFERRED, "inferred from description")
    if not record.has("business_model"):
        models = tx.classify_business_models(text_blob)
        if models:
            put("business_model", models, INFERRED, "inferred from description")
    if not record.has("product_type"):
        product = tx.classify_product_type(text_blob, record.value("sector"))
        if product:
            put("product_type", product, INFERRED, "inferred from description and sector")

    # B2B Software: a software-group company that sells to businesses.
    sectors = list(record.value("sector") or [])
    if sectors and "B2B Software" not in sectors:
        software = any(tx.sector_group(s) == "Software" for s in sectors) or (
            "SaaS / Subscription" in (record.value("business_model") or [])
            and record.value("product_type") == "Software")
        if software and "B2B" in (record.value("customer_type") or []):
            fv = f["sector"]
            conf = weakest("sector", "customer_type")
            f["sector"] = fv.model_copy(update={
                "normalized": sectors + ["B2B Software"],
                "confidence": conf if fv.confidence != ConfidenceLevel.CONFLICTING else fv.confidence,
                "note": "; ".join(x for x in [fv.note, "B2B Software added: software sector sold to businesses"] if x),
            })

    # Annual revenue: ARR, else revenue, else MRR × 12.
    for name, factor, basis in (("arr", 1, "ARR"), ("revenue", 1, "reported revenue"), ("mrr", 12, "MRR × 12")):
        if record.has(name) or (record.value(name) == 0 and record.confidence(name) != ConfidenceLevel.MISSING):
            value = record.value(name)
            if value is not None:
                put("annual_revenue", float(value) * factor, record.confidence(name), f"annual revenue from {basis}",
                    original=record.get(name).original)
                break
    if not record.has("annual_revenue") and record.value("pre_revenue"):
        put("annual_revenue", 0.0, record.confidence("pre_revenue"), "company states it is pre-revenue")

    if sectors or record.has("sector"):
        sectors = list(record.value("sector") or [])
        capital = tx.sector_intensity(sectors, "capital_intensity")
        if record.value("product_type") == "Hardware" and capital == "Low":
            capital = "Medium"
        if capital:
            put("capital_intensity", capital, min_conf(record.confidence("sector")),
                f"sector profile ({', '.join(sectors)})")
        regulatory = tx.sector_intensity(sectors, "regulatory_intensity")
        mentions = tx.regulated_status_mentions(str(record.value("regulatory_status") or ""))
        if mentions:
            put("regulatory_intensity", "High", record.confidence("regulatory_status"),
                f"regulatory status mentions {', '.join(mentions)}")
        elif regulatory:
            put("regulatory_intensity", regulatory, min_conf(record.confidence("sector")),
                f"sector profile ({', '.join(sectors)})")


def min_conf(level: ConfidenceLevel) -> ConfidenceLevel:
    """Derived-by-rule values keep the input confidence but are never VERIFIED."""
    return ConfidenceLevel.HIGH_CONFIDENCE if level == ConfidenceLevel.VERIFIED else level


def finalize_record(record: CompanyRecord, obs: ObsMap, cfg: ScreeningConfig) -> None:
    tolerance = cfg.normalization.conflict_tolerance
    for name, items in obs.items():
        record.fields[name] = resolve(name, FIELD_KINDS.get(name, "text"), items, tolerance)
    if any(a.code == "CONFLICTING_STAGE_LABELS" for a in record.anomalies) and "stage" in record.fields:
        stage = record.fields["stage"]
        record.fields["stage"] = stage.model_copy(update={
            "confidence": ConfidenceLevel.CONFLICTING,
            "note": "; ".join(x for x in ["CRM stage and current-round labels disagree", stage.note] if x)})
    _derive(record, cfg)
    name_fv = record.fields.get("name")
    if name_fv and name_fv.present:
        record.name = str(name_fv.normalized)


def link_deck(deck: DeckDocument, candidates: list[tuple[str, str, str | None, str | None]],
              deck_name: str) -> tuple[str | None, str | None]:
    """Match a deck to a CRM record: (record_id, basis). candidates = (id, name, domain, deck_link)."""
    domains = set(deck_domains(deck))
    for record_id, _name, domain, _link in candidates:
        if domain and domain in domains:
            return record_id, f"website domain {domain}"
    stem = normalize_name(re.sub(r"\.[a-z0-9]+$", "", deck.filename, flags=re.I))
    for record_id, _name, _domain, link in candidates:
        if link and deck.filename.lower() in link.lower():
            return record_id, "deck link column"
    target = normalize_name(deck_name)
    best: tuple[str | None, float] = (None, 0.0)
    for record_id, name, _domain, _link in candidates:
        key = normalize_name(name)
        if not key:
            continue
        score = fuzz.ratio(key, target) if target else 0.0
        if len(key) >= 4 and key in stem:
            score = max(score, 95.0)
        if score > best[1]:
            best = (record_id, score)
    if best[0] and best[1] >= 90:
        return best[0], f"company name match ({best[1]:.0f}%)"
    return None, None


def build_records(tables: list[tuple[ImportedTable, list[ColumnMappingEntry]]], decks: list[DeckDocument],
                  cfg: ScreeningConfig, *, extra_deck_obs: dict[str, ObsMap] | None = None,
                  progress: Callable[[int, int, str], None] | None = None) -> BuildResult:
    result = BuildResult()
    pending: list[tuple[CompanyRecord, ObsMap]] = []
    counter = 0
    total = sum(len(t.rows) for t, _m in tables) + len(decks)

    for table, mapping in tables:
        invalid_rows: list[int] = []
        for index, row in enumerate(table.rows):
            counter += 1
            record_id = f"C{counter:04d}"
            record = CompanyRecord(record_id=record_id, name=f"Unnamed row {table.header_row + index + 2}",
                                   origin="crm", source_row=table.header_row + index + 2,
                                   source_files=[table.label], raw=dict(row))
            try:
                obs, anomalies = build_crm_observations(table, mapping, index, cfg)
                _reconcile_stage(obs, anomalies)
                record.anomalies.extend(anomalies)
                names = [o for o in obs.get("name", []) if o.normalized]
                identifying = any(o.normalized not in (None, "", []) for key in ("website", "description", "deck_link")
                                  for o in obs.get(key, []))
                if not names and not identifying:
                    # Nothing identifies a company (blank row, totals row, stray ID): never screen or rank it.
                    invalid_rows.append(record.source_row)
                    continue
                if names:
                    record.name = str(names[0].normalized)
                else:
                    record.anomalies.append(Anomaly(code="MISSING_NAME", severity=Severity.ERROR, field="name",
                                                    message="Row has no company name."))
                pending.append((record, obs))
            except Exception as exc:  # noqa: BLE001 - a bad row must not stop the batch
                LOGGER.exception("Failed to build record for row %s", index)
                record.processing_errors.append(f"Row could not be processed ({exc.__class__.__name__}).")
                pending.append((record, {}))
            if progress and counter % 25 == 0:
                progress(counter, total, record.name)
        if invalid_rows:
            shown = ", ".join(map(str, invalid_rows[:10])) + (" …" if len(invalid_rows) > 10 else "")
            result.warnings.append(f"{table.label}: {len(invalid_rows)} invalid row(s) skipped — no company name, "
                                   f"website or description (row {shown}).")

    candidates = []
    for record, obs in pending:
        domain = next((o.normalized for o in obs.get("website", []) if o.normalized), None)
        link = next((o.original for o in obs.get("deck_link", []) if o.original), None)
        candidates.append((record.record_id, record.name, domain, link))
    by_id = {record.record_id: (record, obs) for record, obs in pending}

    for deck in decks:
        counter += 1
        try:
            deck_obs = extract_deck(deck, cfg.fx_to_usd)
            for name, items in (extra_deck_obs or {}).get(deck.sha256, {}).items():
                deck_obs.setdefault(name, []).extend(items)
            deck_name = str(deck_obs["name"][0].normalized)
            record_id, basis = link_deck(deck, candidates, deck_name)
            summary = DeckSummary(deck_id=deck.sha256[:12], filename=deck.filename, sha256=deck.sha256,
                                  page_count=deck.page_count, low_text_pages=deck.low_text_pages,
                                  warnings=list(deck.warnings), matched_by=basis)
            if record_id:
                record, obs = by_id[record_id]
                record.origin = "crm+deck"
                deck_obs.pop("name", None)
            else:
                record_id = f"C{counter:04d}"
                record = CompanyRecord(record_id=record_id, name=deck_name, origin="deck")
                obs = {}
                pending.append((record, obs))
                by_id[record_id] = (record, obs)
                candidates.append((record_id, deck_name, next(iter(deck_domains(deck)), None), None))
            record.decks.append(summary)
            record.source_files.append(deck.filename)
            for name, items in deck_obs.items():
                obs.setdefault(name, []).extend(items)
            result.deck_links[deck.sha256] = record_id
            for warning in deck.warnings:
                record.anomalies.append(Anomaly(code="DECK_WARNING", severity=Severity.INFO, message=warning))
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Failed to extract deck %s", deck.filename)
            result.warnings.append(f"{deck.filename}: extraction failed ({exc.__class__.__name__}).")
        if progress:
            progress(counter, total, deck.filename)

    for record, obs in pending:
        try:
            finalize_record(record, obs, cfg)
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Failed to finalize %s", record.record_id)
            record.processing_errors.append(f"Normalization failed ({exc.__class__.__name__}).")
        result.records.append(record)
    return result
