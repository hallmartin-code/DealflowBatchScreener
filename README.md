# TEN Capital Dealflow Batch Screener

Upload a batch of companies (Dealum, Pipedrive or any CRM export, pitch decks, or a ZIP of decks), define an
investor's mandate, and get every company screened, scored, ranked and explained. The output is a one-page
**DEALFLOW BATCH SCREEN** PDF plus ranked XLSX/CSV and a full JSON audit.

The application tells an investor not only which companies rank highest, but **why** each fits, why others were
screened out, how reliable the underlying data is, and what to review next.

| Principle | How it is enforced |
|---|---|
| Evidence over inference | Every field keeps its original value, normalized value, source (file, column/row or slide) and a confidence label: VERIFIED, HIGH CONFIDENCE, INFERRED, MISSING or CONFLICTING. |
| Missing ≠ weak | Missing data never fails a hard filter (it is UNKNOWN). Missing score components get neutral credit and zero confidence. |
| Inference ≠ rule | Thesis language is split into EXPLICIT and INFERRED rules. Only explicit criteria can be hard filters, and only VERIFIED / HIGH CONFIDENCE data can fail them. |
| Deterministic scoring | All filters, scores, thresholds and rankings are Python rules. Every component shows points, maximum, basis, rules and cited sources. |
| Auditability | Each run records input file hashes, the column mapping, config and criteria fingerprints, every observation, calculation, classification step and analyst override. |

---

## Quick start

```bash
pip install -r requirements.txt
python sample_data/generate_samples.py        # synthetic sample data (already included)
streamlit run app/app.py                      # web UI on http://localhost:8501

# headless (acceptance test)
python -m app.cli screen sample_data/pipedrive_export_120.xlsx sample_data/decks.zip \
    --investor sample_data/investor_acceptance.json --confirm-mappings --out output

pytest                                         # full test suite
```

Requires Python 3.11+. All bundled sample data is **synthetic**.

## Workflow (UI)

1. **Upload dealflow**: CSV/TSV, XLSX/XLS, PDF, PPTX (PPT via LibreOffice if installed), ZIP.
2. **Define investor**: investor type, sectors (preferred/excluded/subsectors), stages, raise and check ranges,
   lead/follow, geography, revenue and traction requirements, TAM minimum, business model / B2B-B2C /
   hardware-software preferences, regulatory and capital-intensity tolerance, ownership, reserves, horizon,
   liquidity and return objectives, thesis themes, strategic priorities, **hard filters**, and portfolio
   companies. Paste a thesis and click *Interpret thesis* to convert it into rules (explicit / inferred / unknown).
   Profiles can be saved and loaded as JSON.
3. **Review mapping**: see how every imported column was mapped (exact, synonym, contains, fuzzy, content) and
   correct it. Confirmed mappings are treated as explicit; unconfirmed fuzzy/ambiguous ones (e.g. Pipedrive
   `Deal - Value`) yield INFERRED values.
4. **Run screen**: progress bar; optional model-assisted deck extraction (with consent).
5. **Review results**: ranked table with filters (priority, fit, sector, stage, geography, raise, revenue,
   confidence, outcome) and search; batch charts; per-company detail with score calculation, hard filters,
   classification path, sources and anomalies; analyst overrides.
6. **Export**: one-page PDF, XLSX, CSV, JSON (full audit) and overrides JSON (re-apply in a later run).

## Report structure template

The one-page PDF's structure lives in
[`app/reports/templates/dealflow_batch_screen.template.json`](app/reports/templates/dealflow_batch_screen.template.json):
section order and titles, field labels and data sources, formats, column widths, character limits,
placeholders, footnotes, the TEN Capital footer and the one-page reduction ladder. It contains no company data.
The PDF renderer reads it, and `python -m app.cli template` regenerates the blank references:

* [`docs/report_structure_template.md`](docs/report_structure_template.md) — field-by-field specification
* [`docs/report_structure_template.pdf`](docs/report_structure_template.pdf) — the page with placeholders only

To change the report layout, edit the JSON, run `python -m app.cli template`, and run the tests (they check that
the template validates, the report follows it, and the docs are in sync).

