"""Large batches, fault isolation and caching."""

from __future__ import annotations

import time

from app.ingestion import zip_reader
from app.models.enums import Priority
from app.pipeline import UploadedFile, load_profile, prepare_batch, run_screen
from app.screening import engine
from tests.conftest import SAMPLES, csv_bytes, synthetic_rows


def test_thousand_company_batch_is_fast(cfg):
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    data = csv_bytes(synthetic_rows(1000))
    started = time.perf_counter()
    batch = prepare_batch([UploadedFile("big.csv", data)], cfg)
    run = run_screen(batch, profile, cfg)
    elapsed = time.perf_counter() - started
    assert len(run.results) == 1000
    assert elapsed < 60, f"1,000 companies took {elapsed:.1f}s"


def test_one_failing_company_does_not_stop_the_batch(cfg, monkeypatch):
    profile = load_profile((SAMPLES / "investor_acceptance.json").read_bytes())
    original = engine.screen_record
    calls = {"n": 0}

    def flaky(record, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("boom")
        return original(record, *args, **kwargs)

    monkeypatch.setattr("app.pipeline.screen_record", flaky)
    batch = prepare_batch([UploadedFile("s.csv", csv_bytes(synthetic_rows(10)))], cfg)
    run = run_screen(batch, profile, cfg)
    assert len(run.results) == 10
    failed = [r for r in run.results if any("PROCESSING ERROR" in f for f in r.diligence_flags)]
    assert len(failed) == 1 and failed[0].classification == Priority.HOLD
    assert run.summary.processing_errors == 1


def test_parsed_files_are_cached(cfg, monkeypatch):
    zip_reader.clear_cache()
    data = (SAMPLES / "decks.zip").read_bytes()
    prepare_batch([UploadedFile("decks.zip", data)], cfg)
    calls = {"n": 0}
    original = zip_reader.read_pdf

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(zip_reader, "read_pdf", counting)
    batch = prepare_batch([UploadedFile("decks.zip", data)], cfg)
    assert calls["n"] == 0 and len(batch.decks) == 4
