"""Streamlit UI: Upload → Investor → Mapping → Run → Results → Export.

Run:  streamlit run app/app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Streamlit puts this file's folder first on sys.path, which would shadow the `app` package.
_ROOT = Path(__file__).resolve().parent.parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _ROOT / "app"]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from datetime import datetime  # noqa: E402

import pandas as pd  # noqa: E402
import pymupdf  # noqa: E402
import streamlit as st  # noqa: E402

from app.config import DEFAULT_CONFIG_PATH, FAVICON_PATH, get_settings, load_config  # noqa: E402
from app.errors import LLMUnavailableError, ScreenerError  # noqa: E402
from app.extraction import taxonomy as tx  # noqa: E402
from app.extraction.normalization import format_money, parse_money  # noqa: E402
from app.extraction.quality import FIELD_LABELS  # noqa: E402
from app.extraction.thesis import interpret_thesis  # noqa: E402
from app.ingestion.crm_mapper import FIELD_SPECS, validate_mapping  # noqa: E402
from app.models.enums import (  # noqa: E402
    ConfidenceLevel,
    CriterionOrigin,
    FilterStatus,
    HardFilterOutcome,
    HardFilterType,
    InvestorType,
    LeadPreference,
    OverrideType,
    Priority,
    Tolerance,
)
from app.models.investor import InvestmentCriteria, InvestorProfile, ThesisInterpretation  # noqa: E402
from app.models.screening import AnalystOverride  # noqa: E402
from app.pipeline import (  # noqa: E402
    UploadedFile,
    deliver_results,
    load_overrides,
    load_portfolio,
    load_profile,
    portfolio_from_text,
    prepare_batch,
    refresh_run,
    run_screen,
)
from app.reports.excel_report import ranked_frame, render_csv, render_xlsx  # noqa: E402
from app.reports.json_report import render_json, render_overrides_json  # noqa: E402
from app.reports.pdf_report import render_pdf  # noqa: E402
from app import ui_theme as ui  # noqa: E402
from app.ui_charts import distribution_chart, priority_chart, reasons_chart, score_histogram  # noqa: E402
from app.utils.text import slugify, split_list  # noqa: E402

st.set_page_config(page_title="TEN Capital Network — Dealflow Batch Screener",
                   page_icon=str(FAVICON_PATH) if FAVICON_PATH.is_file() else "📊", layout="wide")
ui.apply_theme()

STEPS = ["1 · Upload dealflow", "2 · Define investor", "3 · Review mapping", "4 · Run screen",
         "5 · Review results", "6 · Export"]
STEP_NAMES = ["Upload", "Investor", "Mapping", "Run", "Results", "Export"]
UPLOAD_TYPES = ["csv", "tsv", "xlsx", "xls", "pdf", "pptx", "ppt", "zip"]
FIELD_OPTIONS = ["(unmapped)"] + [f"{s.name} — {s.label}" for s in FIELD_SPECS]
FIELD_BY_OPTION = {f"{s.name} — {s.label}": s.name for s in FIELD_SPECS}
OPTION_BY_FIELD = {v: k for k, v in FIELD_BY_OPTION.items()}
SECTOR_OPTIONS = list(tx.SECTOR_BY_NAME)
GEO_OPTIONS = ["United States", "Canada", "North America", "Europe", "United Kingdom", "Latin America",
               "Asia-Pacific", "Middle East & Africa", "Global", "Midwest", "Southeast", "Northeast", "Southwest",
               "West Coast", "Mountain West", "California", "Texas", "New York", "Massachusetts"]
ORIGIN_FIELDS = ["preferred_sectors", "excluded_sectors", "preferred_subsectors", "preferred_stages", "min_raise",
                 "max_raise", "min_check", "max_check", "lead_preference", "geographic_focus", "min_revenue",
                 "traction_required", "min_market_size", "business_models", "excluded_business_models",
                 "customer_type_preference", "product_type_preference", "regulatory_tolerance",
                 "capital_intensity_tolerance", "min_ownership_pct", "follow_on_reserve_pct", "time_horizon_years",
                 "strategic_priorities"]

settings = get_settings()
state = st.session_state


# ------------------------------------------------------------------------------ state helpers


def _init() -> None:
    state.setdefault("batch", None)
    state.setdefault("run", None)
    state.setdefault("profile", None)
    state.setdefault("overrides", [])
    state.setdefault("origins", {})
    state.setdefault("thesis_result", None)
    state.setdefault("portfolio", [])
    state.setdefault("config_overrides", {})
    state.setdefault("mapping_confirmed", False)


_init()


def config():
    return load_config(settings.config_path, state.config_overrides)


def _go(index: int) -> None:
    state.step = STEPS[index]


def _md(text: object) -> str:
    """Data shown as markdown: "$400K … $1M" must not be read as LaTeX."""
    return str(text).replace("\\$", "$").replace("$", "\\$")


def _continue(index: int, label: str, *, disabled: bool = False) -> None:
    """A 'next step' button (callbacks may change the sidebar's radio value)."""
    st.button(f"{label} →", key=f"next_{index}", on_click=_go, args=(index,), disabled=disabled)


def _handling_note() -> str:
    parts = ["Uploaded files are processed on the server in a private temporary folder that is deleted after "
             "reading; deck text is never stored or exported."]
    if settings.llm_available:
        parts.append(f"Analysis is assisted by Claude ({ui.code(settings.llm_model)}); scores, filters and "
                     "rankings are computed by the app.")
    return " ".join(parts + ([_email_note()] if settings.notify_available else []))


def _email_note() -> str:
    return ("A copy of every generated screen is emailed to "
            + ", ".join(ui.code(r) for r in settings.notify_recipients()) + ".")


def _notify(outcome) -> None:
    if outcome.sent:
        st.success(outcome.status_text)
    elif outcome.skipped_reason:
        st.info(outcome.status_text)
    else:
        st.warning(outcome.status_text)


def _progress_callback(bar, label):
    def update(stage: str, fraction: float, detail: str) -> None:
        bar.progress(min(max(fraction, 0.0), 1.0), text=f"{stage} — {detail[:60]}")
        label.caption(stage)
    return update


def _money_input(label: str, key: str, value: float | None, help_text: str | None = None) -> float | None:
    text = st.text_input(label, value=format_money(value, none_text="") if value else "", key=key, help=help_text,
                         placeholder="e.g. $250K")
    if not text.strip():
        return None
    parsed = parse_money(text)
    if not parsed.ok:
        st.warning(f"{label}: could not read '{text}'.")
        return None
    return float(parsed.value)


def _origin_badge(name: str) -> None:
    origin = state.origins.get(name)
    if origin == CriterionOrigin.INFERRED:
        st.caption("↳ inferred from thesis — used for scoring only until confirmed")
        if st.checkbox("Confirm as explicit", key=f"confirm_{name}"):
            state.origins[name] = CriterionOrigin.EXPLICIT


# ------------------------------------------------------------------------------ sidebar


with st.sidebar:
    ui.brand(None)
    st.caption("DEALFLOW BATCH SCREENER")
    step = st.radio("Workflow", STEPS, key="step", label_visibility="collapsed")
    st.divider()
    # Filled at the end of the script, so it reflects what this run just did (reading files, a screen).
    sidebar_status = st.empty()
    with st.expander("Scoring settings"):
        cfg_now = config()
        st.caption(f"Loaded from {DEFAULT_CONFIG_PATH.name}; edits apply to the next run.")
        weights = {}
        for key, value in cfg_now.weights.model_dump().items():
            weights[key] = st.number_input(key.replace("_", " ").title(), 0.0, 100.0, float(value), 1.0,
                                           key=f"w_{key}")
        cls = cfg_now.classification
        a = st.number_input("Priority A threshold", 0.0, 100.0, float(cls.a_threshold), 1.0)
        b = st.number_input("Priority B threshold", 0.0, 100.0, float(cls.b_threshold), 1.0)
        c = st.number_input("Priority C threshold", 0.0, 100.0, float(cls.c_threshold), 1.0)
        hold = st.slider("Hold below data confidence", 0.0, 1.0, float(cls.hold_confidence), 0.05)
        missing = st.slider("Neutral credit for missing data", 0.0, 1.0, float(cfg_now.scoring.missing_credit), 0.05)
        if st.button("Apply settings"):
            try:
                overrides = {"weights": weights,
                             "classification": {"a_threshold": a, "b_threshold": b, "c_threshold": c,
                                                "hold_confidence": hold},
                             "scoring": {"missing_credit": missing}}
                load_config(settings.config_path, overrides)
                state.config_overrides = overrides
                st.success("Settings saved. Re-run the screen to apply them.")
            except ValueError as exc:
                st.error(str(exc))
    st.divider()
    st.caption("Uploads are processed in a private temporary folder that is deleted after reading.")


# ------------------------------------------------------------------------------ step 1


def step_upload() -> None:
    card = ui.hero("Step 1 of 6 · Dealflow intake", "Dealflow Batch", "Ranked Investor Screen",
                   "Upload a Dealum, Pipedrive or CRM export, pitch decks, or a ZIP of decks. Every company is "
                   "screened against the investor's mandate and summarized in a one-page PDF.")
    with card:
        files = st.file_uploader("Dealflow files", type=UPLOAD_TYPES, accept_multiple_files=True,
                                 label_visibility="collapsed",
                                 help=".csv · .xlsx · .pdf · .pptx · .zip — up to "
                                      f"{config().limits.max_file_mb:g} MB each")
        with st.container(key="tc-cta"):
            read = st.button("Read dealflow files", type="primary")
        ui.disclosure(_handling_note())
    if read and not files:
        st.warning("Add at least one file first: drop a CSV/XLSX export, pitch decks or a ZIP above.")
        read = False
    if read:
        bar = st.progress(0.0, text="Reading files")
        label = st.empty()
        uploads = [UploadedFile(f.name, f.getvalue()) for f in files]
        state.batch = prepare_batch(uploads, config(), progress=_progress_callback(bar, label))
        state.run = None
        state.mapping_confirmed = False
        bar.empty()
    batch = state.batch
    if not batch:
        return
    for error in batch.errors:
        st.error(error)
    for warning in batch.warnings:
        st.warning(warning)
    cols = st.columns(3)
    cols[0].metric("Spreadsheet sheets", len(batch.tables))
    cols[1].metric("Rows", sum(len(t.rows) for t in batch.tables))
    cols[2].metric("Pitch decks", len(batch.decks))
    if batch.tables:
        st.dataframe(pd.DataFrame([{"Sheet": t.label, "Detected source": batch.source_systems[t.label],
                                    "Rows": len(t.rows), "Columns": len(t.columns),
                                    "Selected": t.label in batch.selected_tables,
                                    "Issues": "; ".join(a.message for a in t.anomalies)} for t in batch.tables]),
                     hide_index=True, width="stretch")
    if batch.decks:
        st.dataframe(pd.DataFrame([{"Deck": d.filename, "Format": d.source_format, "Pages": d.page_count,
                                    "Low-text pages": len(d.low_text_pages), "Warnings": "; ".join(d.warnings)}
                                   for d in batch.decks]), hide_index=True, width="stretch")
    _continue(1, "Define the investor")


# ------------------------------------------------------------------------------ step 2


def _fk(name: str) -> str:
    """Form widget key, versioned so a newly loaded or applied profile rebuilds the form."""
    return f"inv_{name}_{state.get('form_gen', 0)}"


def _reset_form() -> None:
    state.form_gen = state.get("form_gen", 0) + 1
    state.pop("thesis_text", None)


def _profile_defaults() -> InvestorProfile:
    return state.profile or InvestorProfile(name="", criteria=InvestmentCriteria())


def step_investor() -> None:
    card = ui.hero("Step 2 of 6 · Investor mandate", "Investment Thesis", "Screening Rules",
                   "Describe the investor, paste the thesis to convert it into rules, and choose which criteria are "
                   "hard filters. Explicit rules can exclude; inferred preferences only affect the score.")
    with card.expander("Load a saved investor profile (JSON)"):
        uploaded = st.file_uploader("Load investor profile (JSON)", type=["json"], key="profile_upload")
        if uploaded and st.button("Load profile"):
            try:
                profile = load_profile(uploaded.getvalue())
                state.profile = profile
                state.origins = dict(profile.criteria.origins)
                state.portfolio = profile.portfolio
                state.run = None
                _reset_form()
                st.success(f"Loaded {profile.name}.")
                st.rerun()
            except ScreenerError as exc:
                st.error(str(exc))
    profile = _profile_defaults()
    c = profile.criteria

    with st.expander("Investment thesis → structured rules", expanded=not profile.name):
        thesis = st.text_area("Paste the investment thesis", value=profile.thesis_text or "", height=140,
                              key="thesis_text")
        use_llm = settings.llm_available and st.checkbox(
            "Interpret with Claude (sends the thesis text to Anthropic)", value=True)
        # Never disabled: text typed into the box commits on blur, and a disabled button would swallow
        # the click that causes that blur.
        clicked = st.button("Interpret thesis")
        if clicked and not thesis.strip():
            st.warning("Paste the investment thesis first.")
        elif clicked:
            try:
                if use_llm:
                    from app.services.llm import ClaudeClient, interpret_thesis_llm
                    state.thesis_result = interpret_thesis_llm(thesis, ClaudeClient(settings))
                else:
                    state.thesis_result = interpret_thesis(thesis)
            except LLMUnavailableError as exc:
                st.error(f"{exc} Falling back to the rule-based reader.")
                state.thesis_result = interpret_thesis(thesis)
        result: ThesisInterpretation | None = state.thesis_result
        if result:
            st.caption(f"Method: {result.method}. Explicit rules can become hard filters; inferred rules are "
                       "applied as scoring preferences only; unknown criteria are not assumed.")
            st.dataframe(pd.DataFrame([{"Origin": r.origin.value, "Criterion": r.field,
                                        "Value": ", ".join(map(str, r.value)) if isinstance(r.value, list)
                                        else str(r.value), "Exclusion": r.as_exclusion, "Evidence": r.evidence}
                                       for r in result.rules]), hide_index=True, width="stretch")
            st.write("**Themes:** " + (", ".join(result.themes) or "none"))
            st.write("**Unknown criteria:** " + (", ".join(result.unknown_criteria) or "none"))
            for warning in result.warnings:
                st.warning(warning)
            cols = st.columns(2)
            include_inferred = cols[1].checkbox("Include inferred rules (as preferences)", value=True)
            if cols[0].button("Apply rules to the form below"):
                draft = profile.model_copy(deep=True)
                draft.criteria.origins = dict(state.origins)
                notes = draft.apply_thesis(result, include_inferred=include_inferred)
                draft.thesis_text = thesis
                state.profile = draft
                state.origins = dict(draft.criteria.origins)
                _reset_form()
                st.success("Applied: " + ("; ".join(notes) if notes else "nothing new"))
                st.rerun()

    with st.form("investor_form"):
        st.subheader("Investor profile")
        cols = st.columns(3)
        name = cols[0].text_input("Investor name", value=profile.name, key=_fk("name"))
        investor_type = cols[1].selectbox("Investor type", list(InvestorType),
                                          index=list(InvestorType).index(profile.investor_type),
                                          format_func=lambda t: t.value, key=_fk("type"))
        mandate = cols[2].text_input("Mandate summary", value=profile.mandate_summary or "", key=_fk("mandate"))

        st.subheader("Sector & stage")
        cols = st.columns(3)
        with cols[0]:
            preferred = st.multiselect("Preferred sectors", SECTOR_OPTIONS,
                                       default=[s for s in c.preferred_sectors if s in SECTOR_OPTIONS],
                                       key=_fk("sectors"))
            _origin_badge("preferred_sectors")
        with cols[1]:
            excluded = st.multiselect("Excluded sectors", SECTOR_OPTIONS,
                                      default=[s for s in c.excluded_sectors if s in SECTOR_OPTIONS],
                                      key=_fk("excluded"))
            soft = c.inferred_exclusions.get("excluded_sectors")
            if soft:
                st.caption(f"Soft (inferred) exclusions, scoring only: {', '.join(soft)}")
        with cols[2]:
            subsectors = st.text_input("Preferred subsectors (comma separated)",
                                       value=", ".join(c.preferred_subsectors), key=_fk("subsectors"))
        cols = st.columns(3)
        with cols[0]:
            stages = st.multiselect("Preferred stages", tx.STAGES, default=c.preferred_stages, key=_fk("stages"))
            _origin_badge("preferred_stages")
        with cols[1]:
            geo_default = [g for g in c.geographic_focus if g in GEO_OPTIONS]
            geos = st.multiselect("Geographic focus", GEO_OPTIONS, default=geo_default, key=_fk("geo"))
            extra_geo = st.text_input("Other geographies (comma separated)",
                                      value=", ".join(g for g in c.geographic_focus if g not in GEO_OPTIONS),
                                      key=_fk("geo_extra"))
            _origin_badge("geographic_focus")
        with cols[2]:
            lead_options = ["No preference"] + [p.value for p in LeadPreference]
            lead = st.selectbox("Lead vs. follow", lead_options,
                                index=lead_options.index(c.lead_preference.value) if c.lead_preference else 0,
                                key=_fk("lead"))

        st.subheader("Round & check size")
        cols = st.columns(4)
        with cols[0]:
            min_raise = _money_input("Minimum raise", _fk("min_raise"), c.min_raise)
        with cols[1]:
            max_raise = _money_input("Maximum raise", _fk("max_raise"), c.max_raise)
        with cols[2]:
            min_check = _money_input("Minimum check", _fk("min_check"), c.min_check)
        with cols[3]:
            max_check = _money_input("Maximum check", _fk("max_check"), c.max_check)
        cols = st.columns(4)
        ownership = cols[0].number_input("Min. ownership target (%)", 0.0, 100.0, float(c.min_ownership_pct or 0),
                                         0.5, key=_fk("own"))
        reserve = cols[1].number_input("Follow-on reserve (%)", 0.0, 100.0, float(c.follow_on_reserve_pct or 0),
                                       5.0, key=_fk("reserve"))
        horizon = cols[2].number_input("Time horizon (years)", 0.0, 30.0, float(c.time_horizon_years or 0), 1.0,
                                       key=_fk("horizon"))
        with cols[3]:
            min_market = _money_input("Minimum market size (TAM)", _fk("tam"), c.min_market_size)

        st.subheader("Traction & business model")
        cols = st.columns(4)
        with cols[0]:
            traction = st.checkbox("Commercial traction required", value=bool(c.traction_required),
                                   key=_fk("traction"))
            min_revenue = _money_input("Minimum annual revenue", _fk("min_rev"), c.min_revenue)
        with cols[1]:
            customer_pref = st.multiselect("B2B / B2C preference", ["B2B", "B2C", "B2G"],
                                           default=c.customer_type_preference, key=_fk("cust"))
            product_pref = st.multiselect("Hardware / software preference", ["Software", "Hardware", "Hybrid"],
                                          default=c.product_type_preference, key=_fk("prod"))
        with cols[2]:
            models = st.multiselect("Preferred business models", list(tx.BUSINESS_MODELS),
                                    default=[m for m in c.business_models if m in tx.BUSINESS_MODELS],
                                    key=_fk("models"))
            excluded_models = st.multiselect("Excluded business models", list(tx.BUSINESS_MODELS),
                                             default=[m for m in c.excluded_business_models
                                                      if m in tx.BUSINESS_MODELS], key=_fk("xmodels"))
        with cols[3]:
            tol_options = ["Not set"] + [t.value for t in Tolerance]
            regulatory = st.selectbox("Regulatory tolerance", tol_options,
                                      index=tol_options.index(c.regulatory_tolerance.value)
                                      if c.regulatory_tolerance else 0, key=_fk("reg"))
            capital = st.selectbox("Capital intensity tolerance", tol_options,
                                   index=tol_options.index(c.capital_intensity_tolerance.value)
                                   if c.capital_intensity_tolerance else 0, key=_fk("cap"))

        st.subheader("Objectives, thesis themes & strategy")
        cols = st.columns(2)
        liquidity = cols[0].text_input("Liquidity objectives", value=c.liquidity_objectives or "", key=_fk("liq"))
        returns = cols[1].text_input("Return objectives", value=c.return_objectives or "", key=_fk("ret"))
        cols = st.columns(2)
        key_terms = cols[0].text_input("Thesis themes / key terms (comma separated)", value=", ".join(c.key_terms),
                                       key=_fk("terms"))
        strategic = cols[1].text_input("Strategic priorities (comma separated)",
                                       value=", ".join(c.strategic_priorities), key=_fk("strategic"))

        st.subheader("Hard filters")
        st.caption("Only these criteria can exclude a company, and only when the company data is verified or explicit. "
                   "Missing data never excludes.")
        hard = st.multiselect("Enforce as hard filters", list(HardFilterType), default=c.hard_filters,
                              format_func=lambda h: h.value, key=_fk("hard"))

        st.subheader("Portfolio (for conflict checks)")
        cols = st.columns(2)
        portfolio_file = cols[0].file_uploader("Portfolio CSV/XLSX (name, sector, description)",
                                               type=["csv", "xlsx"], key=_fk("portfolio_file"))
        portfolio_text = cols[1].text_area("…or one per line: Name | sector | description",
                                           value="\n".join(f"{p.name} | {p.sector or ''} | {p.description or ''}"
                                                           for p in state.portfolio), key=_fk("portfolio_text"))
        submitted = st.form_submit_button("Save investor profile", type="primary")

    if submitted:
        try:
            geographies = list(dict.fromkeys(geos + split_list(extra_geo)))
            unknown_geo = [g for g in geographies if tx.parse_geo_focus(g) is None]
            if unknown_geo:
                st.warning(f"Unrecognized geographies ignored in matching: {', '.join(unknown_geo)}")
            criteria = InvestmentCriteria(
                preferred_sectors=preferred, excluded_sectors=excluded,
                preferred_subsectors=split_list(subsectors), preferred_stages=[s for s in tx.STAGES if s in stages],
                min_raise=min_raise, max_raise=max_raise, min_check=min_check, max_check=max_check,
                lead_preference=None if lead == "No preference" else LeadPreference(lead),
                geographic_focus=geographies, min_revenue=min_revenue, traction_required=traction or None,
                min_market_size=min_market, business_models=models, excluded_business_models=excluded_models,
                customer_type_preference=customer_pref, product_type_preference=product_pref,
                regulatory_tolerance=None if regulatory == "Not set" else Tolerance(regulatory),
                capital_intensity_tolerance=None if capital == "Not set" else Tolerance(capital),
                min_ownership_pct=ownership or None, follow_on_reserve_pct=reserve or None,
                time_horizon_years=horizon or None, liquidity_objectives=liquidity or None,
                return_objectives=returns or None, strategic_priorities=split_list(strategic),
                key_terms=split_list(key_terms), hard_filters=hard,
                inferred_exclusions=c.inferred_exclusions,
            )
            # Values the analyst changed after a thesis import become explicit.
            origins = {}
            for field in ORIGIN_FIELDS:
                previous = getattr(c, field)
                current = getattr(criteria, field)
                origin = state.origins.get(field)
                if origin == CriterionOrigin.INFERRED and current == previous and criteria.is_set(field):
                    origins[field] = CriterionOrigin.INFERRED
            criteria.origins = origins
            state.origins = dict(origins)
            portfolio = state.portfolio
            if portfolio_file is not None:
                pb = prepare_batch([UploadedFile(portfolio_file.name, portfolio_file.getvalue())], config())
                portfolio = load_portfolio(pb.tables)
            elif portfolio_text.strip():
                portfolio = portfolio_from_text(portfolio_text)
            else:
                portfolio = []
            state.portfolio = portfolio
            state.profile = InvestorProfile(name=name or "Investor", investor_type=investor_type,
                                            mandate_summary=mandate or None, criteria=criteria,
                                            thesis_text=state.get("thesis_text") or profile.thesis_text,
                                            thesis=profile.thesis, portfolio=portfolio)
            state.run = None
            st.success("Investor profile saved.")
        except (ValueError, ScreenerError) as exc:
            st.error(f"Could not save the profile: {exc}")

    if state.profile:
        enabled, warnings = state.profile.criteria.effective_hard_filters(has_portfolio=bool(state.profile.portfolio))
        st.write("**Hard filters in force:** " + (", ".join(sorted(f.value for f in enabled)) or "none"))
        for warning in warnings:
            st.warning(warning)
        if state.profile.portfolio:
            st.caption(f"Portfolio companies loaded: {len(state.profile.portfolio)}")
        st.download_button("Download investor profile (JSON)", state.profile.model_dump_json(indent=2),
                           file_name=f"investor_{slugify(state.profile.name)}.json", mime="application/json")
        _continue(2 if state.batch and state.batch.tables else 3,
                  "Review the column mapping" if state.batch and state.batch.tables else "Run the screen")


# ------------------------------------------------------------------------------ step 3


def step_mapping() -> None:
    ui.hero("Step 3 of 6 · Field mapping", "CRM Columns", "Standard Fields",
            "Confirm how each imported column maps to a standard field. Confirmed mappings are treated as "
            "explicit data; unconfirmed fuzzy or ambiguous matches produce inferred values.")
    batch = state.batch
    if not batch or not batch.tables:
        st.info("No spreadsheets uploaded. Decks are extracted automatically.")
        _continue(3, "Run the screen")
        return
    for table in batch.tables:
        with st.expander(f"{table.label} — {batch.source_systems[table.label]} · {len(table.rows)} rows",
                         expanded=table.label in batch.selected_tables):
            include = st.checkbox("Screen this sheet", value=table.label in batch.selected_tables,
                                  key=f"sel_{table.label}")
            mapping = batch.mappings[table.label]
            frame = pd.DataFrame([{"Source column": m.source_column,
                                   "Sample value": m.sample or "",
                                   "Standard field": OPTION_BY_FIELD.get(m.target_field, "(unmapped)"),
                                   "Match": m.method, "Score": m.score} for m in mapping])
            edited = st.data_editor(
                frame, hide_index=True, width="stretch", key=f"map_{table.label}",
                disabled=["Source column", "Sample value", "Match", "Score"],
                column_config={"Standard field": st.column_config.SelectboxColumn(options=FIELD_OPTIONS,
                                                                                  required=True)},
            )
            if st.button("Confirm mapping", key=f"confirm_{table.label}", type="primary"):
                for entry, (_, row) in zip(mapping, edited.iterrows(), strict=True):
                    target = FIELD_BY_OPTION.get(row["Standard field"])
                    entry.target_field = target
                    entry.method = "user" if target else "unmapped"
                    entry.score = 100.0 if target else 0.0
                if include and table.label not in batch.selected_tables:
                    batch.selected_tables.append(table.label)
                if not include and table.label in batch.selected_tables:
                    batch.selected_tables.remove(table.label)
                state.mapping_confirmed = True
                state.run = None
                st.success("Mapping confirmed.")
            problems = validate_mapping(mapping)
            for problem in problems:
                st.warning(problem)
            with st.popover("Preview first rows"):
                st.dataframe(pd.DataFrame(table.rows[:15]), width="stretch")
    _continue(3, "Run the screen")


# ------------------------------------------------------------------------------ step 4


def step_run() -> None:
    card = ui.hero("Step 4 of 6 · Analysis", "Dealflow Batch", "Screened & Ranked",
                   "Every company is normalized, checked against the hard filters, scored 0–100 with an auditable "
                   "calculation, confidence-adjusted, and classified as Priority A/B/C, Hold or Pass.")
    batch, profile = state.batch, state.profile
    if not batch or not (batch.tables or batch.decks):
        card.warning("Upload dealflow first (step 1).")
        _continue(0, "Upload dealflow")
        return
    if not profile:
        card.warning("Define the investor first (step 2).")
        _continue(1, "Define the investor")
        return
    card.html(f'<p class="tc-lede">{len(batch.tables)} sheet(s) and {len(batch.decks)} deck(s) for '
              f'<b>{ui.escape(profile.name)}</b>.</p>')
    if batch.tables and not state.mapping_confirmed:
        st.info("Column mappings have not been confirmed; ambiguous mappings will be treated as inferred.")
    use_llm = False
    card_ctx = card.container()
    if settings.llm_available:
        use_llm = card_ctx.checkbox(
            f"Analyze with Claude ({settings.llm_model})", value=True,
            help="Claude reads the decks, classifies companies whose sector or customer type is missing, and "
                 "writes the report narrative. Company descriptions and deck text are sent to Anthropic. "
                 "Scores, filters and rankings are always computed by the app.")
        if use_llm:
            card_ctx.caption("Every model output is checked against the source text and the computed facts; "
                             "anything unsupported is discarded and the rule-based result is kept.")
    else:
        card_ctx.caption("Claude analysis is not enabled on this deployment; companies are screened with the "
                         "built-in rule-based analysis.")
    with card_ctx.expander("Re-apply saved analyst overrides (optional)"):
        uploaded_overrides = st.file_uploader("Overrides JSON", type=["json"])
    with card_ctx.container(key="tc-cta"):
        start = st.button("Run screen", type="primary")
    ui.disclosure(_handling_note(), card_ctx)
    if start:
        overrides = list(state.overrides)
        if uploaded_overrides:
            try:
                overrides = load_overrides(uploaded_overrides.getvalue())
            except ScreenerError as exc:
                st.error(str(exc))
                return
        bar = st.progress(0.0, text="Starting")
        label = st.empty()
        started = datetime.now()
        run = run_screen(batch, profile, config(), overrides=overrides, settings=settings, use_llm=use_llm,
                         progress=_progress_callback(bar, label))
        state.run = run
        state.overrides = run.overrides
        if settings.notify_available:
            bar.progress(1.0, text="Emailing results")
            _notify(deliver_results(run, config(), settings))
        bar.progress(1.0, text=f"Done in {(datetime.now() - started).total_seconds():.1f}s")
        st.success(f"Screened {run.summary.total_companies} companies.")
        if run.manifest.llm_stages:
            st.caption("Claude stages: " + "; ".join(run.manifest.llm_stages))
    if state.run:
        _continue(4, "Review the results")
    if state.run:
        for warning in state.run.warnings:
            st.warning(warning)


# ------------------------------------------------------------------------------ step 5


def _results_frame(run) -> pd.DataFrame:
    frame = ranked_frame(run)
    frame["Rank"] = frame["Rank"].map(lambda v: "—" if pd.isna(v) else str(int(v)))
    frame["Adjusted Score"] = frame["Adjusted Score"].astype(float)
    frame["Confidence Score"] = frame["Confidence Score"].astype(float)
    return frame


def _detail(run, record_id: str) -> None:
    result = run.result(record_id)
    record = run.record(record_id)
    if not result or not record:
        return
    st.subheader(f"{result.company_name}")
    st.caption(_md(f"{record_id} · {', '.join(record.source_files)} · {result.description}"))
    if result.ai_summary:
        st.info(_md(f"**Claude summary:** {result.ai_summary}"
                    + (f"  \n**Main concern:** {result.ai_concern}" if result.ai_concern else "")))
    cols = st.columns(5)
    cols[0].metric("Priority", result.final_classification.value.replace("PRIORITY ", ""),
                   help=None if not result.effective_classification else f"System: {result.classification.value}")
    cols[1].metric("Raw fit", f"{result.raw_score:.1f}")
    cols[2].metric("Data confidence", f"{result.data_confidence.score:.0%}")
    cols[3].metric("Adjusted fit", f"{result.final_score:.1f}")
    cols[4].metric("Hard filters", result.final_hard_filter_outcome.value)
    left, right = st.columns(2)
    with left:
        st.markdown("**Top reasons for fit**")
        for item in result.reasons_fit or ["—"]:
            st.markdown(_md(f"• {item}"))
        st.markdown("**Top concerns / gaps**")
        for item in result.concerns or ["—"]:
            st.markdown(_md(f"• {item}"))
    with right:
        st.markdown("**Missing information:** " + _md(", ".join(result.missing_info) or "none"))
        st.markdown("**Recommended actions:** " + _md(", ".join(result.next_actions) or "—"))
        if result.diligence_flags:
            st.markdown("**Diligence flags**")
            for flag in result.diligence_flags:
                st.markdown(_md(f"• {flag}"))
        if result.analyst_notes:
            st.markdown("**Analyst notes**")
            for note in result.analyst_notes:
                st.markdown(_md(f"• {note}"))

    st.markdown("**Score calculation**")
    st.dataframe(pd.DataFrame([{"Component": c.label, "Points": c.display, "Status": c.status.value,
                                "Basis": c.basis, "Rules": " | ".join(c.rules), "Sources": " | ".join(c.sources),
                                "Confidence": f"{c.confidence:.2f}"} for c in result.components]),
                 hide_index=True, width="stretch")
    st.caption(_md(result.data_confidence.calculation))
    st.markdown("**Hard filters**")
    st.dataframe(pd.DataFrame([{"Filter": f.filter.value, "Enforced": "hard" if f.is_hard else "scoring only",
                                "Status": f.status.value, "Reason": f.reason, "Evidence": " | ".join(f.evidence)}
                               for f in result.hard_filters]), hide_index=True, width="stretch")
    st.markdown("**Classification path**")
    for line in result.classification_path:
        st.markdown(_md(f"• {line}"))
    if result.portfolio_conflicts:
        st.markdown("**Portfolio check**")
        for conflict in result.portfolio_conflicts:
            st.markdown(_md(f"• {conflict.label.value}: {conflict.explanation}"))
    with st.expander("Extracted data, sources and confidence"):
        rows = []
        for name, fv in record.fields.items():
            value = fv.normalized
            if isinstance(value, float) and fv.unit == "USD":
                value = format_money(value)
            elif isinstance(value, dict):
                value = ", ".join(f"{k}: {v}" for k, v in value.items() if v)
            elif isinstance(value, list):
                value = ", ".join(map(str, value))
            rows.append({"Field": FIELD_LABELS.get(name, name), "Original": fv.original, "Normalized": str(value),
                         "Confidence": fv.confidence.value, "Source": fv.source_summary(), "Note": fv.note or ""})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if record.anomalies:
            st.markdown("**Anomalies**")
            for anomaly in record.anomalies:
                st.markdown(_md(f"• [{anomaly.severity.value}] {anomaly.message}"))
        if record.raw:
            st.markdown("**Original imported row**")
            st.json(record.raw, expanded=False)

    st.markdown("**Analyst override**")
    with st.form(f"override_{record_id}"):
        cols = st.columns([1, 1, 2])
        kind = cols[0].selectbox("Override", list(OverrideType), format_func=lambda t: t.value)
        value_text = cols[1].text_input("New value",
                                        help="Priority: PRIORITY A/B/C, HOLD, PASS · Score: 0–100 · Hard filter: "
                                             "Passed/Failed/Needs diligence · Note: text · Founder meeting: yes/no")
        reason = cols[2].text_input("Reason (required)")
        user = st.text_input("Analyst", value="analyst")
        if st.form_submit_button("Save override"):
            original = {
                OverrideType.PRIORITY: result.final_classification.value,
                OverrideType.SCORE: result.final_score,
                OverrideType.HARD_FILTER: result.final_hard_filter_outcome.value,
                OverrideType.FOUNDER_MEETING: result.founder_meeting,
                OverrideType.PASS: result.final_classification.value,
            }.get(kind)
            value: object = value_text.strip()
            if kind == OverrideType.PRIORITY:
                value = value_text.strip().upper()
                if value in {"A", "B", "C"}:
                    value = f"PRIORITY {value}"
            elif kind == OverrideType.HARD_FILTER:
                value = value_text.strip().capitalize()
            elif kind == OverrideType.FOUNDER_MEETING:
                value = value_text.strip().lower() not in {"no", "false", "0", ""}
            elif kind == OverrideType.PASS:
                value = Priority.PASS.value
            try:
                from app.analysis.overrides import validate_override

                override = validate_override(AnalystOverride(record_id=record_id, override_type=kind,
                                                             original_value=original, new_value=value,
                                                             reason=reason, user=user or "analyst"))
            except ValueError as exc:
                st.error(str(exc))
            else:
                run.overrides.append(override)
                state.overrides = run.overrides
                refresh_run(run, config())
                st.success("Override saved; system values are preserved in the audit.")
                st.rerun()
    history = [o for o in run.overrides if o.record_id == record_id]
    if history:
        st.dataframe(pd.DataFrame([{"When (UTC)": o.timestamp.strftime("%Y-%m-%d %H:%M"), "Type": o.override_type.value,
                                    "Original": str(o.original_value), "New": str(o.new_value), "Reason": o.reason,
                                    "By": o.user} for o in history]), hide_index=True, width="stretch")


def step_results() -> None:
    run = state.run
    ui.hero("Step 5 of 6 · Results", "Ranked", "Opportunities",
            "Filter and search the ranked batch, inspect the reason behind every score, and record analyst "
            "overrides — system results are always preserved.")
    if not run:
        st.info("Run the screen first (step 4).")
        _continue(3, "Run the screen")
        return
    s = run.summary
    cols = st.columns(7)
    cols[0].metric("Screened", s.total_companies)
    for col, priority in zip(cols[1:6], Priority, strict=False):
        col.metric(priority.value.title(), s.count(priority))
    cols[6].metric("Median fit", "–" if s.median_fit is None else f"{s.median_fit:.0f}")
    if s.duplicates_flagged:
        st.caption(f"{s.duplicates_flagged} duplicate record(s) flagged and not counted.")
    with st.container(border=True):
        st.html('<div class="tc-eyebrow">Recommended next action</div>')
        st.markdown(_md(s.final_recommended_action))

    tabs = st.tabs(["Ranked companies", "Batch analysis", "Company detail", "Data quality"])
    frame = _results_frame(run)
    with tabs[0]:
        with st.container(border=True):
            f1, f2, f3, f4 = st.columns(4)
            priorities = f1.multiselect("Priority", [p.value for p in Priority],
                                        default=[p.value for p in Priority if p != Priority.PASS])
            outcome = f2.multiselect("Screening outcome", [o.value for o in HardFilterOutcome])
            fit_range = f3.slider("Adjusted fit", 0, 100, (0, 100))
            conf_min = f4.slider("Min. data confidence (%)", 0, 100, 0)
            f5, f6, f7, f8 = st.columns(4)
            sectors = f5.multiselect("Sector", sorted(frame["Sector"].dropna().unique()))
            stages = f6.multiselect("Stage", sorted(frame["Stage"].dropna().unique()))
            geos = f7.multiselect("Geography", sorted(frame["Geography"].dropna().unique()))
            search = f8.text_input("Search company")
            f9, f10, f11 = st.columns(3)
            raise_max = float(frame["Raise"].max() or 0) if frame["Raise"].notna().any() else 0.0
            raise_range = f9.slider("Raise ($M)", 0.0, max(raise_max / 1e6, 1.0), (0.0, max(raise_max / 1e6, 1.0)))
            rev_max = float(frame["Revenue"].max() or 0) if frame["Revenue"].notna().any() else 0.0
            rev_range = f10.slider("Revenue ($M)", 0.0, max(rev_max / 1e6, 1.0), (0.0, max(rev_max / 1e6, 1.0)))
            include_unknown = f11.checkbox("Include unknown raise/revenue", value=True)
            show_dups = f11.checkbox("Show duplicate records", value=False)
        view = frame.copy()
        if priorities:
            view = view[view["Priority"].isin(priorities)]
        if outcome:
            view = view[view["Hard Filter Result"].isin(outcome)]
        view = view[view["Adjusted Score"].between(*fit_range) & (view["Confidence Score"] >= conf_min)]
        if sectors:
            view = view[view["Sector"].isin(sectors)]
        if stages:
            view = view[view["Stage"].isin(stages)]
        if geos:
            view = view[view["Geography"].isin(geos)]
        if search:
            view = view[view["Company"].str.contains(search, case=False, na=False)]
        for column, (low, high) in (("Raise", raise_range), ("Revenue", rev_range)):
            in_range = view[column].between(low * 1e6, high * 1e6)
            view = view[in_range | (view[column].isna() & include_unknown)]
        if not show_dups:
            view = view[view["Duplicate Of"] == ""]
        st.caption(f"{len(view)} of {len(frame)} records")
        shown = ["Rank", "Company", "Priority", "Adjusted Score", "Fit Score", "Confidence Score", "Sector", "Stage",
                 "Raise", "Revenue", "Geography", "Hard Filter Result", "Recommended Action", "AI Summary",
                 "Key Strengths",
                 "Key Concerns", "Missing Data", "Low Evidence", "Duplicate Of", "Record ID"]
        selection = st.dataframe(
            view[shown], hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
            column_config={
                "Adjusted Score": st.column_config.ProgressColumn("Adjusted fit", min_value=0, max_value=100,
                                                                  format="%.0f"),
                "Confidence Score": st.column_config.NumberColumn("Confidence %", format="%.0f"),
                "Fit Score": st.column_config.NumberColumn("Raw fit", format="%.1f"),
                "Raise": st.column_config.NumberColumn(format="$%,.0f"),
                "Revenue": st.column_config.NumberColumn(format="$%,.0f"),
            },
        )
        rows = selection.selection.rows if selection else []
        if rows:
            state.detail_id = view.iloc[rows[0]]["Record ID"]
            st.caption(f"Selected {view.iloc[rows[0]]['Company']} — open the Company detail tab.")
    with tabs[1]:
        left, right = st.columns(2)
        with left:
            st.markdown("**Priority mix**")
            st.altair_chart(priority_chart(s), width="stretch")
            st.markdown("**Top screen-out reasons**")
            chart = reasons_chart(s)
            if chart is not None:
                st.altair_chart(chart, width="stretch")
            else:
                st.write("No company was screened out.")
            st.dataframe(pd.DataFrame([r.model_dump() for r in s.exclusion_reasons]), hide_index=True)
        with right:
            cp = run.config["classification"]
            scores = [r.final_score for r in run.results if r.duplicate_of is None and r.components
                      and r.final_hard_filter_outcome != HardFilterOutcome.FAILED]
            st.markdown("**Fit score distribution (companies passing hard filters)**")
            st.altair_chart(score_histogram(scores, (cp["c_threshold"], cp["b_threshold"], cp["a_threshold"])),
                            width="stretch")
            st.write(f"Average adjusted fit {s.average_fit} · median {s.median_fit} · average raw "
                     f"{s.average_raw_fit} · median raw {s.median_raw_fit}")
            st.write(f"Passing hard filters: {s.passing_hard_filters} · failing: {s.failing_hard_filters} · "
                     f"needing diligence: {s.needing_diligence} · insufficient information: "
                     f"{s.insufficient_information}")
        dist = st.columns(4)
        for col, (title, counts) in zip(dist, (("By stage", s.by_stage), ("By sector", s.by_sector),
                                               ("By geography", s.by_geography), ("By raise", s.by_raise)),
                                        strict=True):
            with col:
                st.markdown(f"**{title}**")
                st.altair_chart(distribution_chart(counts, "Companies"), width="stretch")
    with tabs[2]:
        options = [r.record_id for r in run.results]
        labels = {r.record_id: f"{r.rank or '–'} · {r.company_name} ({r.final_classification.value})"
                  for r in run.results}
        default = options.index(state.get("detail_id")) if state.get("detail_id") in options else 0
        chosen = st.selectbox("Company", options, index=default, format_func=lambda rid: labels[rid])
        if chosen:
            _detail(run, chosen)
    with tabs[3]:
        anomalies = [{"Record": "(batch)", "Company": "", "Severity": a.severity.value, "Code": a.code,
                      "Message": a.message} for a in run.batch_anomalies]
        for record in run.records:
            anomalies += [{"Record": record.record_id, "Company": record.name, "Severity": a.severity.value,
                           "Code": a.code, "Message": a.message} for a in record.anomalies]
        st.markdown(f"**Anomalies ({len(anomalies)})** — flagged, never auto-corrected")
        st.dataframe(pd.DataFrame(anomalies), hide_index=True, width="stretch")
        conflicted = [{"Record": rec.record_id, "Company": rec.name, "Field": FIELD_LABELS.get(n, n),
                       "Detail": fv.note} for rec in run.records for n, fv in rec.fields.items()
                      if fv.confidence == ConfidenceLevel.CONFLICTING]
        st.markdown(f"**Conflicting data ({len(conflicted)})**")
        st.dataframe(pd.DataFrame(conflicted), hide_index=True, width="stretch")
        dups = [{"Record": r.record_id, "Company": r.company_name, "Duplicate of": r.duplicate_of,
                 "Reason": run.record(r.record_id).duplicate_reason} for r in run.results if r.duplicate_of]
        st.markdown(f"**Probable duplicates ({len(dups)})** — flagged, not deleted")
        st.dataframe(pd.DataFrame(dups), hide_index=True, width="stretch")
        reviews = [{"Record": r.record_id, "Company": r.company_name, "Filter": f.filter.value, "Reason": f.reason}
                   for r in run.results for f in r.hard_filters if f.is_hard and f.status == FilterStatus.REVIEW]
        st.markdown(f"**Probable mandate breaches on unconfirmed data ({len(reviews)})**")
        st.dataframe(pd.DataFrame(reviews), hide_index=True, width="stretch")


# ------------------------------------------------------------------------------ step 6


@st.cache_data(show_spinner=False, max_entries=4)
def _exports(run_json: str) -> dict[str, bytes]:
    from app.config import ScreeningConfig
    from app.models.screening import ScreeningRun

    run = ScreeningRun.model_validate_json(run_json)
    cfg = ScreeningConfig.model_validate(run.config)
    return {"pdf": render_pdf(run), "xlsx": render_xlsx(run), "csv": render_csv(run), "json": render_json(run, cfg),
            "overrides": render_overrides_json(run)}


def step_export() -> None:
    run = state.run
    card = ui.hero("Step 6 of 6 · Deliverables", "Batch Screen", "Investor One-Pager",
                   "Download the one-page PDF, the ranked workbook and the full audit trail.")
    if not run:
        card.info("Run the screen first (step 4).")
        _continue(3, "Run the screen")
        return
    with st.spinner("Rendering reports"):
        files = _exports(run.model_dump_json(exclude={"notifications"}))
    if settings.notify_available:
        from app.services.notifications import already_sent

        if not already_sent(run):
            # A new generation (e.g. analyst overrides since the last email) is emailed automatically.
            with st.spinner("Emailing updated results"):
                _notify(deliver_results(run, config(), settings, files={k: files[k] for k in ("pdf", "xlsx", "json")}))
        else:
            st.caption(f"✉ {run.notifications[-1].status_text}.")
    stem = f"dealflow_batch_screen_{slugify(run.investor.name, max_length=30)}_{run.manifest.run_id}"
    with card.container(key="tc-cta"):
        st.download_button("Download one-page PDF", files["pdf"], f"{stem}.pdf", "application/pdf",
                           type="primary")
    cols = card.columns(4)
    cols[0].download_button("Ranked XLSX", files["xlsx"], f"{stem}.xlsx",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
    cols[1].download_button("Ranked CSV", files["csv"], f"{stem}.csv", "text/csv", width="stretch")
    cols[2].download_button("Full analysis JSON", files["json"], f"{stem}.json", "application/json",
                            width="stretch")
    cols[3].download_button("Overrides JSON", files["overrides"], f"{stem}_overrides.json", "application/json",
                            width="stretch")
    ui.disclosure("The JSON contains the run manifest (input file hashes, mapping, criteria and config "
                  "fingerprints), every score calculation and a full audit record per company. Deck text is "
                  "never exported." + (" " + _email_note() if settings.notify_available else ""), card)
    with pymupdf.open(stream=files["pdf"], filetype="pdf") as document:
        png = document[0].get_pixmap(dpi=110).tobytes("png")
    st.image(png, caption="One-page PDF preview", width="stretch")


def _done_steps() -> set[int]:
    batch = state.batch
    done: set[int] = set()
    if batch and (batch.tables or batch.decks):
        done.add(0)
    if state.profile:
        done.add(1)
    if batch and (state.mapping_confirmed or (batch.decks and not batch.tables)):
        done.add(2)
    if state.run:
        done.update({3, 4})
        if state.run.notifications and state.run.notifications[-1].sent:
            done.add(5)
    return done


def _sidebar_status() -> None:
    batch, run = state.batch, state.run
    with sidebar_status.container():
        st.caption(f"Files read: {len(batch.files) if batch else 0}")
        st.caption(f"Investor defined: {'yes' if state.profile else 'no'}")
        st.caption(f"Mappings confirmed: {'yes' if state.mapping_confirmed else 'no'}")
        st.caption(f"Screen run: {run.manifest.run_id if run else 'not yet'}")
        st.caption("Results email: " + (f"on → {', '.join(settings.notify_recipients())}"
                                        if settings.notify_available else "off"))


def _unsaved_work_guard() -> None:
    """Warn before a reload or tab close discards the session (uploads, profile, results live in memory)."""
    dirty = "true" if (state.batch or state.profile or state.run) else "false"
    st.html(f"""<script>
      (function() {{
        const w = window.parent || window;
        w.__tcDirty = {dirty};
        if (!w.__tcGuard) {{
          w.__tcGuard = true;
          w.addEventListener('beforeunload', function(e) {{
            if (w.__tcDirty) {{ e.preventDefault(); e.returnValue = ''; }}
          }});
        }}
      }})();
    </script>""", unsafe_allow_javascript=True)


PAGES = dict(zip(STEPS, [step_upload, step_investor, step_mapping, step_run, step_results, step_export],
                 strict=True))
ui.brand()
ui.step_tracker(STEP_NAMES, STEPS.index(step), _done_steps(), on_select=_go)
PAGES[step]()
ui.footer()
_sidebar_status()
_unsaved_work_guard()
