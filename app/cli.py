"""Headless batch screen.

    python -m app.cli template [--out docs]      # blank report template (Markdown + PDF)
    python -m app.cli screen INPUT [INPUT ...] --investor investor.json --out output/
        [--confirm-mappings] [--map "Deal - Value=amount_raising"] [--portfolio portfolio.csv]
        [--overrides overrides.json] [--thesis-rules] [--llm]

Exit code 0 on success, 2 on input errors.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import get_settings, load_config
from app.errors import ScreenerError
from app.ingestion.crm_mapper import FIELD_BY_NAME
from app.pipeline import (
    UploadedFile,
    deliver_results,
    load_overrides,
    load_portfolio,
    load_profile,
    prepare_batch,
    run_screen,
)
from app.reports.excel_report import render_csv, render_xlsx
from app.reports.json_report import render_json
from app.reports.pdf_report import render_pdf
from app.utils.text import slugify


def _progress(stage: str, fraction: float, detail: str) -> None:
    sys.stderr.write(f"\r{stage:<22} {fraction:>5.0%} {detail[:40]:<40}")
    if fraction >= 1:
        sys.stderr.write("\n")


def cmd_screen(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config) if args.config else None)
    uploads = [UploadedFile(Path(p).name, Path(p).read_bytes()) for p in args.inputs]
    batch = prepare_batch(uploads, cfg, progress=_progress)
    for error in batch.errors:
        print(f"ERROR: {error}", file=sys.stderr)
    for label, mapping in batch.mappings.items():
        for override in args.map or []:
            column, _, field = override.partition("=")
            if field and field not in FIELD_BY_NAME and field != "":
                raise ScreenerError(f"Unknown field '{field}' in --map.")
            for entry in mapping:
                if entry.source_column == column:
                    entry.target_field = field or None
                    entry.method = "user"
                    entry.score = 100.0
        if args.confirm_mappings:
            for entry in mapping:
                if entry.target_field:
                    entry.method = "user"
        print(f"\nMapping for {label} ({batch.source_systems[label]}):")
        for entry in mapping:
            print(f"  {entry.source_column:<32} -> {entry.target_field or '(unmapped)':<20} "
                  f"{entry.method} {entry.score:.0f}")
    if not batch.tables and not batch.decks:
        print("No readable input.", file=sys.stderr)
        return 2

    profile = load_profile(Path(args.investor).read_bytes())
    if args.portfolio:
        portfolio_batch = prepare_batch([UploadedFile(Path(args.portfolio).name,
                                                      Path(args.portfolio).read_bytes())], cfg)
        profile.portfolio = load_portfolio(portfolio_batch.tables)
    if args.thesis_rules and profile.thesis_text:
        from app.extraction.thesis import interpret_thesis

        for note in profile.apply_thesis(interpret_thesis(profile.thesis_text)):
            print(f"thesis: {note}")
    overrides = load_overrides(Path(args.overrides).read_bytes()) if args.overrides else []

    run = run_screen(batch, profile, cfg, overrides=overrides, settings=get_settings(), use_llm=args.llm,
                     progress=_progress)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"dealflow_batch_screen_{slugify(profile.name, max_length=30)}_{run.manifest.run_id}"
    files = {"pdf": render_pdf(run), "xlsx": render_xlsx(run), "csv": render_csv(run)}
    if not args.no_email:
        outcome = deliver_results(run, cfg, get_settings(), files={**files, "json": render_json(run, cfg)})
        print(outcome.status_text)
    files["json"] = render_json(run, cfg)  # includes the email outcome
    for ext, data in files.items():
        (out / f"{stem}.{ext}").write_bytes(data)

    s = run.summary
    print(f"\nScreened {s.total_companies} companies ({s.duplicates_flagged} duplicates flagged).")
    print("  " + "  ".join(f"{k}: {v}" for k, v in s.priority_counts.items()))
    print(f"  Median adjusted fit: {s.median_fit}")
    for reason in s.exclusion_reasons[:5]:
        print(f"  Screened out — {reason.reason}: {reason.pct:.0f}% ({reason.count})")
    for warning in run.warnings:
        print(f"  warning: {warning}")
    print(f"  {s.recommended_action}")
    print(f"Wrote {out / stem}.{{pdf,xlsx,csv,json}}")
    return 0


def cmd_template(args: argparse.Namespace) -> int:
    from app.reports.template import load_template, render_markdown
    from app.reports.template_preview import render_blank_template

    template = load_template(Path(args.template) if args.template else None)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report_structure_template.md").write_text(render_markdown(template), encoding="utf-8")
    (out / "report_structure_template.pdf").write_bytes(render_blank_template(template))
    print(f"Wrote {out / 'report_structure_template'}.{{md,pdf}} from template {template.template_id} "
          f"v{template.version}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dealflow-screen", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    screen = sub.add_parser("screen", help="Screen a batch and write PDF/XLSX/CSV/JSON")
    screen.add_argument("inputs", nargs="+", help="CSV, XLSX, PDF, PPTX or ZIP files")
    screen.add_argument("--investor", required=True, help="Investor profile JSON")
    screen.add_argument("--out", default="output", help="Output folder")
    screen.add_argument("--config", help="Screening config TOML (default config/screening.toml)")
    screen.add_argument("--portfolio", help="Portfolio companies CSV/XLSX")
    screen.add_argument("--overrides", help="Analyst overrides JSON")
    screen.add_argument("--map", action="append", help="Column mapping correction 'Column=field' (empty field unmaps)")
    screen.add_argument("--confirm-mappings", action="store_true",
                        help="Treat the proposed mappings as analyst-confirmed")
    screen.add_argument("--thesis-rules", action="store_true",
                        help="Merge rules interpreted from the profile's thesis text into the criteria")
    screen.add_argument("--llm", action="store_true", help="Use Claude analysis (needs DBS_LLM_ENABLED)")
    screen.add_argument("--no-email", action="store_true", help="Do not email the results even if configured")
    template = sub.add_parser("template", help="Write the blank report template (Markdown spec + PDF)")
    template.add_argument("--out", default="docs", help="Output folder (default docs/)")
    template.add_argument("--template", help="Template JSON (default: the bundled template)")
    args = parser.parse_args(argv)
    try:
        if args.command == "template":
            return cmd_template(args)
        return cmd_screen(args)
    except (ScreenerError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
