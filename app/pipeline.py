"""Orchestration. UI and CLI call only these functions.

    prepare_batch  -> validate + read uploads, propose column mappings
    run_screen     -> build records, QC, duplicates, conflicts, filters, scores, ranking, summary
    refresh_run    -> re-apply analyst overrides without reprocessing any file
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from app.analysis.batch_analysis import summarize
from app.analysis.duplicate_detection import detect_duplicates
from app.analysis.overrides import apply_overrides
from app.analysis.ranking import rank_results
from app.config import APP_VERSION, ScreeningConfig, Settings, get_settings
from app.errors import LLMUnavailableError, ScreenerError
from app.extraction.quality import check_record
from app.extraction.records import build_records
from app.ingestion.crm_mapper import auto_map, detect_source_system, match_header
from app.ingestion.documents import DeckDocument, ImportedTable
from app.ingestion.zip_reader import ingest_files
from app.models.company import Anomaly
from app.models.enums import Severity
from app.models.investor import InvestorProfile, PortfolioCompany
from app.models.screening import AnalystOverride, ColumnMappingEntry, RunManifest, ScreeningRun
from app.screening.engine import failed_result, screen_record
from app.screening.portfolio_conflict import build_portfolio_profiles
from app.utils.logging import get_logger
from app.utils.text import clean_cell
from app.utils.validation import ValidatedFile, temporary_workspace, validate_upload

LOGGER = get_logger(__name__)
Progress = Callable[[str, float, str], None]  # (stage, fraction 0-1, detail)

METHODOLOGY = [
    "Hard filters exclude a company only when the investor made the criterion explicit and hard, and the "
    "breaching value is VERIFIED or HIGH CONFIDENCE; inferred or conflicting breaches are REVIEW; missing data "
    "is UNKNOWN and never excludes.",
    "Fit score = Σ component points; unconfigured components are removed and their weight redistributed; "
    "configured components without data receive neutral credit.",
    "Data confidence = weighted average of component confidence (VERIFIED 1.0, HIGH 0.9, INFERRED 0.6, "
    "CONFLICTING 0.4, MISSING 0).",
    "Confidence-adjusted fit = Raw × (floor + (1 − floor) × confidence).",
    "Classification: hard fail → PASS; low confidence or ≥2 critical gaps → HOLD; thresholds on the adjusted "
    "score → A / B / C; below C → PASS (low fit). Probable breaches cap at C.",
    "Ranking: priority, adjusted score, confidence, thesis fit, check fit, traction fit.",
]


@dataclass
class UploadedFile:
    name: str
    data: bytes


@dataclass
class PreparedBatch:
    tables: list[ImportedTable] = field(default_factory=list)
    decks: list[DeckDocument] = field(default_factory=list)
    mappings: dict[str, list[ColumnMappingEntry]] = field(default_factory=dict)
    source_systems: dict[str, str] = field(default_factory=dict)
    selected_tables: list[str] = field(default_factory=list)
    files: list[ValidatedFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def table(self, label: str) -> ImportedTable | None:
        return next((t for t in self.tables if t.label == label), None)


def _noop(_stage: str, _fraction: float, _detail: str) -> None:
    return None


def prepare_batch(uploads: list[UploadedFile], cfg: ScreeningConfig, progress: Progress | None = None) -> PreparedBatch:
    progress = progress or _noop
    batch = PreparedBatch()
    with temporary_workspace() as workspace:
        validated: list[ValidatedFile] = []
        for upload in uploads:
            try:
                file = validate_upload(upload.name, upload.data, cfg.limits, workspace)
            except ScreenerError as exc:
                batch.errors.append(str(exc))
                continue
            if file.kind == "json":
                batch.warnings.append(f"{upload.name} is JSON; load criteria or overrides in their own step.")
                continue
            validated.append(file)
        result = ingest_files(validated, cfg.limits, workspace,
                              progress=lambda i, n, name: progress("Reading files", i / max(n, 1), name))
    batch.tables = result.tables
    batch.decks = result.decks
    batch.files = result.files
    batch.warnings.extend(result.warnings)
    batch.errors.extend(result.errors)
    for table in batch.tables:
        batch.mappings[table.label] = auto_map(table)
        batch.source_systems[table.label] = detect_source_system(table)
        batch.warnings.extend(f"{table.label}: {w}" for w in table.warnings)
        if any(m.target_field == "name" for m in batch.mappings[table.label]):
            batch.selected_tables.append(table.label)
        else:
            batch.warnings.append(f"{table.label}: no company-name column detected; sheet not selected.")
    if batch.tables and not batch.selected_tables:
        batch.warnings.append("No sheet has a recognizable company-name column. Map one in the Review Mapping step.")
    return batch


def load_profile(data: bytes) -> InvestorProfile:
    try:
        return InvestorProfile.model_validate_json(data)
    except Exception as exc:  # noqa: BLE001 - pydantic/json errors
        raise ScreenerError(f"Investor profile JSON is invalid: {exc}") from exc


def load_overrides(data: bytes) -> list[AnalystOverride]:
    try:
        payload = json.loads(data)
        items = payload.get("overrides", payload) if isinstance(payload, dict) else payload
        return [AnalystOverride.model_validate(item) for item in items]
    except Exception as exc:  # noqa: BLE001
        raise ScreenerError(f"Overrides JSON is invalid: {exc}") from exc


def load_portfolio(tables: list[ImportedTable]) -> list[PortfolioCompany]:
    """Portfolio companies from a simple sheet (name, sector, subsector, description, website)."""
    wanted = {"name", "sector", "subsector", "description", "website", "customer_type"}
    companies: list[PortfolioCompany] = []
    for table in tables:
        columns: dict[str, str] = {}
        for column in table.columns:
            target, _method, score = match_header(column)
            if target in wanted and target not in columns and score >= 80:
                columns[target] = column
        if "name" not in columns:
            continue
        for row in table.rows:
            values = {k: clean_cell(row.get(c)) for k, c in columns.items()}
            if values.get("name"):
                companies.append(PortfolioCompany(**values))
    return companies


def portfolio_from_text(text: str) -> list[PortfolioCompany]:
    """One company per line: 'Name | sector | description'."""
    companies: list[PortfolioCompany] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if parts and parts[0]:
            companies.append(PortfolioCompany(name=parts[0], sector=parts[1] if len(parts) > 1 else None,
                                              description=parts[2] if len(parts) > 2 else None))
    return companies


def _llm_client(settings: Settings, warnings: list[str]):
    from app.services.llm import ClaudeClient

    try:
        return ClaudeClient(settings)
    except LLMUnavailableError as exc:
        warnings.append(str(exc))
        return None


def _llm_deck_observations(decks: list[DeckDocument], cfg: ScreeningConfig, client, warnings: list[str],
                           progress: Progress) -> dict:
    from concurrent.futures import ThreadPoolExecutor

    from app.services.llm import extract_deck_fields

    extra: dict = {}
    with ThreadPoolExecutor(max_workers=max(1, client.settings.llm_workers)) as pool:
        futures = {pool.submit(extract_deck_fields, deck, client, cfg.fx_to_usd): deck for deck in decks}
        for index, (future, deck) in enumerate(futures.items(), start=1):
            try:
                extra[deck.sha256] = future.result()
            except LLMUnavailableError as exc:
                warnings.append(f"{deck.filename}: {exc}")
            progress("Model deck extraction", index / max(len(decks), 1), deck.filename)
    return extra


def run_screen(batch: PreparedBatch, profile: InvestorProfile, cfg: ScreeningConfig, *,
               overrides: list[AnalystOverride] | None = None, settings: Settings | None = None,
               use_llm: bool = False, progress: Progress | None = None) -> ScreeningRun:
    progress = progress or _noop
    settings = settings or get_settings()
    warnings = list(batch.warnings)
    enabled, filter_warnings = profile.criteria.effective_hard_filters(has_portfolio=bool(profile.portfolio))
    warnings.extend(filter_warnings)

    tables = [(t, batch.mappings[t.label]) for t in batch.tables if t.label in batch.selected_tables]
    client = _llm_client(settings, warnings) if use_llm else None
    stages: list[str] = []
    extra: dict = {}
    if client and batch.decks:
        extra = _llm_deck_observations(batch.decks, cfg, client, warnings, progress)
        stages.append(f"deck extraction ({len(extra)} decks)")
    build = build_records(tables, batch.decks, cfg, extra_deck_obs=extra,
                          progress=lambda i, n, name: progress("Extracting companies", i / max(n, 1), name))
    records = build.records
    warnings.extend(build.warnings)

    progress("Detecting duplicates", 0.0, "")
    detect_duplicates(records, cfg.duplicates)
    if client:
        from app.services.llm_analysis import classify_records

        stage = classify_records(records, client, cfg, progress)
        warnings.extend(stage.warnings)
        stages.append(f"company classification ({stage.applied} of {stage.requested} applied)")
    for record in records:
        check_record(record, cfg)
    portfolio_profiles = build_portfolio_profiles(profile.portfolio)

    results = []
    total = len(records)
    for index, record in enumerate(records, start=1):
        try:
            results.append(screen_record(record, profile, cfg, enabled, portfolio_profiles))
        except Exception as exc:  # noqa: BLE001 - one company must not stop the batch
            LOGGER.exception("Screening failed for %s", record.record_id)
            results.append(failed_result(record, f"screening error ({exc.__class__.__name__})"))
        if index % 20 == 0 or index == total:
            progress("Screening companies", index / max(total, 1), record.name)

    batch_anomalies = [a for t in batch.tables for a in t.anomalies]
    batch_anomalies.extend(Anomaly(code="FILE_ERROR", severity=Severity.ERROR, message=e) for e in batch.errors)
    manifest = RunManifest(
        app_version=APP_VERSION,
        config_fingerprint=cfg.fingerprint(),
        criteria_fingerprint=profile.criteria.fingerprint(),
        input_files=[{"name": f.display_name, "sha256": f.sha256, "bytes": f.size} for f in batch.files],
        source_system=", ".join(sorted({batch.source_systems[t.label] for t, _m in tables})) or
        ("Pitch decks" if batch.decks else None),
        column_mapping=[m for t, mapping in tables for m in mapping],
        llm_used=bool(client),
        llm_model=client.model if client else None,
        llm_stages=stages,
        methodology=METHODOLOGY + [f"Hard filters enforced: {', '.join(sorted(f.value for f in enabled)) or 'none'}"],
    )
    run = ScreeningRun(manifest=manifest, investor=profile, config=cfg.model_dump(mode="json"), records=records,
                       results=results, summary=summarize(records, results, cfg), overrides=list(overrides or []),
                       warnings=list(dict.fromkeys(warnings)), batch_anomalies=batch_anomalies)
    run = refresh_run(run, cfg)
    if client:
        from app.services.llm_analysis import write_narratives

        stage = write_narratives(run, client, progress)
        run.warnings.extend(w for w in stage.warnings if w not in run.warnings)
        run.manifest.llm_stages.append(f"report narrative ({stage.applied} of {stage.requested} companies)")
    return run


def render_outputs(run: ScreeningRun, cfg: ScreeningConfig) -> dict[str, bytes]:
    """All downloadable documents for the run's current state."""
    from app.reports.excel_report import render_csv, render_xlsx
    from app.reports.json_report import render_json
    from app.reports.pdf_report import render_pdf

    return {"pdf": render_pdf(run), "xlsx": render_xlsx(run), "csv": render_csv(run),
            "json": render_json(run, cfg)}


