# Dealflow Batch Screener — Design

This document records the design decisions made before implementation (spec §29):
repository review, architecture, packages, data models, scoring mathematics and PDF layout.

## 1. Repository review

`DealflowBatchScreener/` was empty. Sibling TEN Capital projects were reviewed for reuse:

| Reused from `VCMatchFinder` | Adapted as |
|---|---|
| PyMuPDF page/table parser | `app/ingestion/pdf_reader.py` |
| python-pptx parser (groups, tables, charts, notes; LibreOffice `.ppt` conversion) | `app/ingestion/pptx_reader.py` |
| Money parsing (`$2.5mm`, `USD 750k`, ranges) | `app/extraction/normalization.py` (extended with currencies and header unit hints) |
| Text helpers (`normalize_name`, `sanitize_filename`) | `app/utils/text.py` |
| Open Sans fonts + TEN Capital footer logo + palette | `app/assets/`, `app/reports/theme.py` |
| Claude structured-output pattern with local grounding checks | `app/services/llm.py` |

The parent `CLAUDE.md` TEN Capital footer standard is applied to the PDF.

## 2. Architecture

```text
app/
  app.py                    Streamlit UI (Upload → Investor → Mapping → Run → Results → Export)
  cli.py                    Headless runner (acceptance test, automation)
  pipeline.py               Orchestration; the only module that wires stages together
  config.py                 Settings (env) + ScreeningConfig (config/screening.toml)
  models/                   Pydantic models: enums, investor, company, screening, audit
  ingestion/                File readers → ImportedTable / DeckDocument; crm_mapper
  extraction/               taxonomy, normalization, deck field extraction, record building,
                            thesis interpretation, confidence rules, QC anomaly checks
  screening/                hard_filters, scoring, confidence adjustment, classification,
                            portfolio_conflict
  analysis/                 duplicate_detection, ranking, batch_analysis, overrides, audit
  reports/                  pdf_report (one page), excel_report (xlsx/csv), json_report, charts
  services/llm.py           Optional Claude integration (off by default)
  utils/                    logging (redacting), validation (upload safety), text, files
config/screening.toml       Weights, thresholds, confidence factors, FX, limits
sample_data/                Synthetic generator + generated files
tests/                      pytest suite
```

Data flow:

```text
uploads ─► validation ─► readers ─► ImportedTable(s) ──► crm_mapper ─► ColumnMapping (user-editable)
                           │                                   │
                           └─► DeckDocument(s) ─► deck extractor ─┐
                                                                  ▼
                            record builder: CompanyRecord (original + normalized + confidence + sources)
                                                                  ▼
                            QC anomalies ─► duplicates ─► portfolio conflicts
                                                                  ▼
                            hard filters ─► scoring ─► confidence adjustment ─► classification
                                                                  ▼
                            ranking ─► overrides ─► batch analysis ─► reports + audit bundle
```

Every stage is a pure function of its inputs plus `ScreeningConfig`, so a run is reproducible
from the saved JSON bundle (inputs hash, config hash, criteria snapshot, overrides).

## 3. Packages

pandas, openpyxl, xlrd (legacy .xls), python-pptx, PyMuPDF, pydantic, pydantic-settings,
reportlab, matplotlib, rapidfuzz, streamlit; optional `anthropic`; pytest for tests.

## 4. Data models (Pydantic)

* `SourceEvidence` — `source_type` (crm_field, crm_notes, deck, llm_deck, analyst, derived),
  `source_file`, `locator` (column/row or slide), `excerpt`.
* `FieldValue` — `original`, `normalized`, `unit`, `confidence`, `sources[]`, `observations[]`
  (every observed value, kept for conflicts), `note`.
* `CompanyRecord` — `record_id`, `name`, `raw` (untouched imported row), `fields: dict[str, FieldValue]`,
  `source_files`, `anomalies`, `duplicate_of`, `processing_errors`.
* `InvestmentCriteria` — typed criteria + `origins: dict[str, CriterionOrigin]`
  (EXPLICIT / INFERRED / UNKNOWN) + `hard_filters: set[HardFilterType]`.
  Validation downgrades any hard filter whose criterion is INFERRED or unset (never silently
  converting an inference into an exclusion) and records a warning.
