"""XLSX/XLS reader. Every non-empty sheet becomes an ImportedTable.

XLSX is read with openpyxl directly (cached formula values, never recalculated) because pandas
turns error cells such as ``#REF!`` into blanks; keeping them lets the table QC flag them.
Legacy XLS goes through pandas/xlrd.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

from app.errors import IngestError
from app.ingestion.csv_reader import build_table
from app.ingestion.documents import ImportedTable
from app.utils.logging import get_logger
from app.utils.text import clean_cell

LOGGER = get_logger(__name__)


def _cell(value: object) -> str | None:
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return clean_cell(value)


def _xlsx_grids(path: Path, max_rows: int) -> dict[str, list[list[str | None]]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        grids: dict[str, list[list[str | None]]] = {}
        for sheet in workbook.worksheets:
            grid: list[list[str | None]] = []
            # +20 leaves room for preamble rows above the header.
            for row in sheet.iter_rows(values_only=True, max_row=max_rows + 20):
                grid.append([_cell(v) for v in row])
            grids[sheet.title] = grid
        return grids
    finally:
        workbook.close()


def _xls_grids(path: Path) -> dict[str, list[list[str | None]]]:
    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine="xlrd")
    return {str(name): [[_cell(v) for v in row] for row in frame.itertuples(index=False, name=None)]
            for name, frame in sheets.items()}


def read_excel(path: Path, *, display_name: str, sha256: str, max_rows: int) -> list[ImportedTable]:
    try:
        grids = _xls_grids(path) if path.suffix.lower() == ".xls" else _xlsx_grids(path, max_rows)
    except Exception as exc:  # noqa: BLE001 - engines raise heterogeneous errors
        raise IngestError(
            f"{display_name} could not be opened as a spreadsheet ({exc.__class__.__name__}). "
            "It may be corrupt, password-protected, or saved in an unsupported format."
        ) from exc
    tables: list[ImportedTable] = []
    errors: list[str] = []
    for sheet_name, grid in grids.items():
        if not any(any(c for c in row) for row in grid):
            continue
        try:
            tables.append(build_table(grid, filename=display_name, sha256=sha256, sheet=sheet_name,
                                      max_rows=max_rows))
        except IngestError as exc:
            errors.append(str(exc))
    if not tables:
        raise IngestError(errors[0] if errors else f"{display_name} contains no data.")
    for table in tables:
        table.warnings.extend(errors)
    LOGGER.info("Read %s: %d sheet(s)", display_name, len(tables))
    return tables
