"""Investor Fit scoring (docs/DESIGN.md §7).

Every component is an explicit decision rule producing a fraction in [0, 1] plus the text that
justifies it. Unconfigured components are dropped and their weight redistributed; configured
components without company data receive neutral credit and zero confidence.

    Raw      R = Σ w'ᵢ · fᵢ
    Conf     C = Σ w'ᵢ · cᵢ / 100
    Adjusted A = R · (α + (1 − α) · C)
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.config import ScreeningConfig
from app.extraction import taxonomy as tx
from app.extraction.confidence import confidence_factor
from app.extraction.normalization import format_money
from app.models.company import CompanyRecord
from app.models.enums import ComponentStatus, ConfidenceLevel, ConflictLabel
from app.models.investor import InvestorProfile
from app.models.screening import DataConfidence, PortfolioConflict, ScoreComponent
from app.screening.hard_filters import cite, company_location, lead_fit
from app.utils.text import keywords

LABELS = {
    "thesis": "Investment Thesis Fit", "sector": "Sector Fit", "stage": "Stage Fit",
    "check_round": "Check / Round Fit", "traction": "Traction Fit", "geography": "Geography Fit",
    "business_model": "Business Model Fit", "market": "Market Opportunity", "strategic": "Strategic / Portfolio Fit",
}
CONFIDENCE_FIELDS = ("name", "description", "sector", "stage", "amount_raising", "annual_revenue", "customers",
                     "headquarters", "valuation", "amount_committed", "market_size", "business_model",
                     "customer_type", "lead_investor", "website")


@dataclass
class Draft:
    configured: bool = True
    fraction: float | None = None  # None = company data missing
    basis: str = ""
    rules: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    partial: bool = False
    #: Share of the component's sub-rules that are configured but lack company data.
    missing_share: float = 0.0


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


# ------------------------------------------------------------------------------ components


def score_thesis(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    c = profile.criteria
    themes = list(dict.fromkeys(c.key_terms))
    if not themes:
        return Draft(configured=False, basis="No thesis themes defined")
    text_fields = [n for n in ("description", "technology", "subsector", "traction") if record.has(n)]
    sectors = set(record.value("sector") or [])
    models = set(record.value("business_model") or [])
    if not text_fields and not sectors:
        return Draft(fraction=None, basis="No company description or sector to compare with the thesis",
                     missing=["description"])
    blob = " ".join(str(record.value(n)) if not isinstance(record.value(n), list) else " ".join(record.value(n))
                    for n in text_fields)
    words = keywords(blob) | {w for s in sectors for w in keywords(s)}
    matched: list[str] = []
    for theme in themes:
        if theme in tx.SECTOR_BY_NAME:
            if theme in sectors:
                matched.append(theme)
        elif theme in tx.BUSINESS_MODELS:
            if theme in models:
                matched.append(theme)
        else:
            theme_words = keywords(theme)
            if theme_words and theme_words <= words:
                matched.append(theme)
    denominator = min(3, len(themes))
    fraction = _clamp(len(matched) / denominator)
    rules = [f"{len(matched)} of {len(themes)} thesis themes matched; full credit at {denominator}",
             f"matched: {', '.join(matched) or 'none'}"]
    soft_excluded = tx.expand_sector_preferences(c.inferred_exclusions.get("excluded_sectors", []))
    if sectors & soft_excluded:
        fraction *= 0.5
        rules.append(f"halved: sector {', '.join(sorted(sectors & soft_excluded))} is one the thesis tends to avoid")
    used = text_fields + (["sector"] if sectors else [])
    if fraction >= 0.7:
        basis = f"Matches thesis themes: {', '.join(matched[:4])}"
    elif matched:
        basis = f"Only {len(matched)} of {denominator} expected thesis themes matched ({', '.join(matched[:3])})"
    else:
        basis = "No thesis themes found in the company description or sector"
    return Draft(fraction=fraction, basis=basis, rules=rules, fields=used, partial=not text_fields)


def score_sector(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    c = profile.criteria
    preferred = tx.expand_sector_preferences(c.preferred_sectors + c.preferred_subsectors)
    excluded = tx.expand_sector_preferences(c.excluded_sectors + c.inferred_exclusions.get("excluded_sectors", []))
    if not preferred and not excluded:
        return Draft(configured=False, basis="No sector preferences defined")
    sectors = list(record.value("sector") or [])
    if not sectors:
        return Draft(fraction=None, basis="Company sector unknown", missing=["sector"])
    hit_excluded = sorted(set(sectors) & excluded)
    if hit_excluded:
        return Draft(fraction=0.0, basis=f"Sector {', '.join(hit_excluded)} is excluded by the investor",
                     rules=["excluded sector → 0"], fields=["sector"])
    overlap = sorted(set(sectors) & preferred)
    if overlap:
        rules = ["sector in preferred list → 1.0"]
        subsector = " ".join(record.value("subsector") or [])
        sub_hits = [s for s in c.preferred_subsectors if s.lower() in subsector.lower()]
        if sub_hits:
            rules.append(f"preferred subsector named: {', '.join(sub_hits)}")
        return Draft(fraction=1.0, basis=f"{', '.join(overlap)} is a preferred sector", rules=rules, fields=["sector"])
    if not preferred:
        return Draft(fraction=1.0, basis="Not in an excluded sector (no positive sector list)",
                     rules=["no excluded overlap → 1.0"], fields=["sector"])
    groups = {tx.sector_group(s) for s in preferred}
    adjacent = [s for s in sectors if tx.sector_group(s) in groups]
    if adjacent:
        return Draft(fraction=0.5, basis=f"{', '.join(adjacent)} is adjacent to the preferred sectors",
                     rules=["same sector group → 0.5"], fields=["sector"])
    return Draft(fraction=0.0, basis=f"{', '.join(sectors)} is outside the preferred sectors",
                 rules=["no overlap → 0"], fields=["sector"])


def score_stage(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    preferred = [s for s in profile.criteria.preferred_stages if s in tx.STAGE_ORDER]
    if not preferred:
        return Draft(configured=False, basis="No stage preference defined")
    stage = record.value("stage")
    if not stage:
        return Draft(fraction=None, basis="Funding stage unknown", missing=["stage"])
    target = f"{preferred[0]}–{preferred[-1]}" if len(preferred) > 1 else preferred[0]
    if stage in preferred:
        return Draft(fraction=1.0, basis=f"Investor targets {target}; company is raising {stage}",
                     rules=["stage in preferred set → 1.0"], fields=["stage"])
    distance = min(tx.stage_distance(stage, p) for p in preferred)
    fraction = {1: 0.5, 2: 0.2}.get(distance, 0.0)
    return Draft(fraction=fraction, basis=f"Investor targets {target}; company is {stage} "
                                          f"({distance} stage{'s' if distance > 1 else ''} away)",
                 rules=[f"{distance} ordinal step(s) away → {fraction}"], fields=["stage"])


def score_check_round(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    c = profile.criteria
    raise_amount = record.value("amount_raising")
    committed = record.value("amount_committed")
    valuation = record.value("valuation")
    subs: list[tuple[str, float, float | None, str, list[str]]] = []  # name, weight, fraction, text, fields

    if c.min_raise is not None or c.max_raise is not None:
        if not isinstance(raise_amount, (int, float)):
            subs.append(("round size", 0.40, None, "round size unknown", []))
        else:
            low = c.min_raise if c.min_raise is not None else 0.0
            high = c.max_raise if c.max_raise is not None else float("inf")
            if low <= raise_amount <= high:
                frac, text = 1.0, f"{format_money(raise_amount)} round is within the target range"
            elif raise_amount < low and raise_amount >= low * 0.75 or raise_amount > high and raise_amount <= high * 1.25:
                frac, text = 0.5, f"{format_money(raise_amount)} round is just outside the target range (≤25%)"
            else:
                frac, text = 0.0, f"{format_money(raise_amount)} round is outside the target range"
            subs.append(("round size", 0.40, frac, text, ["amount_raising"]))
    if c.min_check is not None or c.max_check is not None:
        if not isinstance(raise_amount, (int, float)):
            subs.append(("allocation", 0.25, None, "round size unknown, so allocation cannot be checked", []))
        else:
            has_committed = isinstance(committed, (int, float))
            remaining = raise_amount - (committed if has_committed else 0)
            big = c.max_check if c.max_check is not None else c.min_check
            small = c.min_check if c.min_check is not None else 0
            if remaining >= big:
                frac = 1.0
            elif remaining >= small:
                frac = 0.6
            else:
                frac = 0.0
            text = (f"{format_money(remaining)} open in the round vs. a "
                    f"{format_money(small)}–{format_money(big)} check")
            if not has_committed:
                text += " (committed amount unknown; whole round treated as open)"
            subs.append(("allocation", 0.25, frac, text,
                         ["amount_raising"] + (["amount_committed"] if has_committed else [])))
    if c.min_ownership_pct:
        check = c.max_check or c.min_check
        if not isinstance(valuation, (int, float)) or valuation <= 0 or not check:
            subs.append(("ownership", 0.20, None, "valuation unknown, so ownership cannot be estimated", []))
        else:
            fv = record.get("valuation")
            post = valuation + raise_amount if fv.unit == "pre-money" and isinstance(raise_amount, (int, float)) \
                else valuation
            ownership = check / post * 100
            frac = _clamp(ownership / c.min_ownership_pct)
            subs.append(("ownership", 0.20, frac,
                         f"a {format_money(check)} check buys ~{ownership:.1f}% at {format_money(post)} "
                         f"post-money (target {c.min_ownership_pct:g}%)", ["valuation"]))
    frac, text = lead_fit(record, c.lead_preference)
    if text != "no lead/follow preference":
        subs.append(("lead/follow", 0.15, frac, text, ["lead_investor"] if frac is not None else []))

    if not subs:
        return Draft(configured=False, basis="No round, check-size or ownership criteria defined")
    total_weight = sum(w for _n, w, _f, _t, _u in subs)
    known = [s for s in subs if s[2] is not None]
    if not known:
        return Draft(fraction=None, basis="Round size and terms unknown", rules=[s[3] for s in subs],
                     missing=["amount_raising"])
    fraction = 0.0
    rules: list[str] = []
    fields: list[str] = []
    missing: list[str] = []
    for name, weight, frac, text, used in subs:
        share = weight / total_weight
        if frac is None:
            missing.append(name)
            rules.append(f"{name} ({share:.0%}): {text} → neutral credit")
        else:
            rules.append(f"{name} ({share:.0%}): {text} → {frac:.2f}")
            fields.extend(used)
            fraction += share * frac
    return Draft(fraction=fraction, rules=rules, fields=list(dict.fromkeys(fields)), missing=missing,
                 partial=bool(missing), basis=next((s[3] for s in subs if s[2] is not None), ""),
                 missing_share=sum(w for _n, w, f, _t, _u in subs if f is None) / total_weight)


def score_traction(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    revenue = record.value("annual_revenue")
    customers = record.value("customers")
    pilots = record.value("pilots")
    lois = record.value("lois")
    growth = record.value("revenue_growth")
    min_revenue = profile.criteria.min_revenue
    fields: list[str] = []
    if isinstance(revenue, (int, float)) and revenue > 0:
        fields.append("annual_revenue")
        if revenue >= 1e6:
            frac, text = 1.0, f"{format_money(revenue)} annual revenue (≥ $1M → 1.0)"
        elif revenue >= 2.5e5:
            frac, text = 0.8, f"{format_money(revenue)} annual revenue ($250K–$1M → 0.8)"
        else:
            frac, text = 0.6, f"{format_money(revenue)} annual revenue (< $250K → 0.6)"
    elif isinstance(customers, (int, float)) and customers > 0:
        fields.append("customers")
        frac, text = 0.5, f"{customers} paying customers, revenue not reported (→ 0.5)"
    elif any(isinstance(v, (int, float)) and v > 0 for v in (pilots, lois)):
        fields.extend(n for n, v in (("pilots", pilots), ("lois", lois)) if isinstance(v, (int, float)) and v > 0)
        parts = [f"{pilots} pilots" if pilots else "", f"{lois} LOIs" if lois else ""]
        frac, text = 0.35, f"{' and '.join(p for p in parts if p)}, no revenue reported (→ 0.35)"
    elif revenue == 0 or record.value("pre_revenue"):
        fields.append("annual_revenue" if revenue == 0 else "pre_revenue")
        frac, text = 0.1, "pre-revenue with no customers, pilots or LOIs reported (→ 0.1)"
    else:
        return Draft(fraction=None, basis="No revenue, customer, pilot or LOI data",
                     missing=["revenue", "customers"])
    rules = [text]
    if isinstance(growth, (int, float)) and growth >= 100 and frac > 0.1:
        frac = min(1.0, frac + 0.1)
        rules.append(f"+0.1 for {growth:.0f}% revenue growth")
        fields.append("revenue_growth")
    if min_revenue is not None and (not isinstance(revenue, (int, float)) or revenue < min_revenue) and frac > 0.4:
        frac = 0.4
        rules.append(f"capped at 0.4: below the investor's {format_money(min_revenue)} revenue minimum")
    return Draft(fraction=frac, basis=text[0].upper() + text[1:], rules=rules, fields=fields)


def score_geography(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    focus_terms = profile.criteria.geographic_focus
    if not focus_terms:
        return Draft(configured=False, basis="No geographic focus defined")
    focuses = [f for f in (tx.parse_geo_focus(g) for g in focus_terms) if f]
    if not focuses:
        return Draft(configured=False, basis="Geographic focus not recognized")
    loc = company_location(record)
    served = record.value("geography_served") or []
    if loc is None:
        if served:
            if "Global" in served or any(f.matches(tx.parse_location(s)) for f in focuses for s in served):
                return Draft(fraction=0.6, basis=f"HQ unknown; serves {', '.join(served)}",
                             rules=["served-geography match only → 0.6"], fields=["geography_served"], partial=True)
        return Draft(fraction=None, basis="Headquarters unknown", missing=["headquarters"])
    if any(f.matches(loc) for f in focuses):
        return Draft(fraction=1.0, basis=f"Headquartered in {loc.label()}, inside {', '.join(focus_terms)}",
                     rules=["HQ inside focus → 1.0"], fields=["headquarters"])
    if served and ("Global" in served or any(f.matches(tx.parse_location(s)) for f in focuses for s in served)):
        return Draft(fraction=0.6, basis=f"HQ {loc.label()} is outside the focus but the company serves it",
                     rules=["served-geography match → 0.6"], fields=["headquarters", "geography_served"])
    return Draft(fraction=0.0, basis=f"Headquartered in {loc.label()}, outside {', '.join(focus_terms)}",
                 rules=["outside focus → 0"], fields=["headquarters"])


def score_business_model(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    c = profile.criteria
    checks: list[tuple[str, bool | None, str, str]] = []
    customers = record.value("customer_type") or []
    models = record.value("business_model") or []
    product = record.value("product_type")
    if c.customer_type_preference:
        ok = None if not customers else bool(set(customers) & set(c.customer_type_preference))
        checks.append(("customer type", ok, f"sells {'/'.join(customers) or '?'} "
                                           f"(prefers {'/'.join(c.customer_type_preference)})", "customer_type"))
    if c.business_models:
        ok = None if not models else bool(set(models) & set(c.business_models))
        checks.append(("revenue model", ok, f"model {', '.join(models) or '?'} "
                                           f"(prefers {', '.join(c.business_models)})", "business_model"))
    if c.excluded_business_models:
        ok = None if not models else not (set(models) & set(c.excluded_business_models))
        checks.append(("excluded models", ok, f"model {', '.join(models) or '?'} vs. excluded "
                                             f"{', '.join(c.excluded_business_models)}", "business_model"))
    if c.product_type_preference:
        ok = None if not product else (product in c.product_type_preference)
        checks.append(("product type", ok, f"{product or '?'} product "
                                          f"(prefers {'/'.join(c.product_type_preference)})", "product_type"))
    if not checks:
        return Draft(configured=False, basis="No business model preferences defined")
    known = [ch for ch in checks if ch[1] is not None]
    if not known:
        return Draft(fraction=None, basis="Business model and customer type unknown",
                     missing=[ch[3] for ch in checks])
    met = sum(1 for ch in known if ch[1])
    rules = [f"{name}: {text} → {'met' if ok else ('unknown' if ok is None else 'not met')}"
             for name, ok, text, _f in checks]
    return Draft(fraction=met / len(checks), rules=rules, fields=list(dict.fromkeys(ch[3] for ch in known)),
                 missing=[ch[0] for ch in checks if ch[1] is None], partial=len(known) < len(checks),
                 basis=f"{met} of {len(known)} business-model preferences met "
                       f"({'; '.join(ch[2] for ch in known)})",
                 missing_share=(len(checks) - len(known)) / len(checks))


def score_market(record: CompanyRecord, profile: InvestorProfile) -> Draft:
    tam = record.value("market_size")
    minimum = profile.criteria.min_market_size
    if not isinstance(tam, (int, float)) or tam <= 0:
        return Draft(fraction=None, basis="Market size not reported", missing=["market_size"])
    if minimum:
        if tam >= minimum:
            frac, rule = 1.0, f"TAM ≥ {format_money(minimum)} minimum → 1.0"
        elif tam >= minimum * 0.5:
            frac, rule = 0.5, f"TAM ≥ 50% of the {format_money(minimum)} minimum → 0.5"
        else:
            frac, rule = 0.2, f"TAM below half the {format_money(minimum)} minimum → 0.2"
    elif tam >= 1e9:
        frac, rule = 1.0, "TAM ≥ $1B → 1.0"
    elif tam >= 5e8:
        frac, rule = 0.6, "TAM $500M–$1B → 0.6"
    else:
        frac, rule = 0.3, "TAM < $500M → 0.3"
    return Draft(fraction=frac, basis=f"Stated market size {format_money(tam)}", rules=[rule],
                 fields=["market_size"])


def score_strategic(record: CompanyRecord, profile: InvestorProfile, conflicts: list[PortfolioConflict]) -> Draft:
    priorities = profile.criteria.strategic_priorities
    if not profile.portfolio and not priorities:
        return Draft(configured=False, basis="No portfolio or strategic priorities provided")
    text_fields = [n for n in ("description", "technology", "subsector") if record.has(n)]
    blob = " ".join(str(record.value(n)) for n in text_fields)
    matched = [p for p in priorities if keywords(p) and keywords(p) <= keywords(blob)]
    worst = next((x for x in conflicts if x.label == ConflictLabel.CONFLICT), None)
    review = next((x for x in conflicts if x.label == ConflictLabel.REVIEW), None)
    synergy = next((x for x in conflicts if x.relation == "strategic synergy"), None)
    if worst:
        return Draft(fraction=0.0, basis=f"Conflicts with portfolio company {worst.portfolio_company}",
                     rules=["portfolio CONFLICT → 0"], fields=text_fields or ["sector"])
    if not text_fields and not record.has("sector"):
        return Draft(fraction=None, basis="No description to compare with the portfolio", missing=["description"])
    if review:
        return Draft(fraction=0.5, basis=f"Possible overlap with {review.portfolio_company} ({review.relation})",
                     rules=["portfolio REVIEW → 0.5"], fields=text_fields or ["sector"])
    if matched or synergy:
        reason = (f"Matches strategic priorities: {', '.join(matched)}" if matched
                  else f"Potential synergy with {synergy.portfolio_company}")
        return Draft(fraction=1.0, basis=reason, rules=["strategic match or synergy → 1.0"],
                     fields=text_fields or ["sector"])
    return Draft(fraction=0.8, basis="No obvious portfolio conflict", rules=["no conflict, no synergy → 0.8"],
                 fields=text_fields or ["sector"], partial=not text_fields)


# ------------------------------------------------------------------------------ assembly


def _component_confidence(record: CompanyRecord, fields: list[str], cfg: ScreeningConfig) -> tuple[float, str]:
    if not fields:
        return 0.0, "no company data used"
    levels = {f: record.confidence(f) for f in fields}
    weakest = min(levels.items(), key=lambda kv: confidence_factor(kv[1], cfg.confidence_factors))
    value = confidence_factor(weakest[1], cfg.confidence_factors)
    return value, f"weakest input {weakest[0]} is {weakest[1].value} ({value:.2f})"


def score_record(record: CompanyRecord, profile: InvestorProfile, conflicts: list[PortfolioConflict],
                 cfg: ScreeningConfig) -> tuple[list[ScoreComponent], float, DataConfidence, float]:
    drafts = {
        "thesis": score_thesis(record, profile),
        "sector": score_sector(record, profile),
        "stage": score_stage(record, profile),
        "check_round": score_check_round(record, profile),
        "traction": score_traction(record, profile),
        "geography": score_geography(record, profile),
        "business_model": score_business_model(record, profile),
        "market": score_market(record, profile),
        "strategic": score_strategic(record, profile, conflicts),
    }
    weights = cfg.weights.model_dump()
    configured_total = sum(weights[k] for k, d in drafts.items() if d.configured and weights[k] > 0)
    missing_credit = cfg.scoring.missing_credit
    components: list[ScoreComponent] = []
    raw = 0.0
    conf_sum = 0.0
    for key, draft in drafts.items():
        nominal = float(weights[key])
        if not draft.configured or nominal <= 0 or configured_total <= 0:
            components.append(ScoreComponent(key=key, label=LABELS[key], nominal_max=nominal, max_points=0.0,
                                             fraction=0.0, points=0.0, status=ComponentStatus.NOT_CONFIGURED,
                                             basis=f"{draft.basis} — weight redistributed" if draft.basis
                                             else "Not configured — weight redistributed",
                                             confidence=0.0))
            continue
        max_points = nominal * 100.0 / configured_total
        missing_share = draft.missing_share
        if draft.fraction is None:
            fraction = missing_credit
            status = ComponentStatus.MISSING
            basis = f"{draft.basis} — neutral credit ({missing_credit:.0%}), not treated as weakness"
            confidence, conf_note = 0.0, "data missing"
        else:
            fraction = _clamp(draft.fraction + missing_share * missing_credit)
            status = ComponentStatus.PARTIAL if (draft.partial or missing_share) else ComponentStatus.EVIDENCED
            basis = draft.basis
            confidence, conf_note = _component_confidence(record, draft.fields, cfg)
            if missing_share:
                confidence *= 1 - missing_share
                conf_note += f"; reduced for {missing_share:.0%} missing sub-rules"
        points = round(max_points * fraction, 2)
        raw += points
        conf_sum += max_points * confidence
        components.append(ScoreComponent(
            key=key, label=LABELS[key], nominal_max=nominal, max_points=round(max_points, 2),
            fraction=round(fraction, 4), points=points, status=status, basis=basis, rules=draft.rules,
            sources=[cite(record, f) for f in dict.fromkeys(draft.fields)],
            missing=draft.missing, confidence=round(confidence, 3), confidence_note=conf_note,
        ))
    raw = round(raw, 1)
    confidence_score = round(conf_sum / 100.0, 3) if configured_total else 0.0
    floor = cfg.scoring.confidence_floor
    adjusted = round(raw * (floor + (1 - floor) * confidence_score), 1)

    levels = {f: record.confidence(f) for f in CONFIDENCE_FIELDS}
    label = "High" if confidence_score >= 0.75 else "Medium" if confidence_score >= 0.5 else "Low"
    data_conf = DataConfidence(
        score=confidence_score, label=label, field_levels=levels,
        missing_fields=[f for f, lvl in levels.items() if lvl == ConfidenceLevel.MISSING],
        inferred_fields=[f for f, lvl in levels.items() if lvl == ConfidenceLevel.INFERRED],
        conflicting_fields=[f for f, lvl in record.fields.items() if lvl.confidence == ConfidenceLevel.CONFLICTING],
        calculation=(f"Σ(component max × component confidence)/100 = {confidence_score:.2f}; "
                     f"Adjusted = {raw:.1f} × ({floor:.3f} + {1 - floor:.3f} × {confidence_score:.2f}) = {adjusted:.1f}"),
    )
    return components, raw, data_conf, adjusted
