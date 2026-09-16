"""In-memory representations of imported files (never mutated after reading)."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models.company import Anomaly

LOW_TEXT_CHARS = 40


@dataclass
class ImportedTable:
    """One spreadsheet sheet. Cell values are preserved as text exactly as read."""

    filename: str
    sha256: str
    sheet: str | None
    columns: list[str]
    rows: list[dict[str, str | None]]
    header_row: int = 0
    warnings: list[str] = field(default_factory=list)
    anomalies: list[Anomaly] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.filename} [{self.sheet}]" if self.sheet else self.filename

    def sample(self, column: str, limit: int = 3) -> list[str]:
        values: list[str] = []
        for row in self.rows:
            value = row.get(column)
            if value:
                values.append(value)
                if len(values) >= limit:
                    break
        return values

    def fill_rate(self, column: str) -> float:
        if not self.rows:
            return 0.0
        return sum(1 for r in self.rows if r.get(column)) / len(self.rows)


@dataclass
class DeckPage:
    number: int
    title: str | None
    text: str
    notes: str | None = None
    tables: list[str] = field(default_factory=list)

    @property
    def content(self) -> str:
        parts = [self.text]
        if self.tables:
            parts.append("\n".join(self.tables))
        if self.notes:
            parts.append(self.notes)
        return "\n".join(p for p in parts if p)


@dataclass
class DeckDocument:
    filename: str
    sha256: str
    source_format: str
    pages: list[DeckPage]
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def low_text_pages(self) -> list[int]:
        return [p.number for p in self.pages if len(p.content.strip()) < LOW_TEXT_CHARS]

    @property
    def full_text(self) -> str:
        return "\n\n".join(f"[Slide {p.number}]\n{p.content}" for p in self.pages)

    @property
    def is_scanned(self) -> bool:
        return self.page_count > 0 and len(self.low_text_pages) / self.page_count > 0.6
