"""Upload safety: extension + magic-byte validation, size limits, safe ZIP handling,
and a per-run temporary workspace that is removed afterwards."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.config import Limits
from app.errors import UnsupportedFormatError, ValidationFailure
from app.utils.text import sanitize_filename

SPREADSHEET_EXT = {".csv", ".xlsx", ".xls", ".tsv"}
DECK_EXT = {".pdf", ".pptx", ".ppt"}
ARCHIVE_EXT = {".zip"}
JSON_EXT = {".json"}
ALLOWED_EXT = SPREADSHEET_EXT | DECK_EXT | ARCHIVE_EXT | JSON_EXT

_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@dataclass(frozen=True)
class ValidatedFile:
    path: Path
    display_name: str
    extension: str
    sha256: str
    size: int

    @property
    def kind(self) -> str:
        if self.extension in SPREADSHEET_EXT:
            return "spreadsheet"
        if self.extension in DECK_EXT:
            return "deck"
        if self.extension in ARCHIVE_EXT:
            return "archive"
        return "json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_signature(data: bytes, extension: str, name: str) -> None:
    """Reject files whose content does not match their extension."""
    if not data or not data.strip():
        raise ValidationFailure(f"{name} is empty.")
    head = data[:8]
    if extension == ".pdf":
        if b"%PDF" not in data[:1024]:
            raise ValidationFailure(f"{name} does not look like a PDF (missing %PDF header).")
    elif extension in {".xlsx", ".pptx", ".zip"}:
        if not head.startswith(_ZIP_MAGIC):
            raise ValidationFailure(f"{name} is not a valid {extension} file (bad container signature).")
    elif extension in {".xls", ".ppt"}:
        if not head.startswith(_OLE_MAGIC):
            raise ValidationFailure(f"{name} is not a valid legacy Office {extension} file.")
    elif extension in {".csv", ".tsv", ".json"}:
        sample = data[:4096]
        is_utf16 = sample.startswith((b"\xff\xfe", b"\xfe\xff"))
        if b"\x00" in sample and not is_utf16:
            raise ValidationFailure(f"{name} contains binary data and is not a text {extension} file.")


def validate_upload(name: str, data: bytes, limits: Limits, workspace: Path) -> ValidatedFile:
    """Validate raw upload bytes and write them under ``workspace`` with a sanitized name."""
    safe = sanitize_filename(name)
    extension = Path(safe).suffix.lower()
    if extension not in ALLOWED_EXT:
        raise UnsupportedFormatError(
            f"{name}: unsupported file type '{extension or 'none'}'. "
            "Upload CSV, XLSX, PDF, PPT/PPTX, ZIP, or a criteria/overrides JSON."
        )
    if len(data) > limits.max_file_mb * 1024 * 1024:
        raise ValidationFailure(f"{name} exceeds the {limits.max_file_mb:g} MB file-size limit.")
    check_signature(data, extension, name)
    digest = sha256_bytes(data)
    target = workspace / f"{digest[:12]}_{safe}"
    target.write_bytes(data)
    display = name.replace("\\", "/").split("/")[-1]
    return ValidatedFile(target, display, extension, digest, len(data))


def safe_extract_zip(archive: ValidatedFile, limits: Limits,
                     workspace: Path) -> tuple[list[ValidatedFile], list[str]]:
    """Extract supported members of a ZIP safely. Returns (files, warnings)."""
    files: list[ValidatedFile] = []
    warnings: list[str] = []
    try:
        zf = zipfile.ZipFile(archive.path)
    except zipfile.BadZipFile as exc:
        raise ValidationFailure(f"{archive.display_name} is not a readable ZIP archive.") from exc
    with zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) > limits.max_zip_members:
            raise ValidationFailure(
                f"{archive.display_name} has {len(members)} files; the limit is {limits.max_zip_members}."
            )
        total = sum(m.file_size for m in members)
        if total > limits.max_zip_uncompressed_mb * 1024 * 1024:
            raise ValidationFailure(
                f"{archive.display_name} expands beyond the allowed size (possible ZIP bomb)."
            )
        out_dir = workspace / f"zip_{archive.sha256[:8]}"
        out_dir.mkdir(exist_ok=True)
        for member in members:
            pure = PurePosixPath(member.filename.replace("\\", "/"))
            if pure.is_absolute() or ".." in pure.parts:
                warnings.append(f"Skipped unsafe path in ZIP: {member.filename}")
                continue
            if pure.name.startswith(("._", "~$")) or "__MACOSX" in pure.parts:
                continue
            ext = pure.suffix.lower()
            if ext not in SPREADSHEET_EXT | DECK_EXT:
                warnings.append(f"Skipped unsupported file in ZIP: {pure.name}")
                continue
            if member.file_size > limits.max_file_mb * 1024 * 1024:
                warnings.append(f"Skipped {pure.name}: exceeds the file-size limit.")
                continue
            try:
                files.append(validate_upload(pure.name, zf.read(member), limits, out_dir))
            except (ValidationFailure, UnsupportedFormatError) as exc:
                warnings.append(str(exc))
    if not files:
        warnings.append(f"{archive.display_name} contained no supported spreadsheets or decks.")
    return files, warnings


@contextmanager
def temporary_workspace(prefix: str = "dbs-") -> Iterator[Path]:
    """A private temporary directory that is always deleted."""
    path = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
