"""Streamlit UI smoke tests (AppTest runs the script without a browser)."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.models.enums import Priority

APP = str(Path(__file__).resolve().parent.parent / "app" / "app.py")
STEPS = ["1 · Upload dealflow", "2 · Define investor", "3 · Review mapping", "4 · Run screen",
         "5 · Review results", "6 · Export"]


def _app(state: dict) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=180)
    for key, value in state.items():
        at.session_state[key] = value
    return at


@pytest.fixture(scope="module")
def prepared(sample_run):
    from app.config import load_config
    from app.pipeline import UploadedFile, prepare_batch
    from tests.conftest import SAMPLES

    batch = prepare_batch([UploadedFile("synthetic_companies.csv",
                                        (SAMPLES / "synthetic_companies.csv").read_bytes())], load_config())
    return batch, sample_run


@pytest.mark.parametrize("step", STEPS)
def test_every_step_renders(prepared, step):
    batch, run = prepared
    at = _app({"batch": batch, "profile": run.investor, "run": run, "step": step})
    at.run()
    assert not at.exception, [e.value for e in at.exception]


def test_empty_session_renders_guidance():
    for step in STEPS:
        at = _app({"step": step})
        at.run()
        assert not at.exception


def test_run_button_screens_the_batch(prepared):
    batch, run = prepared
    at = _app({"batch": batch, "profile": run.investor, "step": STEPS[3]})
    at.run()
    next(b for b in at.button if b.label == "Run screen").click().run()
    assert not at.exception
    summary = at.session_state["run"].summary
    assert summary.total_records == 26 and summary.total_companies == 24  # CSV only; 2 duplicates


def test_override_form_records_override(prepared):
    batch, run = prepared
    run = run.model_copy(deep=True)
    target = next(r for r in run.results if r.company_name == "GlowBox")
    at = _app({"batch": batch, "profile": run.investor, "run": run, "step": STEPS[4], "detail_id": target.record_id})
    at.run()
    form_inputs = [t for t in at.text_input if t.label.startswith("New value")]
    reasons = [t for t in at.text_input if t.label.startswith("Reason")]
    kind = next(s for s in at.selectbox if s.label == "Override")
    kind.set_value(next(o for o in kind.options if "Priority" in str(o)))
    form_inputs[0].input("B")
    reasons[0].input("Strong founder referral")
    next(b for b in at.button if b.label == "Save override").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = at.session_state["run"]
    result = saved.result(target.record_id)
    assert result.final_classification == Priority.B
    assert result.classification == Priority.PASS
    assert saved.overrides[-1].reason == "Strong founder referral"


def test_public_deployment_requires_password(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("DBS_PUBLIC_DEPLOYMENT", "true")
    monkeypatch.delenv("DBS_APP_PASSWORD", raising=False)
    get_settings.cache_clear()
    try:
        at = _app({})
        at.run()
        assert at.error and "DBS_APP_PASSWORD" in at.error[0].value
        assert not at.file_uploader
    finally:
        get_settings.cache_clear()


def test_ui_theme_renders_brand_and_steps(prepared):
    batch, run = prepared
    at = _app({"batch": batch, "profile": run.investor, "run": run, "step": STEPS[4]})
    at.run()
    html = " ".join(str(h.proto.body) for h in at.get("html"))
    assert "tc-brand" in html and "tc-steps" in html and "Powered by TEN Capital Network" in html
    assert "data:image/png;base64" in html


def test_favicon_files_are_published():
    import tomllib

    from PIL import Image

    from app.config import FAVICON_PATH, ROOT, STATIC_DIR

    config = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert config["server"]["enableStaticServing"] is True
    assert STATIC_DIR == Path(APP).parent / "static"  # Streamlit serves the folder next to the main script
    for name in ("favicon.ico", "favicon-16x16.png", "favicon-32x32.png", "apple-touch-icon.png", "icon-192.png",
                 "site.webmanifest"):
        assert (STATIC_DIR / name).is_file(), name
    with Image.open(FAVICON_PATH) as icon:
        assert icon.size == (512, 512) and icon.mode == "RGBA"
    with Image.open(STATIC_DIR / "favicon.ico") as ico:
        assert {(16, 16), (32, 32), (48, 48)} <= set(ico.ico.sizes())
    source = Path(APP).read_text(encoding="utf-8")
    assert "page_icon=str(FAVICON_PATH)" in source


def test_form_shows_newly_applied_profile(prepared):
    batch, run = prepared
    at = _app({"batch": batch, "profile": run.investor, "step": STEPS[1]})
    at.run()
    name = next(t for t in at.text_input if t.label == "Investor name")
    assert name.value == run.investor.name
