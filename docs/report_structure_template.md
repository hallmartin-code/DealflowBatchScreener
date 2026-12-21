# DEALFLOW BATCH SCREEN — Report Structure Template

<!-- Generated from app/reports/templates/dealflow_batch_screen.template.json by `python -m app.cli template`. Edit the JSON, not this file. -->

Template `dealflow_batch_screen` v1.0.0. One-page investor summary of a screened dealflow batch: who the investor is, how the batch performed against the mandate, which companies to review first, why others were screened out, what data needs diligence, and the recommended next step.

This template contains structure only: sections, fields, formats, limits and placeholders. It holds no company, investor or batch data. Every value is filled from a screening run.

## Page

| Property | Value |
|---|---|
| Size | US Letter portrait (612 × 792 pt) |
| Margins | left 36 · right 36 · top 30 · bottom 58 pt |
| Columns | left 258 pt · gap 12 pt · right 270 pt |
| Pages | exactly 1 |
| Font | Open Sans |
| Priority colors | PRIORITY A `#1F3864`, PRIORITY B `#2E75B6`, PRIORITY C `#7FA7D6`, HOLD `#C98A1B`, PASS `#D5D9DF` |

## Layout

```text
DEALFLOW BATCH SCREEN
[Investor name] · screened [Screen date] · [N] companies · from [source files] · run [run id] · [analysis assisted by model, if used]
Row 1: INVESTOR PROFILE (left) | BATCH SUMMARY (right)
Row 2: TOP MATCHES (full)
Row 3: SCREEN-OUT ANALYSIS (left) | DILIGENCE FLAGS (right)
Row 4: RECOMMENDED NEXT ACTION (full)
Confidential – for recipients only.
[Document Title]   [PAGE#]   Compiled on [DATE] by TEN Capital Network   [TEN Capital Logo]
```

## Header

**Title:** `DEALFLOW BATCH SCREEN` (Open Sans Bold, 18 pt)

**Subtitle** (fields joined with ` · `):

| Field | Label | Source | Format | Limit | Placeholder | If empty |
|---|---|---|---|---|---|---|
| `investor_name` | Investor | `investor.name` | text |  | [Investor name] |  |
| `screen_date` | Screened | `manifest.created_at` | date:%B %d, %Y |  | [Screen date] |  |
| `companies_screened` | Companies | `summary.total_companies` | integer |  | [N] |  |
| `source_files` | Sources | `manifest.input_files[].name` | list:3 |  | [source files] | uploaded files |
| `run_id` | Run | `manifest.run_id` | text |  | [run id] |  |
| `analysis_mode` | Analysis | `manifest.llm_model` | flag |  | [analysis assisted by model, if used] |  |

## 1. INVESTOR PROFILE

*Row 1, left column · type `key_value`.* The mandate the batch was screened against. Values come only from the investor profile; unset criteria show the empty text.

| Field | Label | Source | Format | Limit | Placeholder | If empty |
|---|---|---|---|---|---|---|
| `investor_type` | Investor type | `investor.investor_type` | text |  | [Investor type] | Not provided |
| `mandate` | Mandate | `investor.mandate_summary \| investor.thesis_text` | text | 150 chars | [Mandate summary] | Not provided |
| `preferred_sectors` | Preferred sectors | `criteria.preferred_sectors` | list |  | [Preferred sectors] | Any |
| `excluded_sectors` | Excluded | `criteria.excluded_sectors + criteria.inferred_exclusions['excluded_sectors'] (soft)` | list |  | [Excluded sectors] | None |
| `stages` | Stage | `criteria.preferred_stages` | stage_range |  | [Stage range] | Any |
| `check_range` | Check range | `criteria.min_check, criteria.max_check` | money_range |  | [$ min–$ max] | Any |
| `round_size` | Round size | `criteria.min_raise, criteria.max_raise` | money_range |  | [$ min–$ max] | Any |
| `geography` | Geography | `criteria.geographic_focus` | list |  | [Geographic focus] | Any |
| `traction` | Traction | `criteria.traction_required, criteria.min_revenue` | traction_requirement |  | [Required / Not required; revenue minimum] | Not required |
| `hard_filters` | Hard filters | `criteria.hard_filters` | list |  | [Hard filters enforced] | None |