## Icons

`app/static/` is the public directory (Streamlit `enableStaticServing`, served at `/app/static/`):
`ten-capital-icon.png` (512 px source, used as the browser favicon via `st.set_page_config(page_icon=…)` and as the
header mark), `favicon.ico` (16/32/48), `favicon-16x16.png`, `favicon-32x32.png`, `favicon-48x48.png`,
`icon-192.png`, `apple-touch-icon.png` and `site.webmanifest`.

## Architecture

```text
app/
  app.py                 Streamlit UI            cli.py        headless runner
  pipeline.py            orchestration           config.py     settings (env) + screening config (TOML)
  models/                Pydantic: enums, company, investor, screening (results, overrides, audit, manifest)
  ingestion/             csv/excel/pdf/pptx readers, zip dispatch + cache, crm_mapper
  extraction/            taxonomy, normalization, company_extractor (decks/notes), records (build + derive),
                         confidence (reconciliation), quality (anomalies), thesis (rules)
  screening/             hard_filters, scoring, classification, portfolio_conflict, explanations, engine
  analysis/              duplicate_detection, ranking, batch_analysis, overrides, audit
  reports/               pdf_report (one page), template (+ templates/*.json), template_preview (blank PDF),
                         excel_report (xlsx/csv), json_report, charts, theme
  services/llm.py        optional Claude integration
  utils/                 logging (confidential filter), validation (upload safety), text
config/screening.toml    weights, thresholds, confidence factors, FX rates, limits
docs/DESIGN.md           design decisions, scoring mathematics, PDF layout
```

## Scoring (defaults; all configurable)

| Component | Points | Rule |
|---|---|---|
| Investment thesis fit | 20 | thesis themes matched in description/sector; full credit at 3 matches |
| Sector fit | 15 | preferred 1.0 · same sector group 0.5 · other/excluded 0 |
| Stage fit | 15 | in target set 1.0 · one stage away 0.5 · two 0.2 |
| Check / round fit | 15 | round size in range, open allocation vs. check, ownership at post-money, lead/follow |
| Traction fit | 15 | revenue ladder ($1M+ / $250K+ / >0), customers, pilots/LOIs, growth bonus, revenue-minimum cap |
| Geography fit | 5 | HQ in focus 1.0 · only served market 0.6 |
| Business model fit | 5 | share of B2B/B2C, model, hardware/software preferences met |
| Market opportunity | 5 | TAM vs. investor minimum (or $1B / $500M default bands) |
| Strategic / portfolio fit | 5 | conflict 0 · review 0.5 · synergy/priority match 1.0 · none 0.8 |

* **Unconfigured components** are removed and their weight is redistributed.
* **Missing data** earns neutral credit (50%) and zero confidence.
* **Data confidence** C = Σ(component max × component confidence) / 100, where component confidence is the
  weakest input's factor (VERIFIED 1.0, HIGH 0.9, INFERRED 0.6, CONFLICTING 0.4, MISSING 0).
* **Confidence-adjusted fit** = Raw × (⅔ + ⅓ × C). Example: 87 raw at 72% confidence → 79.

**Classification**, in order: any hard filter FAIL → **PASS**; confidence < 40% or ≥ 2 of sector/stage/raise missing
→ **HOLD**; adjusted ≥ 75 with confidence ≥ 60% → **A** (≥ 75 with less evidence → B); ≥ 60 → **B**; ≥ 45 → **C**;
otherwise **PASS** (low fit). A probable breach on unconfirmed data, or a portfolio conflict, caps at **C**.

**Ranking**: priority, adjusted fit, confidence, thesis fit, check fit, traction fit. Records below 60% confidence
are marked *LOW EVIDENCE* everywhere.

## Data handling

* **Mapping**: Pipedrive (`Deal - …`, `Organization - …`, `Person - …`), Dealum and generic headers; pipeline
  stages (`Deal - Stage`) are CRM status, not funding stage. Multiple location, note and founder columns are combined.
