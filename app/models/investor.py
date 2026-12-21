"""Investor profile and investment criteria.

Every criterion carries an origin: EXPLICIT (entered or stated outright by the investor),
INFERRED (read from thesis language such as "we tend to prefer"), or UNKNOWN. Hard filters are
only honored for EXPLICIT criteria; anything else is downgraded to a scoring preference and
reported, so an inference is never silently converted into an exclusion.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import (
    CriterionOrigin,
    HardFilterType,
    InvestorType,
    LeadPreference,
    Tolerance,
)

#: Which criterion fields each hard filter depends on (any one being set enables it).
HARD_FILTER_FIELDS: dict[HardFilterType, tuple[str, ...]] = {
    HardFilterType.SECTOR: ("preferred_sectors",),
    HardFilterType.EXCLUDED_SECTOR: ("excluded_sectors",),
    HardFilterType.STAGE: ("preferred_stages",),
    HardFilterType.GEOGRAPHY: ("geographic_focus",),
    HardFilterType.RAISE_RANGE: ("min_raise", "max_raise"),
    HardFilterType.CHECK_SIZE: ("min_check", "max_check"),
    HardFilterType.REVENUE_MIN: ("min_revenue",),
    HardFilterType.TRACTION: ("traction_required",),
    HardFilterType.BUSINESS_MODEL: ("excluded_business_models", "customer_type_preference",
                                    "product_type_preference"),
    HardFilterType.CAPITAL_INTENSITY: ("capital_intensity_tolerance",),
    HardFilterType.REGULATORY: ("regulatory_tolerance",),
    HardFilterType.PORTFOLIO_CONFLICT: (),
}

EXCLUSION_FIELDS = frozenset({"excluded_sectors", "excluded_business_models"})


class InvestmentCriteria(BaseModel):
    preferred_sectors: list[str] = Field(default_factory=list)
    excluded_sectors: list[str] = Field(default_factory=list)
    preferred_subsectors: list[str] = Field(default_factory=list)
    preferred_stages: list[str] = Field(default_factory=list)
    min_raise: float | None = Field(default=None, ge=0)
    max_raise: float | None = Field(default=None, ge=0)
    min_check: float | None = Field(default=None, ge=0)
    max_check: float | None = Field(default=None, ge=0)
    lead_preference: LeadPreference | None = None
    geographic_focus: list[str] = Field(default_factory=list)
    min_revenue: float | None = Field(default=None, ge=0)
    traction_required: bool | None = None
    min_market_size: float | None = Field(default=None, ge=0)
    business_models: list[str] = Field(default_factory=list)
    excluded_business_models: list[str] = Field(default_factory=list)
    customer_type_preference: list[str] = Field(default_factory=list)  # B2B, B2C, B2B2C, B2G
    product_type_preference: list[str] = Field(default_factory=list)  # Software, Hardware, Hybrid
    regulatory_tolerance: Tolerance | None = None
    capital_intensity_tolerance: Tolerance | None = None
    min_ownership_pct: float | None = Field(default=None, ge=0, le=100)
    follow_on_reserve_pct: float | None = Field(default=None, ge=0, le=100)
    time_horizon_years: float | None = Field(default=None, ge=0)
    liquidity_objectives: str | None = None
    return_objectives: str | None = None
    strategic_priorities: list[str] = Field(default_factory=list)
    key_terms: list[str] = Field(default_factory=list)
    origins: dict[str, CriterionOrigin] = Field(default_factory=dict)
    hard_filters: list[HardFilterType] = Field(default_factory=list)
    #: Exclusions read from thesis language as inferences; they lower scores but never exclude.
    inferred_exclusions: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ranges(self) -> InvestmentCriteria:
        if self.min_raise is not None and self.max_raise is not None and self.min_raise > self.max_raise:
            raise ValueError("Minimum raise cannot exceed maximum raise.")
        if self.min_check is not None and self.max_check is not None and self.min_check > self.max_check:
            raise ValueError("Minimum check size cannot exceed maximum check size.")
        return self

    def is_set(self, name: str) -> bool:
        value = getattr(self, name, None)
        return value not in (None, [], "")

    def origin(self, name: str) -> CriterionOrigin:
        if not self.is_set(name):
            return CriterionOrigin.UNKNOWN
        return self.origins.get(name, CriterionOrigin.EXPLICIT)

    def effective_hard_filters(self, *, has_portfolio: bool = False) -> tuple[set[HardFilterType], list[str]]:
        """Hard filters that may actually exclude companies, plus downgrade warnings."""
        enabled: set[HardFilterType] = set()
        warnings: list[str] = []
        for hard in dict.fromkeys(self.hard_filters):
            if hard == HardFilterType.PORTFOLIO_CONFLICT:
                if has_portfolio:
                    enabled.add(hard)
                else:
                    warnings.append("Portfolio conflict is a hard filter but no portfolio was provided; ignored.")
                continue
            names = [n for n in HARD_FILTER_FIELDS[hard] if self.is_set(n)]
            if hard == HardFilterType.TRACTION and self.traction_required is not True:
                names = []
            if not names:
                warnings.append(f"'{hard.value}' is marked hard but its criterion is not set; ignored.")
                continue
            explicit = [n for n in names if self.origin(n) == CriterionOrigin.EXPLICIT]
            if not explicit:
                warnings.append(
                    f"'{hard.value}' relies on an inferred criterion ({', '.join(names)}); "
                    "applied as a scoring preference only. Confirm it to make it a hard filter."
                )
                continue
            enabled.add(hard)
        return enabled, warnings

    def fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]


class ThesisRule(BaseModel):
    """One structured rule read from a thesis, with its evidence sentence."""

    field: str
    value: Any
    origin: CriterionOrigin
    evidence: str
    as_exclusion: bool = False

    @field_validator("origin")
    @classmethod
    def _not_unknown(cls, value: CriterionOrigin) -> CriterionOrigin:
        if value == CriterionOrigin.UNKNOWN:
            raise ValueError("A thesis rule must be EXPLICIT or INFERRED.")
        return value


class ThesisInterpretation(BaseModel):
    method: str = "rules"  # rules | llm
    investor_name: str | None = None
    rules: list[ThesisRule] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)
    unknown_criteria: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def explicit(self) -> list[ThesisRule]:
        return [r for r in self.rules if r.origin == CriterionOrigin.EXPLICIT]

    def inferred(self) -> list[ThesisRule]:
        return [r for r in self.rules if r.origin == CriterionOrigin.INFERRED]


class PortfolioCompany(BaseModel):
    name: str
    sector: str | None = None
    subsector: str | None = None
    description: str | None = None
    website: str | None = None
    customer_type: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Portfolio company name is required.")
        return value


class InvestorProfile(BaseModel):
    name: str = "Investor"
    investor_type: InvestorType = InvestorType.VENTURE_FUND
    mandate_summary: str | None = None
    criteria: InvestmentCriteria = Field(default_factory=InvestmentCriteria)
    thesis_text: str | None = None
    thesis: ThesisInterpretation | None = None
    portfolio: list[PortfolioCompany] = Field(default_factory=list)

    def apply_thesis(self, interpretation: ThesisInterpretation, *, include_inferred: bool = True) -> list[str]:
        """Merge thesis rules into criteria without overwriting explicit user entries.

        Returns human-readable notes describing each change.
        """
        notes: list[str] = []
        crit = self.criteria
        for rule in interpretation.rules:
            if rule.origin == CriterionOrigin.INFERRED and not include_inferred:
                continue
            name = rule.field
            if not hasattr(crit, name):
                continue
            current = getattr(crit, name)
            existing_origin = crit.origins.get(name)
            if isinstance(current, list):
                values = rule.value if isinstance(rule.value, list) else [rule.value]
                if name in EXCLUSION_FIELDS and rule.origin == CriterionOrigin.INFERRED:
                    # Never widen an exclusion list with an inference; keep it as a soft signal.
                    soft = crit.inferred_exclusions.setdefault(name, [])
                    added = [v for v in values if v not in soft and v not in current]
                    soft.extend(added)
                    if added:
                        notes.append(f"{name}: inferred {', '.join(map(str, added))} kept as a "
                                     "scoring signal only (not a hard exclusion)")
                    continue
                added = [v for v in values if v not in current]
                if not added:
                    continue
                setattr(crit, name, current + added)
                if not current:
                    crit.origins[name] = rule.origin
                if (name == "excluded_sectors" and rule.origin == CriterionOrigin.EXPLICIT
                        and HardFilterType.EXCLUDED_SECTOR not in crit.hard_filters):
                    # An explicit "we do not invest in / we avoid X" is an exclusion by definition.
                    crit.hard_filters = [*crit.hard_filters, HardFilterType.EXCLUDED_SECTOR]
                    notes.append("hard filter: Excluded sector enabled (explicit exclusion in the thesis)")
                notes.append(f"{name}: added {', '.join(map(str, added))} ({rule.origin.value.lower()})")
            else:
                if current not in (None, "") and existing_origin != CriterionOrigin.INFERRED:
                    continue
                setattr(crit, name, rule.value)
                crit.origins[name] = rule.origin
                notes.append(f"{name}: set to {rule.value} ({rule.origin.value.lower()})")
        if interpretation.investor_name and (not self.name or self.name.strip() in {"", "Investor"}):
            self.name = interpretation.investor_name
            notes.append(f"investor name: set to {interpretation.investor_name}")
        self.thesis = interpretation
        merged_terms = list(dict.fromkeys(crit.key_terms + interpretation.themes))
        if merged_terms != crit.key_terms:
            crit.key_terms = merged_terms
        return notes