* `InvestorProfile` — name, type, criteria, thesis text, `ThesisInterpretation`, portfolio.
* `ScoreComponent`, `HardFilterResult`, `DataConfidence`, `PortfolioConflict`,
  `ScreeningResult`, `AnalystOverride`, `BatchSummary`, `CompanyAudit`, `RunManifest`.

## 5. Confidence levels

| Level | Assigned when |
|---|---|
| VERIFIED | Two independent sources agree (CRM field and deck), or an analyst confirmed it |
| HIGH_CONFIDENCE | One explicit source: an exactly/synonym-mapped CRM column, or a labeled deck statement |
| INFERRED | Derived: fuzzy-mapped column, keyword classification of a description, unlabeled deck pattern, LLM value not verifiable against slide text |
| MISSING | No source |
| CONFLICTING | Sources disagree (numeric difference > `conflict_tolerance`, default 10%, or different stages) |

Confidence factors (configurable): VERIFIED 1.0, HIGH 0.9, INFERRED 0.6, CONFLICTING 0.4, MISSING 0.

## 6. Hard filters

A hard filter can only **FAIL** when all hold:
1. the filter is enabled as hard by the user,
2. its criterion is EXPLICIT,
3. the company value exists with VERIFIED or HIGH_CONFIDENCE evidence.

Otherwise the outcome is `PASS`, `UNKNOWN` (data missing → diligence), `REVIEW` (probable fail
on INFERRED or CONFLICTING data, or a sector adjacent to a preferred one) or `NOT_APPLIED`.
Missing data never fails a filter. Criteria that are configured but not hard are still evaluated
(`is_hard = false`) so explanations can mention soft mismatches; they affect only the score.

## 7. Scoring mathematics

Let component *i* have weight *wᵢ* (default 20/15/15/15/15/5/5/5/5) and fraction *fᵢ* ∈ [0,1]
produced by explicit decision rules (see `app/screening/scoring.py`; every rule emits its basis
text). Component status is one of EVIDENCED, PARTIAL, MISSING, NOT_CONFIGURED.

* NOT_CONFIGURED (investor gave no criterion) → excluded; its weight is redistributed:
  `wᵢ' = wᵢ · 100 / Σ_{configured} w`.
* MISSING (criterion configured, company data absent) → neutral credit `fᵢ = m` (default m = 0.5).
  Missing data is not treated as weakness; the confidence term removes its unearned credit.

**Raw Fit** `R = Σ wᵢ' · fᵢ` (0–100).

**Component confidence** `cᵢ` = the lowest confidence factor among the fields the rule used
(MISSING components → 0).

**Data Confidence** `C = Σ wᵢ' · cᵢ / 100` (0–1).

**Confidence-Adjusted Fit** `A = R · (α + (1 − α) · C)` with α = 2/3 (`confidence_floor`).
Example: R = 87, C = 0.72 → A = 87 · (0.667 + 0.333 · 0.72) = 79.
At zero confidence a score keeps two-thirds of its raw value; the adjustment is monotone in C,
so better evidence can only raise a score.

### Component rules (fractions)

| Component | Rule |
|---|---|
| Thesis (20) | Thesis themes T (from thesis interpretation + analyst key terms). f = min(1, matched / min(3, \|T\|)). Company text absent → MISSING |
| Sector (15) | preferred ∩ company sectors ≠ ∅ → 1.0 (+ subsector match not required); same sector group → 0.5; excluded → 0; otherwise 0 |
| Stage (15) | in preferred set → 1.0; 1 ordinal step away → 0.5; 2 → 0.2; else 0 |
| Check/Round (15) | weighted sub-rules: round size in range 0.40 (≤25% outside → half), allocation 0.25 (remaining = raise − committed ≥ max check → full, ≥ min check → 0.6, else 0), ownership 0.20 (max check / post-money ≥ target → full, else proportional), lead/follow 0.15 |
| Traction (15) | revenue ≥ $1M → 1.0; ≥ $250K → 0.8; > 0 → 0.6; paying customers → 0.5; pilots/LOIs → 0.35; explicit pre-revenue, none → 0.1; growth ≥ 100% +0.1 (cap 1); below investor revenue minimum → cap 0.4 |
| Geography (5) | HQ country/region in focus → 1.0; only served geography matches → 0.6; else 0 |
| Business model (5) | share of configured preferences met (B2B/B2C, model types, hardware/software) |
| Market (5) | TAM ≥ minimum → 1.0; ≥ 50% of minimum → 0.5; else 0.2. No minimum: ≥ $1B 1.0, ≥ $500M 0.6, else 0.3 |
| Strategic (5) | portfolio CONFLICT 0; REVIEW 0.5; synergy or strategic keyword match 1.0; no obvious conflict 0.8 |

