"""JSON export: the full run plus per-company audit records.

The run JSON (``ScreeningRun``) is sufficient to reproduce the screen: it carries input file
hashes, the column mapping, the criteria and config snapshots, every extracted observation and
every analyst override. Deck text itself is never included.
"""

from __future__ import annotations

import json

from app.analysis.audit import build_audit, screening_rules_snapshot
from app.config import ScreeningConfig
from app.models.screening import CompanyAudit, ScreeningRun


def build_audits(run: ScreeningRun, cfg: ScreeningConfig) -> list[CompanyAudit]:
    enabled, warnings = run.investor.criteria.effective_hard_filters(has_portfolio=bool(run.investor.portfolio))
    rules = screening_rules_snapshot(run.investor, cfg, sorted(f.value for f in enabled), warnings)
    results = {r.record_id: r for r in run.results}
    return [build_audit(rec, results[rec.record_id], rules, run.overrides, cfg)
            for rec in run.records if rec.record_id in results]


def render_json(run: ScreeningRun, cfg: ScreeningConfig) -> bytes:
    # Records are carried inside the audits (raw import, extracted and normalized values), so the run
    # section omits them to avoid storing every observation twice.
    run_part = run.model_dump_json(exclude={"records"}, exclude_none=True)
    audits = ",".join(a.model_dump_json(exclude_none=True) for a in build_audits(run, cfg))
    return (f'{{"report":"DEALFLOW BATCH SCREEN","run":{run_part},"audits":[{audits}]}}').encode("utf-8")


def render_overrides_json(run: ScreeningRun) -> bytes:
    return json.dumps({"run_id": run.manifest.run_id,
                       "overrides": [json.loads(o.model_dump_json()) for o in run.overrides]},
                      indent=2).encode("utf-8")