def deliver_results(run: ScreeningRun, cfg: ScreeningConfig, settings: Settings | None = None,
                    files: dict[str, bytes] | None = None):
    """Email this generation of the run to the configured inbox (once per generation). Never raises."""
    from app.services.notifications import already_sent, send_results_email

    settings = settings or get_settings()
    if already_sent(run):
        return run.notifications[-1]
    try:
        files = files if files is not None else render_outputs(run, cfg)
    except Exception as exc:  # noqa: BLE001 - reporting problems must not fail the screen
        LOGGER.exception("Could not render documents for the results email")
        files = {}
        run.warnings.append(f"Documents could not be rendered for the results email ({exc.__class__.__name__}).")
    return send_results_email(run, files, settings=settings)


def refresh_run(run: ScreeningRun, cfg: ScreeningConfig) -> ScreeningRun:
    """Apply overrides, re-rank and re-summarize. No file is re-read and no score is recomputed."""
    warnings = apply_overrides(run.results, run.records, run.overrides, cfg)
    run.results = rank_results(run.results)
    previous = run.summary
    run.summary = summarize(run.records, run.results, cfg)
    # The model's next-action text quotes batch counts; keep it only while those counts still hold.
    if previous.ai_recommended_action and previous.priority_counts == run.summary.priority_counts:
        run.summary.ai_recommended_action = previous.ai_recommended_action
    for warning in warnings:
        if warning not in run.warnings:
            run.warnings.append(warning)
    return run
