from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook

from app.errors import IngestError, UnsupportedFormatError, ValidationFailure
from app.ingestion import pptx_reader
from app.ingestion.zip_reader import ingest_files
from app.pipeline import UploadedFile, prepare_batch
from app.utils.validation import temporary_workspace, validate_upload
from tests.conftest import SAMPLES


def _read(cfg, name: str, data: bytes):
    return prepare_batch([UploadedFile(name, data)], cfg)


def test_empty_file_is_rejected(cfg):
    batch = _read(cfg, "empty.csv", b"")
    assert batch.errors and "empty" in batch.errors[0]


def test_corrupted_pdf_is_reported_without_crashing(cfg):
    batch = _read(cfg, "broken.pdf", b"%PDF-1.4\n garbage without objects")
    assert batch.errors and not batch.decks


def test_extension_content_mismatch_is_rejected(cfg):
    batch = _read(cfg, "deck.pptx", b"not a zip file at all")
    assert batch.errors and "not a valid .pptx" in batch.errors[0]


def test_unsupported_type_is_rejected(cfg):
    batch = _read(cfg, "notes.docx", b"PK\x03\x04....")
    assert "unsupported file type" in batch.errors[0]


def test_file_size_limit(cfg):
    limits = cfg.limits.model_copy(update={"max_file_mb": 0.001})
    with temporary_workspace() as ws, pytest.raises(ValidationFailure):
        validate_upload("big.csv", b"a,b\n" + b"1,2\n" * 2000, limits, ws)


def test_legacy_ppt_without_libreoffice_gives_actionable_error(cfg, monkeypatch):
    monkeypatch.setattr(pptx_reader, "find_soffice", lambda: None)
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600
    batch = _read(cfg, "old.ppt", ole)
    assert batch.errors and ".pptx" in batch.errors[0]
    with pytest.raises(UnsupportedFormatError):
        pptx_reader.read_legacy_ppt(SAMPLES / "portfolio.csv", display_name="old.ppt", sha256="x")


def test_missing_and_duplicate_headers_are_flagged(cfg):
    data = b"Company,Stage,Stage,\nAcme,Seed,Series A,extra\n"
    batch = _read(cfg, "dups.csv", data)
    table = batch.tables[0]
    codes = {a.code for a in table.anomalies}
    assert {"DUPLICATE_COLUMN", "MISSING_HEADER"} <= codes
    assert "Stage (2)" in table.columns


def test_headerless_file_is_flagged(cfg):
    data = b"100,200,300\n1,2,3\n4,5,6\n"
    batch = _read(cfg, "numbers.csv", data)
    assert any(a.code == "MISSING_HEADERS" for a in batch.tables[0].anomalies)


def test_formula_errors_in_xlsx_are_flagged(cfg):
    wb = Workbook()
    ws = wb.active
    ws.append(["Company", "ARR"])
    ws.append(["Acme", "#REF!"])
    ws.append(["Beta", "$1M"])
    buffer = io.BytesIO()
    wb.save(buffer)
    batch = _read(cfg, "errors.xlsx", buffer.getvalue())
    assert any(a.code == "FORMULA_ERROR" for a in batch.tables[0].anomalies)


def test_preamble_rows_above_header_are_skipped(cfg):
    data = b"Pipeline export\n\nCompany,Stage,Round Size\nAcme,Seed,$2M\n"
    table = _read(cfg, "pre.csv", data).tables[0]
    assert table.columns == ["Company", "Stage", "Round Size"]
    assert table.rows[0]["Company"] == "Acme"


def test_semicolon_csv_and_cp1252_encoding(cfg):
    data = "Company;Stage;Description\nCafé Labs;Seed;Déjà vu software\n".encode("cp1252")
    table = _read(cfg, "semi.csv", data).tables[0]
    assert table.rows[0]["Company"] == "Café Labs"


def test_zip_with_path_traversal_and_unsupported_members(cfg):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("../evil.csv", "Company\nX\n")
        zf.writestr("notes.txt", "hello")
        zf.writestr("ok/companies.csv", "Company,Stage\nAcme,Seed\n")
    batch = _read(cfg, "bundle.zip", buffer.getvalue())
    assert len(batch.tables) == 1
    assert any("unsafe path" in w for w in batch.warnings)
    assert any("unsupported file" in w for w in batch.warnings)


def test_decks_from_zip_are_read_page_by_page(cfg):
    batch = _read(cfg, "decks.zip", (SAMPLES / "decks.zip").read_bytes())
    assert len(batch.decks) == 4
    stackwise = next(d for d in batch.decks if d.filename.startswith("Stackwise"))
    assert stackwise.page_count == 7
    assert "ARR" in stackwise.pages[3].text


def test_one_bad_file_does_not_stop_others(cfg):
    good = (SAMPLES / "synthetic_companies.csv").read_bytes()
    batch = prepare_batch([UploadedFile("bad.pdf", b"%PDF broken"), UploadedFile("good.csv", good)], cfg)
    assert batch.errors and batch.tables


def test_identical_files_are_read_once(cfg):
    good = (SAMPLES / "synthetic_companies.csv").read_bytes()
    batch = prepare_batch([UploadedFile("a.csv", good), UploadedFile("b.csv", good)], cfg)
    assert len(batch.tables) == 1
    assert any("exact copy" in w for w in batch.warnings)


def test_ingest_errors_are_explainable(cfg):
    with temporary_workspace() as ws:
        file = validate_upload("x.csv", b"only_header\n", cfg.limits, ws)
        result = ingest_files([file], cfg.limits, ws)
    assert result.errors and "no data rows" in result.errors[0]
    assert isinstance(IngestError("x"), Exception)
