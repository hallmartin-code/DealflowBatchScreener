"""Dispatch validated files (including ZIP members) to the right reader, with caching.

A failure in one file is recorded and never stops the others.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from app.config import Limits
from app.errors import ScreenerError
from app.ingestion.csv_reader import read_csv
from app.ingestion.documents import DeckDocument, ImportedTable
from app.ingestion.excel_reader import read_excel
from app.ingestion.pdf_reader import read_pdf
from app.ingestion.pptx_reader import read_legacy_ppt, read_pptx
from app.utils.logging import get_logger
from app.utils.validation import ValidatedFile, safe_extract_zip

LOGGER = get_logger(__name__)

#: Parsed-document cache keyed by content hash, so re-running a screen never re-parses a file.
_DECK_CACHE: dict[str, DeckDocument] = {}
_TABLE_CACHE: dict[tuple[str, int], list[ImportedTable]] = {}
MAX_CACHE_ENTRIES = 2000


@dataclass
class IngestResult:
    tables: list[ImportedTable] = field(default_factory=list)
    decks: list[DeckDocument] = field(default_factory=list)
    files: list[ValidatedFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def clear_cache() -> None:
    _DECK_CACHE.clear()
    _TABLE_CACHE.clear()


def _read_deck(file: ValidatedFile) -> DeckDocument:
    cached = _DECK_CACHE.get(file.sha256)
    if cached is not None:
        return DeckDocument(filename=file.display_name, sha256=cached.sha256,
                            source_format=cached.source_format, pages=cached.pages,
                            warnings=list(cached.warnings))
    if file.extension == ".pdf":
        doc = read_pdf(file.path, display_name=file.display_name, sha256=file.sha256)
    elif file.extension == ".pptx":
        doc = read_pptx(file.path, display_name=file.display_name, sha256=file.sha256)
    else:
        doc = read_legacy_ppt(file.path, display_name=file.display_name, sha256=file.sha256)
    if len(_DECK_CACHE) < MAX_CACHE_ENTRIES:
        _DECK_CACHE[file.sha256] = doc
    return doc


def _read_table(file: ValidatedFile, max_rows: int) -> list[ImportedTable]:
    key = (file.sha256, max_rows)
    cached = _TABLE_CACHE.get(key)
    if cached is not None:
        return cached
    if file.extension in {".csv", ".tsv"}:
        tables = [read_csv(file.path, display_name=file.display_name, sha256=file.sha256, max_rows=max_rows)]
    else:
        tables = read_excel(file.path, display_name=file.display_name, sha256=file.sha256, max_rows=max_rows)
    if len(_TABLE_CACHE) < MAX_CACHE_ENTRIES:
        _TABLE_CACHE[key] = tables
    return tables


def ingest_files(files: list[ValidatedFile], limits: Limits, workspace,
                 progress: Callable[[int, int, str], None] | None = None) -> IngestResult:
    result = IngestResult()
    queue: list[ValidatedFile] = []
    for file in files:
        if file.kind == "archive":
            try:
                members, warnings = safe_extract_zip(file, limits, workspace)
            except ScreenerError as exc:
                result.errors.append(str(exc))
                continue
            result.warnings.extend(warnings)
            queue.extend(members)
        elif file.kind in {"spreadsheet", "deck"}:
            queue.append(file)
    seen: set[str] = set()
    for index, file in enumerate(queue, start=1):
        if progress:
            progress(index, len(queue), file.display_name)
        if file.sha256 in seen:
            result.warnings.append(f"{file.display_name} is an exact copy of another uploaded file; skipped.")
            continue
        seen.add(file.sha256)
        result.files.append(file)
        try:
            if file.kind == "deck":
                result.decks.append(_read_deck(file))
            else:
                result.tables.extend(_read_table(file, limits.max_rows))
        except ScreenerError as exc:
            result.errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - one corrupt file must not end the batch
            LOGGER.exception("Unexpected error reading %s", file.display_name)
            result.errors.append(f"{file.display_name}: unexpected read error ({exc.__class__.__name__}).")
    return result
