"""Portfolio conflict check: keyword and sector overlap between a prospect and each portfolio
company. Heuristic and explainable — labels are CONFLICT, REVIEW or NO OBVIOUS CONFLICT, and a
company is only excluded if the investor made portfolio conflict a hard filter."""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

from app.config import PortfolioParams
from app.extraction import taxonomy as tx
from app.models.company import CompanyRecord
from app.models.enums import ConflictLabel
from app.models.investor import PortfolioCompany
from app.models.screening import PortfolioConflict
from app.utils.text import extract_domain, keywords, normalize_name

BROAD_SECTORS = {"B2B Software", "AI / Machine Learning", "Data & Analytics"}
_LABEL_ORDER = {ConflictLabel.CONFLICT: 0, ConflictLabel.REVIEW: 1, ConflictLabel.NONE: 2}


@dataclass
class _Profile:
    name_key: str
    domain: str | None
    sectors: set[str]
    words: set[str]
    customers: set[str]


def _specific(sectors: set[str]) -> set[str]:
    narrow = sectors - BROAD_SECTORS
    return narrow or sectors


def _portfolio_profile(pc: PortfolioCompany) -> _Profile:
    text = " ".join(x for x in (pc.sector, pc.subsector, pc.description) if x)
    sectors = set(tx.classify_sectors(" ".join(x for x in (pc.sector, pc.subsector) if x)).sectors) or \
        set(tx.classify_sectors(text).sectors)
    return _Profile(normalize_name(pc.name), extract_domain(pc.website), sectors,
                    keywords(" ".join(x for x in (pc.subsector, pc.description) if x)),
                    set(tx.classify_customer_type(" ".join(x for x in (pc.customer_type, pc.description) if x))))


def build_portfolio_profiles(portfolio: list[PortfolioCompany]) -> list[tuple[PortfolioCompany, _Profile]]:
    return [(pc, _portfolio_profile(pc)) for pc in portfolio]


def check_conflicts(record: CompanyRecord, profiles: list[tuple[PortfolioCompany, _Profile]],
                    params: PortfolioParams) -> list[PortfolioConflict]:
    if not profiles:
        return []
    sectors = set(record.value("sector") or [])
    text = " ".join(str(record.value(n)) for n in ("description", "technology") if record.has(n))
    text += " " + " ".join(record.value("subsector") or [])
    words = keywords(text)
    customers = set(record.value("customer_type") or [])
    name_key = normalize_name(record.name)
    domain = record.value("website")
    found: list[PortfolioConflict] = []
    for pc, prof in profiles:
        if (domain and prof.domain and domain == prof.domain) or (
                name_key and prof.name_key and fuzz.ratio(name_key, prof.name_key) >= 95):
            found.append(PortfolioConflict(label=ConflictLabel.CONFLICT, portfolio_company=pc.name,
                                           relation="already in portfolio", overlap_score=1.0,
                                           explanation=f"{record.name} matches existing portfolio company {pc.name}."))
            continue
        shared = sorted(words & prof.words)
        denominator = min(len(words), len(prof.words)) or 1
        overlap = len(shared) / denominator
        same_sector = bool(_specific(sectors) & _specific(prof.sectors))
        same_group = bool({tx.sector_group(s) for s in sectors} & {tx.sector_group(s) for s in prof.sectors})
        terms = ", ".join(shared[:6])
        if same_sector and overlap >= params.conflict_overlap and len(shared) >= 3:
            label, relation = ConflictLabel.CONFLICT, "direct competitor"
        elif same_sector and overlap >= params.review_overlap and len(shared) >= 2:
            label, relation = ConflictLabel.REVIEW, "potential conflict"
        elif same_group and overlap >= params.review_overlap and len(shared) >= 2:
            label, relation = ConflictLabel.REVIEW, "adjacent company"
        elif customers & prof.customers and len(shared) >= 2 and not same_sector:
            label, relation = ConflictLabel.NONE, "strategic synergy"
        else:
            continue
        sector_text = ", ".join(sorted(_specific(sectors) & _specific(prof.sectors))) or "related sectors"
        found.append(PortfolioConflict(
            label=label, portfolio_company=pc.name, relation=relation, overlap_score=round(overlap, 2),
            overlap_terms=shared[:8],
            explanation=f"{relation.capitalize()}: {pc.name} ({sector_text}); shared terms: {terms or 'none'} "
                        f"(overlap {overlap:.0%})."))
    found.sort(key=lambda c: (_LABEL_ORDER[c.label], -c.overlap_score))
    return found[:5]


def conflict_label(conflicts: list[PortfolioConflict]) -> ConflictLabel:
    labels = [c.label for c in conflicts]
    if ConflictLabel.CONFLICT in labels:
        return ConflictLabel.CONFLICT
    if ConflictLabel.REVIEW in labels:
        return ConflictLabel.REVIEW
    return ConflictLabel.NONE
