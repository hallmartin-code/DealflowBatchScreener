"""PDF deck reader: page-by-page text and tables with PyMuPDF, preserving page numbers."""

from __future__ import annotations

import contextlib
import io
from pathlib import Path

import pymupdf

from app.errors import IngestError
from app.ingestion.documents import DeckDocument, DeckPage
from app.utils.logging import get_logger
from app.utils.text import normalize_text

LOGGER = get_logger(__name__)

#: Table detection is slow; skip it on very long documents.
MAX_TABLE_PAGES = 60


def _first_line(text: str) -> str | None:
    return next((line.strip()[:200] for line in text.split("\n") if line.strip()), None)


def _page_tables(page: pymupdf.Page) -> list[str]:
    rows: list[str] = []
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            finder = page.find_tables()
    except Exception:  # noqa: BLE001 - best effort
        return rows
    for table in finder.tables:
        try:
            data = table.extract()
        except Exception:  # noqa: BLE001
            continue
        for row in data:
            cells = [" ".join(str(c).split()) for c in row if c not in (None, "")]
            if len(cells) >= 2:
                rows.append(" | ".join(cells))
    return rows


def read_pdf(path: Path, *, display_name: str, sha256: str) -> DeckDocument:
    try:
        document = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001 - PyMuPDF raises generic errors for malformed files
        raise IngestError(
            f"{display_name} could not be opened as a PDF ({exc.__class__.__name__}). "
            "The file may be corrupt or truncated."
        ) from exc
    with document:
        if document.needs_pass:
            raise IngestError(f"{display_name} is password-protected.")
        if document.page_count == 0:
            raise IngestError(f"{display_name} contains no pages.")
        pages: list[DeckPage] = []
        failed: list[int] = []
        for number in range(1, document.page_count + 1):
            try:
                page = document[number - 1]
                text = normalize_text(page.get_text("text"))
                tables = _page_tables(page) if document.page_count <= MAX_TABLE_PAGES else []
            except Exception:  # noqa: BLE001 - one bad page must not sink the deck
                failed.append(number)
                text, tables = "", []
            tables = [row for row in tables if row not in text]
            pages.append(DeckPage(number=number, title=_first_line(text), text=text, tables=tables))
    doc = DeckDocument(filename=display_name, sha256=sha256, source_format="pdf", pages=pages)
    if failed:
        doc.warnings.append(f"{len(failed)} page(s) could not be read: {', '.join(map(str, failed[:10]))}.")
    if doc.is_scanned:
        doc.warnings.append("Most pages have no extractable text (scanned or image-only deck); "
                            "values may be missing. Enable model extraction or request a text PDF.")
    LOGGER.info("Parsed PDF: %d pages, %d low-text pages", doc.page_count, len(doc.low_text_pages))
    return doc
