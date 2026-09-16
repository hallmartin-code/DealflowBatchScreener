"""Shared fixtures. All data is synthetic."""

from __future__ import annotations

import csv
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "sample_data"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DBS_LOG_LEVEL", "WARNING")
# Tests never call the real API, even when a local .env enables it.
os.environ["DBS_LLM_ENABLED"] = "false"
os.environ["DBS_NOTIFY_ENABLED"] = "false"
os.environ.pop("DBS_APP_PASSWORD", None)
os.environ["DBS_PUBLIC_DEPLOYMENT"] = "false"

from app.config import load_config  # noqa: E402
from app.extraction.records import finalize_record  # noqa: E402
from app.models.company import CompanyRecord, Observation, SourceEvidence  # noqa: E402
from app.models.enums import ConfidenceLevel, HardFilterType, SourceType  # noqa: E402
from app.models.investor import InvestmentCriteria, InvestorProfile  # noqa: E402
from app.pipeline import UploadedFile, load_profile, prepare_batch, run_screen  # noqa: E402

REQUIRED = ["synthetic_companies.csv", "pipedrive_export_120.xlsx", "dealum_export.csv", "decks.zip",
            "portfolio.csv", "investor_acceptance.json"]


def pytest_sessionstart(session) -> None:  # noqa: ARG001
    if not all((SAMPLES / name).is_file() for name in REQUIRED):
        subprocess.run([sys.executable, str(SAMPLES / "generate_samples.py")], check=True)


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture
def acceptance_profile() -> InvestorProfile:
    return load_profile((SAMPLES / "investor_acceptance.json").read_bytes())


def acceptance_criteria(**changes) -> InvestmentCriteria:
    base = dict(
        preferred_sectors=["B2B Software"], excluded_sectors=["Biotech / Therapeutics", "Medical Devices"],
        preferred_stages=["Seed", "Series A"], min_raise=1e6, max_raise=5e6, min_check=2.5e5, max_check=1e6,
        geographic_focus=["United States"], traction_required=True, customer_type_preference=["B2B"],
        hard_filters=[HardFilterType.SECTOR, HardFilterType.EXCLUDED_SECTOR, HardFilterType.STAGE,
                      HardFilterType.GEOGRAPHY, HardFilterType.RAISE_RANGE, HardFilterType.CHECK_SIZE,
                      HardFilterType.TRACTION],
    )
    base.update(changes)
    return InvestmentCriteria(**base)


@pytest.fixture
def criteria() -> InvestmentCriteria:
    return acceptance_criteria()


def make_record(cfg, record_id: str = "C0001", name: str = "Acme", *, strength=ConfidenceLevel.HIGH_CONFIDENCE,
                source: SourceType = SourceType.CRM_FIELD, **values) -> CompanyRecord:
    """A finalized record built from normalized values (all from one source)."""
    record = CompanyRecord(record_id=record_id, name=name)
    obs: dict[str, list[Observation]] = {"name": [Observation(
        original=name, normalized=name, strength=ConfidenceLevel.HIGH_CONFIDENCE,
        source=SourceEvidence(source_type=SourceType.CRM_FIELD, locator="test"))]}
    for key, value in values.items():
        obs[key] = [Observation(original=str(value), normalized=value, strength=strength,
                                unit="USD" if isinstance(value, float) else None,
                                source=SourceEvidence(source_type=source, source_file="test.csv", locator=key))]
    finalize_record(record, obs, cfg)
    return record


def good_company(cfg, **overrides) -> CompanyRecord:
    values = dict(sector=["B2B Software"], customer_type=["B2B"], stage="Seed", amount_raising=3e6,
                  amount_committed=5e5, headquarters={"country": "United States", "region": "North America",
                                                       "state": "TX", "city": "austin"},
                  arr=1.2e6, customers=40, description="Workflow automation software for finance teams.",
                  market_size=5e9, valuation=12e6)
    values.update(overrides)
    values = {k: v for k, v in values.items() if v is not None}
    return make_record(cfg, **values)


def csv_bytes(rows: list[dict[str, object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def synthetic_rows(count: int, seed: int = 7) -> list[dict[str, object]]:
    import random

    rng = random.Random(seed)
    sectors = ["B2B SaaS", "Fintech", "Consumer app", "Biotech", "Cybersecurity", "Climate tech", "Hardware"]
    stages = ["Pre-seed", "Seed", "Series A", "Series B", ""]
    places = ["Austin, TX", "Boston, MA", "Toronto, Canada", "London, UK", "Denver, CO", ""]
    rows = []
    for i in range(count):
        rows.append({
            "Company": f"Company {i:04d} {rng.choice(['Labs', 'Works', 'Systems', 'Analytics'])}",
            "Website": f"company{i:04d}.com",
            "Description": f"Software platform number {i} for {rng.choice(['banks', 'hospitals', 'retailers'])}.",
            "Sector": rng.choice(sectors),
            "Stage": rng.choice(stages),
            "Location": rng.choice(places),
            "Round Size": rng.choice(["$1.5M", "$3M", "$4M", "$8M", "", "$500K"]),
            "ARR": rng.choice(["$400K", "$1.2M", "Pre-revenue", ""]),
            "Customers": rng.choice(["", "12", "40"]),
        })
    return rows


def screen_bytes(cfg, profile: InvestorProfile, files: list[tuple[str, bytes]], confirm: bool = True):
    batch = prepare_batch([UploadedFile(n, d) for n, d in files], cfg)
    if confirm:
        for mapping in batch.mappings.values():
            for entry in mapping:
                if entry.target_field:
                    entry.method = "user"
    return batch, run_screen(batch, profile, cfg)


@pytest.fixture(scope="session")
def sample_run():
    """Screen of the 26 hand-built companies plus the four synthetic decks."""
    cfg = load_config()
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    _batch, run = screen_bytes(cfg, profile, [
        ("synthetic_companies.csv", (SAMPLES / "synthetic_companies.csv").read_bytes()),
        ("decks.zip", (SAMPLES / "decks.zip").read_bytes()),
    ])
    return run


@pytest.fixture(scope="session")
def acceptance_run():
    cfg = load_config()
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    batch, run = screen_bytes(cfg, profile, [
        ("pipedrive_export_120.xlsx", (SAMPLES / "pipedrive_export_120.xlsx").read_bytes())])
    return batch, run