## 2. BATCH SUMMARY

*Row 1, right column · type `kpi_panel`.* Batch-level outcome of the screen. Counts exclude records flagged as duplicates.

**KPI tiles** (left to right):

| Field | Label | Source | Format | Limit | Placeholder | If empty |
|---|---|---|---|---|---|---|
| `companies_screened` | Companies screened | `summary.total_companies` | integer |  | [N] |  |
| `priority_a` | Priority A | `summary.priority_counts['PRIORITY A']` | integer |  | [N] |  |
| `priority_b` | Priority B | `summary.priority_counts['PRIORITY B']` | integer |  | [N] |  |
| `priority_c` | Priority C | `summary.priority_counts['PRIORITY C']` | integer |  | [N] |  |
| `hold` | Hold | `summary.priority_counts['HOLD']` | integer |  | [N] |  |
| `pass` | Pass | `summary.priority_counts['PASS']` | integer |  | [N] |  |
| `median_fit` | Median fit score | `summary.median_fit` | score |  | [#] | – |

**Priority bar:** Stacked bar of all five categories with a labeled legend (category and count); color is never the only identifier. Categories: PRIORITY A, PRIORITY B, PRIORITY C, HOLD, PASS.

**Detail line:**

| Field | Label | Source | Format | Limit | Placeholder | If empty |
|---|---|---|---|---|---|---|
| `passed_hard_filters` | passed hard filters | `summary.passing_hard_filters` | integer |  | [N] |  |
| `failed_hard_filters` | failed | `summary.failing_hard_filters` | integer |  | [N] |  |
| `duplicates_flagged` | duplicates flagged | `summary.duplicates_flagged` | integer |  | [N] |  |
| `average_confidence` | avg. data confidence | `summary.average_confidence` | percent |  | [%] | – |

**Chart `fit_distribution`** (histogram, optional): Distribution of confidence-adjusted fit scores for companies that passed hard filters, with the C, B and A thresholds marked.

## 3. TOP MATCHES

*Row 2, full column · type `table`.* Highest-ranked Priority A–C companies in rank order. Duplicates, Hold and Pass companies are not listed.

**Rows:** results where rank is set and final priority is A, B or C, ordered by rank; 5–10 rows. Title suffix: `(showing {shown} of {total} Priority A–C)`.

| Column | Label | Width (pt) | Source | Format | Limit | Placeholder |
|---|---|---|---|---|---|---|
| `rank` | Rank | 26 | `result.rank` | integer |  | [#] |
| `company` | Company | 150 | `result.company_name` | text_bold | 34 chars | [Company name] |
| ↳ sub-line | | | `result.ai_headline \| result.reasons_fit[0] \| result.next_actions[0]` | 5.8 pt | 46 chars | [Top reason for fit] |
| `sector` | Sector | 104 | `result.sector` | text | 30 chars | [Sector] |
| `stage` | Stage | 50 | `result.stage` | text |  | [Stage] |
| `raise` | Raise | 44 | `result.raise_display` | money |  | [$ raise] |
| `fit` | Fit | 30 | `result.final_score` | score_bold |  | [0–100] |
| `confidence` | Confidence | 66 | `result.data_confidence.score, result.data_confidence.label` | percent_label |  | [%] [Level] |
| `priority` | Priority | 70 | `result.final_classification` | priority_chip |  | [Priority] |

**Markers:** `†` = low evidence; `*` = analyst override

**Footnotes:**

- Fit = confidence-adjusted Investor Fit Score (0–100); Confidence = share of the score backed by verified or explicit data. (always)
- † low evidence — confirm before relying on the rank. (when any listed row has low evidence)
- * analyst override. (when any listed row has an analyst override)

**If empty:** No company reached Priority A, B or C.

## 4. SCREEN-OUT ANALYSIS

*Row 3, left column · type `bar_list`.* Most common reasons companies were marked Pass, as a share of all Pass companies.

**Items:** summary.exclusion_reasons ordered by count; 3–5 items.

| Field | Label | Source | Format | Limit | Placeholder | If empty |
|---|---|---|---|---|---|---|
| `reason` | Reason | `reason.reason` | text | 34 chars | [Screen-out reason] |  |
| `share` | Share of Pass | `reason.pct` | percent_bar |  | [%] |  |
| `count` | Companies | `reason.count` | integer_in_parentheses |  | ([N]) |  |

**Allowed reasons:** Sector mismatch, Excluded sector, Stage mismatch, Geography mismatch, Raise outside mandate, Check size mismatch, Revenue below minimum, No commercial traction, Business model excluded, Capital intensity outside mandate, Regulatory profile outside mandate, Portfolio conflict, Low overall fit (below Priority C threshold), Analyst marked as pass

**Footnote:** Share of the {pass_count} companies marked Pass citing each reason; a company can fail several filters. Missing data never causes a Pass.

**If empty:** No company was screened out.

## 5. DILIGENCE FLAGS

*Row 3, right column · type `bullet_list`.* Material data issues to resolve before relying on the ranking, in priority order. Only flag types that occur are shown.

**Items:** 3–6, highest priority first.

| Priority | Flag | Pattern |
|---|---|---|
| 0 | `conflicting_data` | [N] conflicting-data record(s) — e.g. [Company]: [field] ([source A value] vs [source B value]) |
| 0 | `portfolio_conflicts` | [N] portfolio conflict/review — [Company] vs [Portfolio company] ([relation]) |
| 1 | `unconfirmed_top_companies` | [N] Priority A/B need revenue or round-size confirmation ([companies]) |
| 1 | `probable_breaches` | [N] probable mandate breaches on unconfirmed data — [filter (N)] |
| 2 | `duplicates` | [N] probable duplicate record(s) flagged, not counted separately |
| 2 | `hold` | [N] on Hold for missing core data (sector, stage or round size) |
| 2 | `anomalies` | [N] data-quality anomalies — [anomaly type (N)] |
| 3 | `low_evidence` | [N] ranked companies with low data confidence (< [threshold]) |

**If empty:** No material diligence flags.

## 6. RECOMMENDED NEXT ACTION

*Row 4, full column · type `callout`.* Deterministic guidance assembled from the batch counts; no free-form advice.

**Source:** `summary.ai_recommended_action | summary.recommended_action`

**Placeholder:** [Review the [N] Priority A opportunities first. [N] require confirmation of revenue, round size or conflicting data before founder outreach. Then work through [N] Priority B matches. Request decks or core data for [N] companies on Hold. Resolve conflicting data on [N] records.]

**Sentence rules:**

- If any Priority A: 'Review the {n} Priority A opportunities first.' plus how many need confirmation.
- Else if any Priority B: 'No company met every core criterion with strong evidence; start with the {n} Priority B companies.'
- Else: 'No company in this batch is a strong or potential match.'
- If Priority A and B both exist: 'Then work through {n} Priority B matches.'
- If any Hold: 'Request decks or core data for {n} companies on Hold.'
- If any conflicting data: 'Resolve conflicting data on {n} records.'

## Footer

1. `Confidential – for recipients only.` — Open Sans Italic, 7 pt, centered.
2. TEN Capital footer: `[Document Title]   [PAGE#]   Compiled on [DATE] by TEN Capital Network   [TEN Capital Logo]` — Open Sans 7 pt, centered; logo `TEN_Capital_logo_footer.png` at 48 × 18 pt.

## One-page reduction ladder

Tried in order until the report fits on one page.

| Step | Top-match rows | Reason sub-lines | Diligence flags | Screen-out reasons | Histogram |
|---|---|---|---|---|---|
| 1 | 10 | yes | 6 | 5 | yes |
| 2 | 10 | no | 6 | 5 | yes |
| 3 | 8 | no | 5 | 5 | yes |
| 4 | 8 | no | 5 | 4 | no |
| 5 | 7 | no | 4 | 4 | no |
| 6 | 6 | no | 4 | 3 | no |
| 7 | 5 | no | 3 | 3 | no |

## Rules

- The report is always exactly one page; overflow is resolved by the reduction ladder, never by a second page.
- Every value is taken from the screening run; nothing is written that the run does not contain.
- Text uses ink colors; priority colors appear only on marks and always next to a text label.
- Missing values show the field's empty text, never an estimate.
