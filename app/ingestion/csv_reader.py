"""CSV/TSV reader with encoding and delimiter detection, and shared table QC."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from app.errors import IngestError
from app.extraction.normalization import is_formula_error
from app.ingestion.documents import ImportedTable
from app.models.company import Anomaly
from app.models.enums import Severity
from app.utils.text import clean_cell

ENCODINGS = ("utf-8-sig", "utf-16", "cp1252", "latin-1")
HEADER_SCAN_ROWS = 10


def _decode(data: bytes, name: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for encoding in ENCODINGS:
        if encoding == "utf-16":
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise IngestError(f"{name}: could not determine the text encoding.")


def _looks_like_data(cell: str) -> bool:
    stripped = cell.replace(",", "").replace("$", "").replace("%", "").replace(".", "", 1).strip()
    return stripped.lstrip("-").isdigit()


def find_header_row(grid: list[list[str | None]]) -> int:
    """Index of the first row that looks like a header (mostly non-numeric text, well filled)."""
    width = max((len(r) for r in grid[:HEADER_SCAN_ROWS]), default=0)
    for index, row in enumerate(grid[:HEADER_SCAN_ROWS]):
        cells = [c for c in row if c]
        if len(cells) < max(2, int(width * 0.5)):
            continue
        text_cells = [c for c in cells if not _looks_like_data(c)]
        if len(text_cells) >= 0.7 * len(cells):
            return index
    return 0


def build_table(grid: list[list[str | None]], *, filename: str, sha256: str, sheet: str | None,
                max_rows: int) -> ImportedTable:
    """Turn a raw cell grid into an ImportedTable with header detection and QC anomalies."""
    grid = [row for row in grid if any(c for c in row)] if grid else []
    if not grid:
        raise IngestError(f"{filename}{f' [{sheet}]' if sheet else ''} is empty.")
    anomalies: list[Anomaly] = []
    warnings: list[str] = []
    header_index = find_header_row(grid)
    if header_index:
        warnings.append(f"Skipped {header_index} row(s) above the header row.")
    header = grid[header_index]
    data_rows = grid[header_index + 1:]
    width = max(len(header), max((len(r) for r in data_rows), default=0))

    header_cells = [c for c in header if c]
    if header_cells and sum(_looks_like_data(c) for c in header_cells) > len(header_cells) / 2:
        anomalies.append(Anomaly(code="MISSING_HEADERS", severity=Severity.ERROR,
                                 message="The first row looks like data, not column headers. "
                                         "Add a header row so fields can be mapped."))

    columns: list[str] = []
    seen: dict[str, int] = {}
    for i in range(width):
        name = (header[i] if i < len(header) else None) or ""
        name = " ".join(name.split())
        if not name:
            name = f"Column {i + 1}"
            if any(r[i] if i < len(r) else None for r in data_rows):
                anomalies.append(Anomaly(code="MISSING_HEADER", field=name,
                                         message=f"Column {i + 1} has data but no header."))
        key = name.lower()
        if key in seen:
            seen[key] += 1
            anomalies.append(Anomaly(code="DUPLICATE_COLUMN", field=name,
                                     message=f"Column '{name}' appears more than once; "
                                             f"occurrence {seen[key]} renamed '{name} ({seen[key]})'."))
            name = f"{name} ({seen[key]})"
        else:
            seen[key] = 1
        columns.append(name)

    if len(data_rows) > max_rows:
        warnings.append(f"Only the first {max_rows:,} of {len(data_rows):,} rows were imported.")
        data_rows = data_rows[:max_rows]

    rows: list[dict[str, str | None]] = []
    formula_errors: dict[str, int] = {}
    for raw in data_rows:
        row = {col: (raw[i] if i < len(raw) else None) for i, col in enumerate(columns)}
        for col, value in row.items():
            if value and is_formula_error(value):
                formula_errors[col] = formula_errors.get(col, 0) + 1
        rows.append(row)
    for col, count in formula_errors.items():
        anomalies.append(Anomaly(code="FORMULA_ERROR", field=col,
                                 message=f"{count} cell(s) in '{col}' contain spreadsheet errors (e.g. #REF!)."))
    if not rows:
        raise IngestError(f"{filename}{f' [{sheet}]' if sheet else ''} has a header row but no data rows.")
    return ImportedTable(filename=filename, sha256=sha256, sheet=sheet, columns=columns, rows=rows,
                         header_row=header_index, warnings=warnings, anomalies=anomalies)


def read_csv(path: Path, *, display_name: str, sha256: str, max_rows: int) -> ImportedTable:
    data = path.read_bytes()
    text = _decode(data, display_name)
    if not text.strip():
        raise IngestError(f"{display_name} is empty.")
    delimiter = "\t" if path.suffix.lower() == ".tsv" else None
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    try:
        # csv.reader keeps ragged rows (preamble lines, trailing cells) that pandas would drop.
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        grid = [[clean_cell(v) for v in row] for row in reader]
    except csv.Error as exc:
        raise IngestError(f"{display_name} could not be parsed as CSV ({exc}).") from exc
    return build_table(grid, filename=display_name, sha256=sha256, sheet=None, max_rows=max_rows)