* **Normalization**: `$2.5mm` → 2,500,000 USD; €/£/CA$ etc. converted at the configured rates (noted);
  header units such as `($M)` or `(in thousands)`; bare unit-less numbers are flagged, not guessed; ranges,
  percentages, multiples (3x), counts, runway, dates, stages (Seed+, Series A-1, Pre-A), US states/cities, countries
  and regions, sectors (29 canonical sectors in 9 groups).
* **Decks**: every slide is read (text, tables, charts, speaker notes). Labeled statements are HIGH CONFIDENCE;
  keyword classifications are INFERRED; projections and targets are ignored as traction. Decks are linked to CRM
  rows by website domain, deck-link column or company name; unmatched decks become new companies.
* **Conflicts**: two explicit sources that disagree (e.g. CRM ARR $1.8M vs deck $1.3M) → CONFLICTING, both values
  kept; agreement → VERIFIED.
* **Quality checks** (flagged, never auto-corrected): empty/corrupt files, unsupported PPT, formula errors
  (`#REF!`), missing/duplicate headers, invalid currency, implausible revenue/valuation/growth/margin, raise >
  valuation, committed > raise, negative values, conflicting stage labels, conflicting raise values, ARR vs MRR,
  pre-revenue with revenue, duplicates.
* **Duplicates**: same CRM ID (per source), website domain, normalized name, name similarity ≥ 92%, or ≥ 80% with a
  shared founder. Flagged with the primary record, excluded from counts, never deleted.
* **Portfolio conflicts**: keyword/sector overlap → CONFLICT / REVIEW / NO OBVIOUS CONFLICT (plus synergies);
  excludes only if *Portfolio conflict* is a hard filter.
* **Overrides**: priority, score, hard-filter status, notes, founder meeting, pass — each with reason, user and
  timestamp; system values are never modified, and overrides can be exported and re-applied.

## Performance

Files are parsed once per content hash (in-memory cache). Duplicate detection uses vectorized RapidFuzz with
blocking for very large batches. A company that fails to process becomes a HOLD with a processing-error flag; the
batch continues. 1,000 companies screen in about 2 seconds on a laptop (see `tests/test_performance.py`).

## Claude analysis

When `DBS_LLM_ENABLED=true` and `ANTHROPIC_API_KEY` are set (key from the Claude Console, server-side only),
each screen uses Claude (`claude-opus-5` by default) for the language work. The UI shows a consent notice.

| Stage | What Claude does | Guardrail |
|---|---|---|
| Deck extraction | reads every slide and returns facts with slide number and quote | quote must match the slide text; figures must appear in the quote |
| Thesis interpretation | turns thesis text into explicit / inferred rules | each rule must quote the thesis; values limited to the taxonomy |
| Company classification | assigns sector, customer type, product type, business model where the CRM left them missing or keyword-inferred | labels from the taxonomy only; must quote the company's own text; stored as INFERRED |
| Report narrative | writes the company summary, the Top Matches reason line, the main concern and the recommended next action | may only use numbers and names from the computed facts, within the template's length limits; otherwise the rule-based wording is kept |

Scores, hard filters, classifications and rankings are always computed in Python. Requests use structured JSON
output, prompt caching of the stable instructions, parallel batches (`DBS_LLM_WORKERS`), retries, and server-side
refusal fallback. If Claude is unavailable, the screen completes with the rule-based analysis and a warning.
Usage is bounded by `DBS_LLM_MAX_NARRATIVES` (30) and `DBS_LLM_MAX_CLASSIFICATIONS` (2,000, in batches of
`DBS_LLM_CLASSIFY_BATCH` = 40).

CLI: add `--llm` to `python -m app.cli screen …`.

## Results email (Resend)

After every screen, the app emails the results to `DBS_NOTIFY_TO` (default `Info@tencapital.group`) from
`DBS_NOTIFY_FROM` (default `TEN Capital Dealflow Screener <reports@tencapital.group>`, a Resend-verified domain).
The email carries the batch summary, Top Matches (with the Claude-written reason and summary when available),
screen-out reasons, diligence flags and the recommended next action, plus the one-page PDF, the ranked XLSX and —
if it fits under 20 MB — the JSON audit. Re-generating the results after analyst overrides (step 6, Export) sends
an updated email; each generation is sent once (Resend idempotency key), and a failed send never fails a screen.
The outcome is shown in the UI and stored in the run's JSON (`notifications`).

