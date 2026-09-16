"""Claude analysis stages with a fake client (no network)."""

from __future__ import annotations

import json

from app.config import Settings
from app.models.enums import ConfidenceLevel, Priority, SourceType
from app.pipeline import UploadedFile, prepare_batch, refresh_run, run_screen
from app.reports.pdf_report import render_pdf
from app.services import llm_analysis
from app.services.llm_analysis import classify_records, novel_claims, write_narratives
from tests.conftest import SAMPLES, csv_bytes, make_record


class FakeClient:
    model = "claude-opus-5"

    def __init__(self, handler):
        self.settings = Settings(llm_max_narratives=30, llm_classify_batch=40, llm_workers=2)
        self.handler = handler
        self.calls: list[str] = []

    def structured(self, system, user, schema, *, effort="medium"):
        self.calls.append(system[:30])
        return self.handler(system, json.loads(user), effort)


def fake_handler(system, payload, effort):
    if system.startswith("You classify"):
        out = []
        for company in payload["companies"]:
            text = company["text"]
            if "payments" in text:
                out.append({"id": company["id"], "sectors": ["Fintech", "B2B Software"], "customer_types": ["B2B"],
                            "product_type": "Software", "business_models": ["SaaS / Subscription"],
                            "evidence": text[:60]})
            else:  # ungrounded evidence must be rejected
                out.append({"id": company["id"], "sectors": ["Biotech / Therapeutics"], "customer_types": [],
                            "product_type": "Unknown", "business_models": [], "evidence": "invented quote here"})
        return {"companies": out}
    if system.startswith("You write the wording"):
        out = []
        for company in payload["companies"]:
            out.append({"id": company["id"],
                        "summary": f"{company['company']} is a {company['sector']} company raising {company['raise']}.",
                        "headline": company["reasons_for_fit"][0][:40] if company["reasons_for_fit"] else "Fits",
                        "concern": "Revenue from Acme Megacorp of $99M is unverified"})  # invented → rejected
        return {"companies": out}
    if system.startswith('You write the "Recommended'):
        a = payload["priority_counts"]["PRIORITY A"]
        return {"recommended_action": f"Start with the {a} Priority A companies before founder calls."}
    raise AssertionError(system)


def test_novel_claims_detection():
    facts = json.dumps({"company": "Acme", "raise": "$3M", "reasons": ["2 pilots"]})
    assert novel_claims("Acme is raising $3M with 2 pilots.", facts) == []
    assert "99" in novel_claims("Acme has 99 customers.", facts)
    assert "Stripe" in novel_claims("Acme partners with Stripe.", facts)


def test_classification_fills_missing_fields_as_inferred(cfg):
    good = make_record(cfg, "C1", "PayCo", description="PayCo builds payments software for property managers.")
    bad = make_record(cfg, "C2", "Other", description="Other makes something for many kinds of people.")
    trusted = make_record(cfg, "C3", "Trusted", sector=["Energy"], customer_type=["B2B"], product_type="Hardware",
                          business_model=["Hardware Sales"], description="Trusted payments thing")
    for record in (good, bad):
        record.fields.pop("sector", None)
    client = FakeClient(fake_handler)
    report = classify_records([good, bad, trusted], client, cfg)
    assert report.requested == 2  # trusted CRM values are never reclassified
    assert report.applied == 1 and report.rejected == 1
    sector = good.fields["sector"]
    assert sector.normalized[:2] == ["Fintech", "B2B Software"]
    assert sector.confidence == ConfidenceLevel.INFERRED
    assert sector.sources[0].source_type == SourceType.LLM_CLASSIFICATION
    assert good.value("regulatory_intensity") == "Medium"  # derived fields recomputed
    assert not bad.has("sector")


def test_narratives_are_validated(sample_run):
    run = sample_run.model_copy(deep=True)
    report = write_narratives(run, FakeClient(fake_handler))
    ranked = [r for r in run.results if r.rank is not None and r.final_classification != Priority.HOLD]
    assert report.applied == len(ranked)
    top = ranked[0]
    assert top.ai_summary.startswith(top.company_name)
    assert top.ai_headline and len(top.ai_headline) <= 46
    assert top.ai_concern is None  # invented numbers/names were rejected
    assert run.summary.ai_recommended_action.startswith("Start with the")
    pdf_text = __import__("pymupdf").open(stream=render_pdf(run), filetype="pdf")[0].get_text()
    assert "Start with the" in pdf_text


def test_ai_action_is_dropped_when_counts_change(sample_run, cfg):
    from app.models.enums import OverrideType
    from app.models.screening import AnalystOverride

    run = sample_run.model_copy(deep=True)
    run.summary.ai_recommended_action = "Start with the 5 Priority A companies."
    refresh_run(run, cfg)
    assert run.summary.ai_recommended_action  # unchanged counts keep it
    target = next(r for r in run.results if r.final_classification == Priority.A)
    run.overrides.append(AnalystOverride(record_id=target.record_id, override_type=OverrideType.PASS,
                                         new_value="PASS", reason="Partner veto"))
    refresh_run(run, cfg)
    assert run.summary.ai_recommended_action is None
    assert run.summary.final_recommended_action == run.summary.recommended_action


def test_pipeline_runs_all_model_stages(cfg, monkeypatch, acceptance_profile):
    client = FakeClient(fake_handler)
    monkeypatch.setattr("app.pipeline._llm_client", lambda settings, warnings: client)
    monkeypatch.setattr("app.services.llm.extract_deck_fields", lambda deck, c, fx: {})
    rows = [{"Company": "PayCo", "Description": "PayCo builds payments software for property managers.",
             "Stage": "Seed", "Round Size": "$2M", "HQ": "Austin, TX", "ARR": "$600K"}]
    batch = prepare_batch([UploadedFile("c.csv", csv_bytes(rows)),
                           UploadedFile("decks.zip", (SAMPLES / "decks.zip").read_bytes())], cfg)
    run = run_screen(batch, acceptance_profile, cfg, use_llm=True)
    assert run.manifest.llm_used and run.manifest.llm_model == "claude-opus-5"
    stages = " ".join(run.manifest.llm_stages)
    assert "deck extraction" in stages and "classification" in stages and "narrative" in stages
    payco = next(r for r in run.records if r.name == "PayCo")
    assert payco.fields["sector"].sources[0].source_type == SourceType.LLM_CLASSIFICATION


def test_model_failure_falls_back_to_rules(cfg, monkeypatch, acceptance_profile):
    from app.errors import LLMUnavailableError

    def broken(system, payload, effort):
        raise LLMUnavailableError("rate limited")

    monkeypatch.setattr("app.pipeline._llm_client", lambda settings, warnings: FakeClient(broken))
    batch = prepare_batch([UploadedFile("s.csv", (SAMPLES / "synthetic_companies.csv").read_bytes())], cfg)
    run = run_screen(batch, acceptance_profile, cfg, use_llm=True)
    assert run.summary.total_companies == 24
    assert run.summary.final_recommended_action == run.summary.recommended_action
    assert any("rate limited" in w for w in run.warnings)
    assert llm_analysis.StageReport("x").applied == 0