## 8. Classification (thresholds configurable)

Evaluated in order; the first matching rule wins and is recorded in the audit path.

1. Any hard filter FAIL → **PASS** (reason = failed filters).
2. `C < hold_confidence` (0.40) or ≥ 2 critical fields (sector, stage, raise) missing → **HOLD**.
3. `A ≥ a_threshold` (75) and `C ≥ a_min_confidence` (0.60) → **PRIORITY A**
   (`A ≥ 75` with lower confidence → **B**, flagged "limited evidence").
4. `A ≥ b_threshold` (60) → **PRIORITY B**.
5. `A ≥ c_threshold` (45) → **PRIORITY C**.
6. Otherwise → **PASS** (low overall fit, not a mandate breach).

Caps: any hard filter in REVIEW caps the result at **PRIORITY C**; portfolio CONFLICT caps at
**PRIORITY C** unless portfolio conflict is a hard filter (then rule 1 applies).

## 9. Ranking

Survivors (A, B, C, HOLD; duplicates excluded) are sorted by
`(priority order, A desc, C desc, thesis f desc, check f desc, traction f desc, name)`.
Using the confidence-adjusted score as the primary key prevents high scores built on
inferred or missing data from outranking evidenced ones; records with `C < 0.6` also carry a
`LOW EVIDENCE` flag in every output.

## 10. PDF layout (US Letter, 612 × 792 pt)

| Region | Geometry |
|---|---|
| Margins | 36 pt left/right, 32 pt top, 58 pt bottom (footer zone) |
| Title band | "DEALFLOW BATCH SCREEN", 18 pt Open Sans Bold, navy; subtitle 8 pt |
| Row 1 | Investor Profile (262 pt) · Batch Summary KPI tiles + priority bar (270 pt) |
| Top Matches | 8-column table, 7.2 pt, up to 10 rows (reduction ladder 10→8→6→5) |
| Row 2 | Screen-out Analysis bars (262 pt) · Diligence Flags (270 pt) |
| Recommended Next Action | callout box, 8 pt |
| Footer | "Confidential – for recipients only." then TEN Capital footer line (7 pt Open Sans, centered, logo 48 × 18 pt) |

The layout is defined by the report structure template
(`app/reports/templates/dealflow_batch_screen.template.json`; spec in `docs/report_structure_template.md`).

One page is an invariant: the renderer builds, counts pages, and walks a reduction ladder
(fewer rows, fewer flags, shorter text) until the document fits. Tests enforce it.

## 11. Implementation notes

* Thesis inferences never widen an explicit exclusion list; they are stored as
  `inferred_exclusions` and halve the thesis-fit fraction instead.
* "B2B Software" is also derived for software-group sectors (or SaaS software products) sold to
  businesses, with the weaker of the two input confidences.
* The Pipedrive `Deal - Value` column is an ambiguous synonym (score 80 → INFERRED) until the analyst
  confirms the mapping; `Deal - Stage` is the pipeline stage and maps to CRM status.
* XLSX is read with openpyxl so error cells (`#REF!`) survive for QC; CSV is read with the `csv`
  module so preamble rows do not truncate the table.
* The JSON export stores records once (inside the per-company audits).

## 12. Security

Uploads are validated by extension *and* magic bytes, size-limited, written under a
per-session temporary directory with sanitized names and removed afterwards. ZIP members are
checked for path traversal, count, and total uncompressed size. The logging filter drops deck
text unless `DBS_DEBUG_LOG_TEXT=true`. Secrets come only from environment variables. An
UI has no login (open access by decision). Exported spreadsheet cells are neutralized against
formula injection. LLM use requires `DBS_LLM_ENABLED=true`, an API key, and per-run consent.