Enable with `DBS_NOTIFY_ENABLED=true` and `RESEND_API_KEY`. CLI runs email too unless `--no-email` is given.

## Deployment (Railway)

The repository is ready for Railway (`railway.json`, Railpack builder, Python 3.12 via `.python-version`,
health check `/_stcore/health`). `.railwayignore` keeps `.env` and outputs out of the upload.

```bash
railway init --name dealflow-batch-screener
railway add --service web -v "ANTHROPIC_API_KEY=..." -v DBS_LLM_ENABLED=true     -v "DBS_APP_PASSWORD=..." -v DBS_PUBLIC_DEPLOYMENT=true
railway up --service web --detach
railway domain --service web
```

Rotate the key with `railway variables --service web --set "ANTHROPIC_API_KEY=<new key>"` (this redeploys).
The app refuses to start its UI on a public deployment without `DBS_APP_PASSWORD`.

## Security

* Uploads: extension + magic-byte validation, size limit (`config/screening.toml`, Streamlit `maxUploadSize`),
  sanitized names, private temporary folder deleted after reading, ZIP path-traversal / bomb / member-count checks.
* No public API: the only interface is the Streamlit app (bind to localhost by default). The Procfile marks the
  deployment public, and the app then refuses to run until `DBS_APP_PASSWORD` is set.
* Secrets only from environment variables / `.env` (see `.env.example`).
* Logs never contain deck text unless `DBS_DEBUG_LOG_TEXT=true`.
* Exported spreadsheet cells are neutralized against formula injection. Deck text is never exported.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DBS_APP_PASSWORD` | unset | password gate for the UI |
| `DBS_PUBLIC_DEPLOYMENT` | `false` | set by the Procfile; the UI refuses to run without a password |
| `DBS_LLM_ENABLED` | `false` | enable Claude analysis |
| `ANTHROPIC_API_KEY` | unset | API key (server-side only) |
| `DBS_LLM_MODEL` | `claude-opus-5` | model id |
| `DBS_LLM_WORKERS` | `4` | parallel Claude requests |
| `DBS_NOTIFY_ENABLED` | `false` | email results after each generation |
| `RESEND_API_KEY` | unset | Resend key (sending access) |
| `DBS_NOTIFY_TO` | `Info@tencapital.group` | recipients (comma-separated) |
| `DBS_NOTIFY_FROM` | `TEN Capital Dealflow Screener <reports@tencapital.group>` | sender on a verified domain |
| `DBS_NOTIFY_REPLY_TO` | unset | optional reply-to |
| `DBS_PUBLIC_URL` | Railway domain | app link in the email |
| `DBS_LLM_MAX_NARRATIVES` | `30` | companies that get a Claude-written narrative |
| `DBS_LLM_MAX_CLASSIFICATIONS` | `2000` | companies Claude may classify per screen |
| `DBS_CONFIG_PATH` | `config/screening.toml` | scoring configuration |
| `DBS_DEBUG_LOG_TEXT` | `false` | allow confidential text in logs |
| `DBS_LOG_LEVEL` | `INFO` | log level |

## Known limitations

* Claude-written narrative covers the top ranked companies only (`DBS_LLM_MAX_NARRATIVES`).
* Deck extraction without the model is pattern-based: it reads labeled statements well and free-form prose less
  well. Image-only (scanned) decks yield little text; they are flagged.
* FX conversion uses static rates from the config file.
* Sector, customer-type and portfolio-overlap classification are keyword based and labeled INFERRED where
  derived from descriptions.
* Legacy `.ppt` needs LibreOffice; otherwise the user is asked to save as `.pptx` or PDF.
* The JSON export omits the raw `records` list from the run section because the per-company audits contain the
  same data; re-screening from the original files with the same mapping, criteria and config reproduces the run.
