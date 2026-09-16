"""Map arbitrary CRM/spreadsheet headers onto the standard company fields.

Matching order (first hit wins per column):
1. exact / synonym match on the full normalized header ("Organization - Name")
2. synonym match after removing a CRM object prefix ("Deal - ", "Organization - ")
3. whole-phrase containment ("Total Funding Raised (USD)" contains "funding raised")
4. fuzzy similarity (rapidfuzz) >= FUZZY_THRESHOLD
5. content sniffing for URL / email columns

Each column maps to at most one field. Single-valued fields accept one column (the best);
multi-valued fields (headquarters parts, notes, founders) accept several. Mappings scoring
below HIGH_SCORE are labeled INFERRED downstream. Users can correct everything in the UI.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from app.ingestion.documents import ImportedTable
from app.models.screening import ColumnMappingEntry

HIGH_SCORE = 90
FUZZY_THRESHOLD = 86


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    kind: str  # text longtext money percent count months stage location list date url email id
    synonyms: tuple[str, ...]
    multi: bool = False
    weak_synonyms: tuple[str, ...] = ()  # accepted, but only as INFERRED


FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Company name", "text", (
        "company", "company name", "organization", "organization name", "org name", "organisation name",
        "startup", "startup name", "name", "account name", "business name", "venture name", "company legal name",
        "legal name", "startup company name", "applicant company",
    ), weak_synonyms=("account", "venture")),
    FieldSpec("deal_title", "Deal title", "text", ("deal title", "deal name", "opportunity name", "title",
                                                   "opportunity")),
    FieldSpec("crm_id", "CRM ID", "id", (
        "id", "deal id", "record id", "crm id", "company id", "organization id", "dealum id", "startup id",
        "pipedrive id", "external id", "application id", "uid",
    )),
    FieldSpec("website", "Website", "url", (
        "website", "url", "web", "company website", "homepage", "domain", "organization website", "site",
        "web address", "company url", "website url",
    )),
    FieldSpec("email", "Contact email", "email", ("email", "contact email", "founder email", "person email",
                                                  "email address", "ceo email")),
    FieldSpec("description", "Company description", "longtext", (
        "description", "short description", "company description", "one liner", "one-liner", "oneliner",
        "elevator pitch", "summary", "about", "business description", "tagline", "pitch", "overview",
        "what they do", "product description", "company summary", "problem solution", "value proposition",
        "executive summary", "startup description", "deal description",
    )),
    FieldSpec("sector", "Sector", "text", (
        "sector", "industry", "industries", "vertical", "verticals", "market sector", "category",
        "organization industry", "focus area", "industry sector", "primary industry", "main industry",
        "industry vertical", "market",
    )),
    FieldSpec("subsector", "Subsector", "text", (
        "subsector", "sub sector", "sub-sector", "sub industry", "subindustry", "sub-industry", "niche",
        "sub vertical", "secondary industry", "tags", "keywords", "sub category", "subcategory",
    )),
    FieldSpec("business_model", "Business model", "text", (
        "business model", "revenue model", "monetization", "pricing model", "business type", "model",
    )),
    FieldSpec("customer_type", "Customer type (B2B/B2C)", "text", (
        "customer type", "b2b b2c", "b2b/b2c", "target customer", "customer segment", "market type",
        "customers type", "b2b or b2c", "target market type", "sales model",
    )),
    FieldSpec("product_type", "Product type (HW/SW)", "text", (
        "product type", "hardware software", "hardware/software", "offering type", "technology type",
    )),
    FieldSpec("headquarters", "Headquarters", "location", (
        "headquarters", "hq", "location", "city", "country", "address", "organization address",
        "hq location", "head office", "based in", "company location", "state", "hq city", "hq country",
        "hq state", "country of incorporation", "region", "organization country", "organization city",
        "company country", "company city", "company state", "headquarters location",
    ), multi=True),
    FieldSpec("geography_served", "Geography served", "location", (
        "geography", "markets served", "target markets", "geographic focus", "regions served",
        "target geography", "geographic market", "target regions", "markets",
    )),
    FieldSpec("stage", "Funding stage", "stage", (
        "stage", "funding stage", "company stage", "investment stage", "startup stage", "round stage",
        "maturity", "development stage", "series", "venture stage", "financing stage", "stage of company",
    )),
    FieldSpec("current_round", "Current round", "stage", (
        "current round", "round", "round type", "round name", "funding round", "raise type", "instrument",
        "security type", "round details", "type of round", "investment type", "financing type",
    )),
    FieldSpec("amount_raising", "Amount raising", "money", (
        "amount raising", "raising", "raise", "round size", "funding sought", "amount sought", "target raise",
        "raise amount", "investment sought", "capital sought", "seeking", "ask", "funding ask",
        "funding required", "round amount", "investment ask", "amount seeking", "target round size",
        "funding amount sought", "capital raising", "investment amount sought", "current raise",
        "size of round", "total round size", "raise size",
    ), weak_synonyms=("deal value", "value", "amount", "funding needed", "investment amount")),
    FieldSpec("amount_raised", "Amount raised to date", "money", (
        "amount raised", "raised to date", "total raised", "total funding", "capital raised", "funding to date",
        "previous funding", "prior funding", "raised so far", "total capital raised", "funding raised",
        "total funding raised", "previously raised", "raised previously", "past funding",
    )),
    FieldSpec("amount_committed", "Committed in current round", "money", (
        "committed", "amount committed", "already committed", "commitments", "soft circled", "soft commits",
        "secured", "round committed", "current round committed", "committed capital", "commitment amount",
        "amount secured", "raised in current round", "soft circled amount", "committed so far",
    )),
    FieldSpec("valuation", "Valuation", "money", (
        "valuation", "pre money", "pre-money", "pre money valuation", "post money", "post-money",
        "post money valuation", "valuation cap", "cap", "pre-money valuation", "post-money valuation",
        "company valuation", "current valuation", "note cap", "safe cap",
    )),
    FieldSpec("revenue", "Revenue", "money", (
        "revenue", "annual revenue", "revenues", "sales", "turnover", "ttm revenue", "last year revenue",
        "revenue ltm", "current revenue", "ltm revenue", "revenue to date", "trailing revenue",
        "total revenue", "revenue last 12 months", "yearly revenue",
    )),
    FieldSpec("arr", "ARR", "money", ("arr", "annual recurring revenue", "run rate", "revenue run rate",
                                      "current arr", "arr usd")),
    FieldSpec("mrr", "MRR", "money", ("mrr", "monthly recurring revenue", "monthly revenue", "current mrr")),
    FieldSpec("revenue_growth", "Revenue growth", "percent", (
        "revenue growth", "growth", "growth rate", "yoy growth", "annual growth", "cagr", "revenue growth rate",
        "yoy revenue growth", "year over year growth",
    )),
    FieldSpec("customers", "Customers", "count", (
        "customers", "customer count", "number of customers", "paying customers", "clients", "no of customers",
        "customer base", "num customers", "paying clients", "active customers",
    )),
    FieldSpec("users", "Users", "count", ("users", "active users", "mau", "monthly active users", "dau", "user count")),
    FieldSpec("pilots", "Pilots", "count", ("pilots", "pilot customers", "pilot programs", "poc", "pocs",
                                            "proofs of concept", "trials", "paid pilots", "number of pilots")),
    FieldSpec("lois", "LOIs", "count", ("lois", "letters of intent", "loi", "mous", "letters of intent signed")),
    FieldSpec("traction", "Traction summary", "longtext", ("traction", "traction summary", "key metrics",
                                                           "milestones", "achievements", "kpis", "progress")),
    FieldSpec("gross_margin", "Gross margin", "percent", ("gross margin", "gm", "gross margin pct",
                                                          "gross margins", "margin")),
    FieldSpec("burn", "Monthly burn", "money", ("burn", "burn rate", "monthly burn", "net burn", "cash burn",
                                                "monthly burn rate")),
    FieldSpec("runway", "Runway", "months", ("runway", "months of runway", "cash runway", "runway months")),
    FieldSpec("team_size", "Team size", "count", ("team size", "employees", "headcount", "fte", "ftes",
                                                  "number of employees", "staff", "employee count", "team members")),
    FieldSpec("team", "Team", "longtext", ("team", "management team", "key people", "team description",
                                           "leadership", "team background")),
    FieldSpec("founders", "Founders", "list", (
        "founders", "founder", "founder names", "ceo", "contact person", "person name", "contact name",
        "primary contact", "founder name", "ceo name", "co founders", "cofounders", "founding team",
    ), multi=True),
    FieldSpec("technology", "Technology", "longtext", ("technology", "tech", "product", "technology description",
                                                       "tech stack", "innovation", "solution", "product stage")),
    FieldSpec("ip", "Intellectual property", "text", ("ip", "intellectual property", "patents", "patent status",
                                                      "ip status", "ip protection", "patent")),
    FieldSpec("regulatory_status", "Regulatory status", "text", (
        "regulatory", "regulatory status", "fda status", "regulatory pathway", "approvals", "certifications",
        "compliance", "regulatory approval", "clearances",
    )),
    FieldSpec("market_size", "Market size", "money", ("market size", "tam", "total addressable market",
                                                      "addressable market", "market opportunity", "tam usd",
                                                      "market size tam")),
    FieldSpec("lead_investor", "Lead investor", "text", ("lead investor", "lead", "round lead", "lead vc",
                                                         "lead investors", "lead of round")),
    FieldSpec("existing_investors", "Existing investors", "list", (
        "existing investors", "investors", "current investors", "previous investors", "backers",
        "cap table investors", "prior investors", "notable investors", "other investors",
    )),
    FieldSpec("use_of_funds", "Use of funds", "longtext", ("use of funds", "use of proceeds", "funds usage",
                                                           "allocation of funds", "planned use of funds")),
    FieldSpec("exit_strategy", "Exit strategy", "longtext", ("exit strategy", "exit", "exit plan",
                                                             "potential acquirers", "liquidity plan")),
    FieldSpec("crm_status", "CRM status", "text", (
        "status", "deal status", "pipeline stage", "deal stage", "crm status", "screening status",
        "stage in pipeline", "application status", "lifecycle stage", "pipeline", "evaluation status",
    )),
    FieldSpec("deal_owner", "Deal owner", "text", ("owner", "deal owner", "assigned to", "analyst", "responsible",
                                                   "lead partner", "owner name", "assignee", "deal lead")),
    FieldSpec("source", "Source", "text", ("source", "lead source", "source channel", "deal source", "referral",
                                           "referred by", "origin", "channel", "sourced by", "referrer")),
    FieldSpec("notes", "Notes", "longtext", ("notes", "note", "comments", "comment", "remarks", "memo",
                                             "analyst notes", "internal notes", "next steps", "last note",
                                             "screening notes", "additional information", "other information"),
              multi=True),
    FieldSpec("currency", "Currency", "text", ("currency", "deal currency", "currency code", "reporting currency")),
    FieldSpec("date_added", "Date added", "date", ("created", "date added", "add time", "deal created",
                                                   "created at", "submission date", "application date",
                                                   "date submitted", "created date", "deal add time")),
    FieldSpec("deck_link", "Deck link", "url", ("pitch deck", "deck", "deck link", "deck url", "pitch deck url",
                                                "pitch deck link", "presentation")),
)

FIELD_BY_NAME: dict[str, FieldSpec] = {spec.name: spec for spec in FIELD_SPECS}
STANDARD_FIELDS = [spec.name for spec in FIELD_SPECS]

_PREFIX = re.compile(r"^(deal|organization|organisation|org|person|company|startup|lead|contact|account)\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9%]+")
_UNIT_NOISE = re.compile(r"\b(usd|eur|gbp|in|thousands|millions|m|mm|k|000s?|\$|€|£|#|no|number|of|the|pct|%)\b")
_URL_VALUE = re.compile(r"^(https?://|www\.)|^[a-z0-9-]+\.(com|io|ai|co|net|org|app|health|bio|tech)(/|$)", re.I)
_CONTACT_DETAIL = re.compile(r"\b(linkedin|twitter|phone|mobile|logo|image|photo|facebook|instagram|x com)\b")
_EMAIL_VALUE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)

_SYNONYM_INDEX: dict[str, tuple[str, bool]] = {}
for _spec in FIELD_SPECS:
    for _syn in (_spec.label.lower(), _spec.name.replace("_", " "), *_spec.synonyms):
        _SYNONYM_INDEX.setdefault(_NON_ALNUM.sub(" ", _syn.lower()).strip(), (_spec.name, False))
    for _syn in _spec.weak_synonyms:
        _SYNONYM_INDEX.setdefault(_NON_ALNUM.sub(" ", _syn.lower()).strip(), (_spec.name, True))
_SYNONYMS_BY_LENGTH = sorted(_SYNONYM_INDEX.items(), key=lambda kv: -len(kv[0]))


def normalize_header(header: str) -> str:
    return " ".join(_NON_ALNUM.sub(" ", header.lower()).split())


def _strip_units(text: str) -> str:
    return " ".join(_UNIT_NOISE.sub(" ", text).split())


def match_header(header: str) -> tuple[str | None, str, float]:
    """(field, method, score) for one header, without considering other columns."""
    norm = normalize_header(header)
    if not norm or _CONTACT_DETAIL.search(norm):
        return None, "unmapped", 0.0
    candidates = [norm, _strip_units(norm)]
    for text in candidates:
        hit = _SYNONYM_INDEX.get(text)
        if hit:
            name, weak = hit
            method = "exact" if text == FIELD_BY_NAME[name].label.lower() else "synonym"
            return name, method, 80.0 if weak else 100.0
    stripped = _PREFIX.sub("", norm)
    for text in (stripped, _strip_units(stripped)):
        hit = _SYNONYM_INDEX.get(text)
        if hit and text:
            name, weak = hit
            # "Person - Name" must not become the company name.
            if norm.startswith("person") and name == "name":
                return "founders", "synonym", 95.0
            return name, "synonym", 78.0 if weak else 95.0
    padded = f" {norm} "
    for synonym, (name, weak) in _SYNONYMS_BY_LENGTH:
        if len(synonym) < 4 or weak:
            continue
        if f" {synonym} " in padded:
            words = synonym.count(" ") + 1
            return name, "contains", 90.0 if words >= 2 else 84.0
    best: tuple[str | None, float] = (None, 0.0)
    for synonym, (name, weak) in _SYNONYM_INDEX.items():
        if weak or len(synonym) < 4:
            continue
        score = fuzz.token_sort_ratio(stripped, synonym)
        if score > best[1]:
            best = (name, score)
    if best[0] and best[1] >= FUZZY_THRESHOLD:
        return best[0], "fuzzy", float(min(best[1], 89.0))
    return None, "unmapped", 0.0


def _sniff(table: ImportedTable, column: str) -> str | None:
    values = table.sample(column, limit=8)
    if len(values) < 2:
        return None
    if sum(bool(_EMAIL_VALUE.match(v.strip())) for v in values) >= 0.8 * len(values):
        return "email"
    if sum(bool(_URL_VALUE.match(v.strip())) for v in values) >= 0.8 * len(values):
        return "website"
    return None


def detect_source_system(table: ImportedTable) -> str:
    headers = [normalize_header(c) for c in table.columns]
    prefixed = sum(h.startswith(("deal ", "organization ", "person ")) for h in headers)
    if prefixed >= 2 or "pipedrive" in table.filename.lower():
        return "Pipedrive"
    dealum_markers = {"funding sought", "dealum id", "startup name", "application date", "already committed",
                      "evaluation status"}
    if "dealum" in table.filename.lower() or len(dealum_markers & set(headers)) >= 2:
        return "Dealum"
    return "Generic CRM"


def auto_map(table: ImportedTable) -> list[ColumnMappingEntry]:
    """Propose a mapping for every column of ``table``."""
    proposals: list[tuple[str, str | None, str, float]] = []
    for column in table.columns:
        name, method, score = match_header(column)
        if name is None:
            sniffed = _sniff(table, column)
            if sniffed:
                name, method, score = sniffed, "content", 85.0
        proposals.append((column, name, method, score))

    # Resolve contention: single-valued fields keep their best-scoring, best-filled column.
    taken: dict[str, str] = {}
    order = sorted(proposals, key=lambda p: (-p[3], -table.fill_rate(p[0]), table.columns.index(p[0])))
    decided: dict[str, tuple[str | None, str, float]] = {}
    for column, name, method, score in order:
        if name is None:
            decided[column] = (None, "unmapped", 0.0)
            continue
        spec = FIELD_BY_NAME[name]
        if not spec.multi and name in taken:
            decided[column] = (None, "unmapped", 0.0)
            continue
        taken.setdefault(name, column)
        decided[column] = (name, method, score)

    # Pipedrive deals are often titled "<Company> deal"; use the title only when no name column exists.
    if "name" not in taken and "deal_title" in taken:
        column = taken["deal_title"]
        decided[column] = ("name", "synonym", 85.0)

    entries: list[ColumnMappingEntry] = []
    for column in table.columns:
        name, method, score = decided[column]
        sample = next(iter(table.sample(column, limit=1)), None)
        entries.append(ColumnMappingEntry(source_column=column, target_field=name, method=method,
                                          score=score, sample=(sample or "")[:80] or None))
    return entries


def validate_mapping(entries: list[ColumnMappingEntry]) -> list[str]:
    """Problems that block or weaken screening, for display before the run."""
    problems: list[str] = []
    counts: dict[str, int] = {}
    for entry in entries:
        if entry.target_field:
            if entry.target_field not in FIELD_BY_NAME:
                problems.append(f"'{entry.source_column}' maps to unknown field '{entry.target_field}'.")
                continue
            counts[entry.target_field] = counts.get(entry.target_field, 0) + 1
    for name, count in counts.items():
        if count > 1 and not FIELD_BY_NAME[name].multi:
            problems.append(f"{count} columns map to '{FIELD_BY_NAME[name].label}'; only one is allowed.")
    if "name" not in counts:
        problems.append("No column is mapped to Company name. Map one before screening.")
    missing_core = [FIELD_BY_NAME[f].label for f in ("sector", "stage", "amount_raising") if f not in counts]
    if missing_core:
        problems.append("Not mapped (companies will lack this data unless decks supply it): "
                        + ", ".join(missing_core) + ".")
    return problems


def mapping_confidence_is_high(entry: ColumnMappingEntry) -> bool:
    return entry.method == "user" or entry.score >= HIGH_SCORE
