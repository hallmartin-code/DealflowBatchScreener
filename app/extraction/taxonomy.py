"""Deterministic vocabularies: funding stages, sectors, geography, business models, and the
capital/regulatory intensity implied by a sector.

All classification here is keyword/rule based so that results are reproducible and
explainable ("matched 'saas' in Sector column").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --------------------------------------------------------------------------------------------
# Funding stages
# --------------------------------------------------------------------------------------------

STAGES: list[str] = ["Pre-Seed", "Seed", "Series A", "Series B", "Series C", "Growth"]
STAGE_ORDER = {name: i for i, name in enumerate(STAGES)}

# (pattern, canonical stage, exact?) — first match wins; order matters.
_STAGE_PATTERNS: list[tuple[re.Pattern[str], str, bool]] = [
    (re.compile(r"\bpre[\s-]?seed\b|\bfriends\s*(?:&|and)\s*family\b|\bangel\s+round\b", re.I), "Pre-Seed", True),
    (re.compile(r"\bidea\b|\bconcept\b|\bprototype\b|\bmvp\b|\bpre[\s-]?revenue\s+stage\b", re.I), "Pre-Seed", False),
    (re.compile(r"\bpre[\s-]?series\s*a\b|\bpre[\s-]?a\b", re.I), "Seed", False),
    (re.compile(r"\bseed\s*(?:\+|plus|extension|ext\.?|2|ii)\b|\bpost[\s-]?seed\b|\bseed\b", re.I), "Seed", True),
    (re.compile(r"\bearly\s+(?:revenue|traction)\b", re.I), "Seed", False),
    (re.compile(r"\bseries\s*a(?:[\s-]?\d|\+|\s+extension)?\b|\bround\s*a\b", re.I), "Series A", True),
    (re.compile(r"\bseries\s*b\b", re.I), "Series B", True),
    (re.compile(r"\bseries\s*c\b", re.I), "Series C", True),
    (re.compile(r"\bseries\s*[d-h]\b|\bgrowth(?:\s+equity|\s+stage)?\b|\blate[\s-]?stage\b|\bpre[\s-]?ipo\b|\bmezzanine\b", re.I), "Growth", True),
    (re.compile(r"\bscal(?:e|ing)(?:[\s-]?up)?\b|\bexpansion\b", re.I), "Series A", False),
    (re.compile(r"^\s*a\s*$", re.I), "Series A", True),
    (re.compile(r"^\s*b\s*$", re.I), "Series B", True),
]

_INSTRUMENT_ONLY = re.compile(r"^\s*(?:safe|convertible(?:\s+note)?|note|bridge|equity|priced\s+round)\s*$", re.I)


def parse_stage(text: str | None) -> tuple[str | None, bool]:
    """Canonical stage and whether the mapping is exact (vs. an inference from maturity words)."""
    if not text:
        return None, False
    raw = str(text).strip()
    if not raw or _INSTRUMENT_ONLY.match(raw):
        return None, False
    for pattern, stage, exact in _STAGE_PATTERNS:
        if pattern.search(raw):
            return stage, exact
    return None, False


def stage_distance(a: str, b: str) -> int:
    return abs(STAGE_ORDER[a] - STAGE_ORDER[b])


def stages_in_text(text: str) -> list[str]:
    """All distinct exact stages mentioned in free text (for deck/thesis reading)."""
    found: list[str] = []
    for pattern, stage, exact in _STAGE_PATTERNS:
        if exact and not pattern.pattern.startswith("^") and pattern.search(text) and stage not in found:
            found.append(stage)
    return found


# --------------------------------------------------------------------------------------------
# Sectors
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sector:
    name: str
    group: str
    patterns: tuple[str, ...]
    capital_intensity: str = "Low"
    regulatory_intensity: str = "Low"
    subsectors: tuple[str, ...] = field(default=())


SECTORS: tuple[Sector, ...] = (
    Sector("B2B Software", "Software", (
        r"saas", r"b2b\s+software", r"enterprise\s+software", r"software[\s-]as[\s-]a[\s-]service",
        r"vertical\s+saas", r"dev(?:eloper)?\s*tools?", r"devops", r"api[\s-]first", r"erp",
        r"workflow\s+(?:software|automation)", r"business\s+software", r"productivity\s+software",
        r"b2b\s+platform", r"no[\s-]code", r"low[\s-]code", r"enterprise\s+platform", r"software",
    ), subsectors=("Vertical SaaS", "Developer Tools", "Workflow Automation")),
    Sector("AI / Machine Learning", "Software", (
        r"artificial\s+intelligence", r"machine\s+learning", r"\bai\b", r"\bml\b", r"llms?",
        r"generative\s+ai", r"gen\s*ai", r"computer\s+vision", r"\bnlp\b", r"deep\s+learning", r"ai[\s-]powered",
    )),
    Sector("Cybersecurity", "Software", (
        r"cyber\s*security", r"infosec", r"zero[\s-]trust", r"identity\s+(?:and\s+access|management)",
        r"threat\s+(?:detection|intelligence)", r"security\s+(?:platform|software)",
    )),
    Sector("Data & Analytics", "Software", (
        r"analytics", r"data\s+infrastructure", r"business\s+intelligence", r"data\s+platform",
        r"data\s+warehouse", r"observability",
    )),
    Sector("HR Tech / Future of Work", "Software", (
        r"hr\s*tech", r"recruit(?:ing|ment)", r"payroll", r"workforce", r"future\s+of\s+work", r"talent",
    )),
    Sector("Legal / Govtech", "Software", (r"legal\s*tech", r"govtech", r"gov\s+tech", r"public\s+sector\s+software")),
    Sector("Fintech", "Financial Services", (
        r"fin\s*tech", r"payments?", r"banking", r"lending", r"neo\s*bank", r"wealth\s*tech",
        r"embedded\s+finance", r"credit", r"accounting", r"treasury", r"financial\s+services",
    ), regulatory_intensity="Medium"),
    Sector("Insurtech", "Financial Services", (r"insur\s*tech", r"insurance"), regulatory_intensity="Medium"),
    Sector("Web3 / Crypto", "Financial Services", (r"blockchain", r"crypto", r"web3", r"defi", r"\bnfts?\b"),
           regulatory_intensity="Medium"),
    Sector("Digital Health", "Healthcare", (
        r"digital\s+health", r"tele\s*health", r"tele\s*medicine", r"health\s*tech", r"healthcare\s+it",
        r"\behr\b", r"remote\s+patient\s+monitoring", r"care\s+coordination", r"mental\s+health", r"healthcare",
    ), regulatory_intensity="Medium"),
    Sector("Medical Devices", "Healthcare", (r"med\s*tech", r"medical\s+devices?", r"surgical", r"implant",
                                             r"510\(k\)", r"wearable\s+medical"),
           capital_intensity="High", regulatory_intensity="High"),
    Sector("Diagnostics", "Healthcare", (r"diagnostics?", r"\bassays?\b", r"biomarkers?", r"screening\s+test"),
           capital_intensity="Medium", regulatory_intensity="High"),
    Sector("Biotech / Therapeutics", "Healthcare", (
        r"bio\s*tech", r"therapeutics?", r"drug\s+(?:discovery|development|candidate)", r"pharma(?:ceutical)?s?",
        r"biologics?", r"oncology", r"clinical[\s-]stage", r"gene\s+therapy", r"life\s+sciences",
    ), capital_intensity="High", regulatory_intensity="High"),
    Sector("Climate / Cleantech", "Climate & Energy", (
        r"clean\s*tech", r"climate\s*tech", r"climate", r"carbon", r"decarboni[sz]ation", r"renewables?",
        r"solar", r"sustainab(?:ility|le)", r"circular\s+economy", r"recycling",
    ), capital_intensity="Medium", regulatory_intensity="Medium"),
    Sector("Energy", "Climate & Energy", (r"energy\s+storage", r"batter(?:y|ies)", r"\bgrid\b", r"hydrogen",
                                          r"oil\s*(?:&|and)\s*gas", r"nuclear", r"\benergy\b"),
           capital_intensity="High", regulatory_intensity="Medium"),
    Sector("Consumer Products", "Consumer", (
        r"\bcpg\b", r"consumer\s+(?:goods|products|packaged)", r"beverages?", r"beauty", r"apparel",
        r"\bd2c\b", r"\bdtc\b", r"direct[\s-]to[\s-]consumer", r"skincare", r"pet\s+(?:food|products)",
    ), capital_intensity="Medium"),
    Sector("Consumer Apps", "Consumer", (r"consumer\s+app", r"social\s+(?:network|app|media)", r"dating",
                                         r"mobile\s+app", r"consumer\s+subscription")),
    Sector("E-commerce / Marketplaces", "Consumer", (r"e[\s-]?commerce", r"marketplaces?", r"retail\s*tech",
                                                    r"online\s+retail", r"shopping")),
    Sector("Media / Entertainment / Gaming", "Consumer", (r"media", r"entertainment", r"gaming", r"esports",
                                                          r"\bmusic\b", r"creator\s+economy", r"streaming")),
    Sector("Gambling / Betting", "Consumer", (r"gambl(?:e|ing|ers?)", r"betting", r"sports?\s*books?",
                                              r"casinos?", r"i[\s-]?gaming", r"wager(?:s|ing)?", r"lotter(?:y|ies)",
                                              r"poker", r"bookmak(?:er|ing)", r"sweepstakes"),
           regulatory_intensity="High"),
    Sector("Travel / Hospitality", "Consumer", (r"travel", r"hospitality", r"restaurants?", r"hotel")),
    Sector("Edtech", "Education", (r"ed\s*tech", r"education", r"e[\s-]?learning", r"upskilling", r"tutoring")),
    Sector("Proptech / Construction", "Real Assets", (r"prop\s*tech", r"real\s+estate", r"construction",
                                                      r"property\s+management", r"built\s+environment"),
           capital_intensity="Medium"),
    Sector("Supply Chain / Logistics", "Industrial", (r"logistics", r"supply\s+chain", r"freight", r"fleet",
                                                      r"warehous(?:e|ing)", r"last[\s-]mile", r"procurement"),
           capital_intensity="Medium"),
    Sector("Mobility / Transportation", "Industrial", (r"mobility", r"electric\s+vehicles?", r"\bev\s+charging\b",
                                                       r"autonomous\s+(?:vehicles?|driving)", r"transportation",
                                                       r"micromobility"),
           capital_intensity="High", regulatory_intensity="Medium"),
    Sector("Robotics / Hardware", "Industrial", (r"robot(?:s|ics)?", r"hardware", r"\biot\b", r"sensors?",
                                                 r"drones?", r"semiconductors?", r"chips?", r"devices?"),
           capital_intensity="High"),
    Sector("Advanced Manufacturing / Industrial", "Industrial", (
        r"advanced\s+manufacturing", r"industrial", r"manufactur(?:ing|er)", r"3d\s+printing", r"materials",
        r"chemicals",
    ), capital_intensity="High", regulatory_intensity="Medium"),
    Sector("Agtech / Food", "Food & Agriculture", (r"ag\s*tech", r"agricultur(?:e|al)", r"food\s*tech",
                                                   r"alternative\s+protein", r"farm(?:ing|ers)?", r"\bfood\b"),
           capital_intensity="Medium", regulatory_intensity="Medium"),
    Sector("Defense / Aerospace / Space", "Industrial", (r"defen[cs]e", r"aerospace", r"\bspace\b",
                                                         r"satellites?", r"dual[\s-]use"),
           capital_intensity="High", regulatory_intensity="Medium"),
)

SECTOR_BY_NAME = {s.name: s for s in SECTORS}
SECTOR_GROUPS: dict[str, list[str]] = {}
for _s in SECTORS:
    SECTOR_GROUPS.setdefault(_s.group, []).append(_s.name)

_SECTOR_RES: list[tuple[Sector, list[re.Pattern[str]]]] = [
    (s, [re.compile(rf"(?<![a-z0-9]){p}(?![a-z0-9])", re.I) for p in s.patterns]) for s in SECTORS
]
# Generic words that should only count when nothing more specific matched.
_WEAK_PATTERNS = {r"software", r"\benergy\b", r"healthcare", r"devices?", r"media", r"\bfood\b", r"credit",
                  r"payments?", r"analytics", r"materials", r"industrial", r"talent", r"climate",
                  r"insurance", r"shopping", r"travel", r"\bai\b"}

_GROUP_ALIASES = {
    "software": "Software", "tech": "Software", "technology": "Software", "healthcare": "Healthcare",
    "health": "Healthcare", "life sciences": "Healthcare", "financial services": "Financial Services",
    "consumer": "Consumer", "industrial": "Industrial", "industrials": "Industrial",
    "climate & energy": "Climate & Energy", "climate and energy": "Climate & Energy",
    "education": "Education", "real estate": "Real Assets", "food & agriculture": "Food & Agriculture",
}


@dataclass
class SectorMatch:
    sectors: list[str]
    hits: dict[str, list[str]]  # sector -> matched terms

    @property
    def primary(self) -> str | None:
        return self.sectors[0] if self.sectors else None


def classify_sectors(text: str | None, *, max_sectors: int = 3) -> SectorMatch:
    """Canonical sectors mentioned in ``text`` ordered by strength of evidence."""
    if not text:
        return SectorMatch([], {})
    hits: dict[str, list[str]] = {}
    weak_only: dict[str, bool] = {}
    for sector, regexes in _SECTOR_RES:
        for pattern, regex in zip(sector.patterns, regexes, strict=True):
            match = regex.search(text)
            if match:
                hits.setdefault(sector.name, []).append(match.group(0).lower())
                weak_only[sector.name] = weak_only.get(sector.name, True) and pattern in _WEAK_PATTERNS
    strong = {k: v for k, v in hits.items() if not weak_only[k]}
    chosen = strong or hits
    ordered = sorted(chosen, key=lambda k: (-len(chosen[k]), list(SECTOR_BY_NAME).index(k)))
    return SectorMatch(ordered[:max_sectors], {k: hits[k] for k in ordered[:max_sectors]})


def expand_sector_preferences(values: list[str]) -> set[str]:
    """Investor-entered sector labels -> canonical sector names (group names expand)."""
    out: set[str] = set()
    for value in values:
        text = value.strip()
        if not text:
            continue
        if text in SECTOR_BY_NAME:
            out.add(text)
            continue
        group = _GROUP_ALIASES.get(text.lower()) or next((g for g in SECTOR_GROUPS if g.lower() == text.lower()), None)
        if group:
            out.update(SECTOR_GROUPS[group])
            continue
        out.update(classify_sectors(text).sectors)
    return out


def sector_group(name: str) -> str | None:
    sector = SECTOR_BY_NAME.get(name)
    return sector.group if sector else None


# --------------------------------------------------------------------------------------------
# Business model
# --------------------------------------------------------------------------------------------

BUSINESS_MODELS: dict[str, tuple[str, ...]] = {
    "SaaS / Subscription": (r"saas", r"subscriptions?", r"recurring\s+revenue", r"\barr\b", r"per\s+seat",
                            r"licen[cs]e\s+fees?\s+per\s+(?:month|year)"),
    "Marketplace": (r"marketplaces?", r"two[\s-]sided", r"take\s+rate", r"commission"),
    "Transactional / Payments": (r"transaction\s+fees?", r"interchange", r"per[\s-]transaction", r"payments?"),
    "Usage-based": (r"usage[\s-]based", r"pay[\s-]as[\s-]you[\s-]go", r"consumption[\s-]based", r"per\s+api\s+call"),
    "Hardware Sales": (r"hardware\s+sales", r"device\s+sales", r"unit\s+sales", r"sells?\s+(?:devices|units)"),
    "Hardware + Software": (r"hardware[\s-]enabled\s+saas", r"robotics[\s-]as[\s-]a[\s-]service", r"\braas\b",
                            r"hardware\s+(?:and|\+)\s+software"),
    "Licensing / Royalties": (r"licensing", r"royalt(?:y|ies)", r"\bip\s+licen"),
    "E-commerce / D2C": (r"e[\s-]?commerce", r"\bd2c\b", r"\bdtc\b", r"direct[\s-]to[\s-]consumer", r"online\s+store"),
    "Services / Consulting": (r"consulting", r"professional\s+services", r"agency", r"managed\s+services"),
    "Advertising": (r"advertising", r"\bads\b", r"sponsorships?"),
    "Reimbursement / Payor": (r"reimburse(?:ment|d)", r"\bcpt\s+codes?\b", r"payors?", r"payers?"),
}
_BM_RES = {k: [re.compile(rf"(?<![a-z0-9]){p}(?![a-z0-9])", re.I) for p in v] for k, v in BUSINESS_MODELS.items()}

CUSTOMER_TYPES: dict[str, tuple[str, ...]] = {
    "B2B": (r"b2b", r"enterprises?", r"\bsmbs?\b", r"small\s+(?:and\s+medium|businesses)", r"mid[\s-]market",
            r"businesses", r"health\s+systems?", r"hospitals", r"banks", r"retailers", r"manufacturers",
            r"brands", r"clinics", r"employers", r"insurers", r"b2b2c", r"companies\s+use", r"sales\s+teams"),
    "B2C": (r"b2c", r"consumers?", r"\bd2c\b", r"\bdtc\b", r"direct[\s-]to[\s-]consumer", r"shoppers",
            r"households", r"users\s+download", r"b2b2c", r"parents", r"gamers"),
    "B2G": (r"b2g", r"government", r"public\s+sector", r"municipalit(?:y|ies)", r"\bdod\b", r"federal\s+agencies"),
}
_CT_RES = {k: [re.compile(rf"(?<![a-z0-9]){p}(?![a-z0-9])", re.I) for p in v] for k, v in CUSTOMER_TYPES.items()}

_SOFTWARE_RE = re.compile(r"(?<![a-z])(saas|software|app|platform|api|cloud|ai[\s-]powered|analytics)(?![a-z])", re.I)
_HARDWARE_RE = re.compile(r"(?<![a-z])(hardware|devices?|sensors?|robots?|robotics|wearables?|machines?|"
                          r"equipment|manufactur\w*|batter(?:y|ies)|chips?|drones?|vehicles?)(?![a-z])", re.I)


def classify_business_models(text: str | None) -> list[str]:
    if not text:
        return []
    return [name for name, regexes in _BM_RES.items() if any(r.search(text) for r in regexes)]


def classify_customer_type(text: str | None) -> list[str]:
    """B2B/B2C/B2G signals. Explicit 'B2B2C' yields both B2B and B2C."""
    if not text:
        return []
    explicit = re.findall(r"\bb2b2c\b|\bb2b\b|\bb2c\b|\bb2g\b", text, re.I)
    if explicit:
        out: list[str] = []
        for token in explicit:
            token = token.upper()
            for label in (["B2B", "B2C"] if token == "B2B2C" else [token]):
                if label not in out:
                    out.append(label)
        return out
    return [name for name, regexes in _CT_RES.items() if any(r.search(text) for r in regexes)]


def classify_product_type(text: str | None, sectors: list[str] | None = None) -> str | None:
    if not text and not sectors:
        return None
    text = text or ""
    software = bool(_SOFTWARE_RE.search(text))
    hardware = bool(_HARDWARE_RE.search(text))
    for name in sectors or []:
        group = sector_group(name)
        if group == "Software":
            software = True
        if name in {"Robotics / Hardware", "Medical Devices", "Advanced Manufacturing / Industrial"}:
            hardware = True
    if software and hardware:
        return "Hybrid"
    if hardware:
        return "Hardware"
    if software:
        return "Software"
    return None


# --------------------------------------------------------------------------------------------
# Capital & regulatory intensity
# --------------------------------------------------------------------------------------------

INTENSITY_ORDER = {"Low": 0, "Medium": 1, "High": 2}
_REGULATED_STATUS = re.compile(
    r"\bfda\b|510\(k\)|\bpma\b|\bde\s*novo\b|\bce[\s-]mark\b|\bind\b|\bnda\b|\bclia\b|\bhipaa\b|"
    r"\bclinical\s+trials?\b|\bphase\s+(?:i{1,3}|[123])\b|\bmdr\b|\bsec\b|\bfinra\b|money\s+transmitter|"
    r"\bfaa\b|\bitar\b|\bnhtsa\b|\bepa\b|\bferc\b|\bnrc\b", re.I,
)


def sector_intensity(sectors: list[str], attribute: str) -> str | None:
    levels = [getattr(SECTOR_BY_NAME[s], attribute) for s in sectors if s in SECTOR_BY_NAME]
    if not levels:
        return None
    return max(levels, key=lambda lvl: INTENSITY_ORDER[lvl])


def regulated_status_mentions(text: str | None) -> list[str]:
    if not text:
        return []
    return sorted({m.group(0) for m in _REGULATED_STATUS.finditer(text)})


def tolerance_allows(tolerance: str, intensity: str) -> bool:
    """Tolerance None/Low admits Low; Medium admits up to Medium; High admits all."""
    ceiling = {"None": 0, "Low": 0, "Medium": 1, "High": 2}[tolerance]
    return INTENSITY_ORDER[intensity] <= ceiling


# --------------------------------------------------------------------------------------------
# Geography
# --------------------------------------------------------------------------------------------

US_STATES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "DC": "District of Columbia", "PR": "Puerto Rico",
}
_STATE_NAME_TO_CODE = {v.lower(): k for k, v in US_STATES.items()}

US_CITIES: dict[str, str] = {
    "san francisco": "CA", "bay area": "CA", "silicon valley": "CA", "palo alto": "CA", "los angeles": "CA",
    "san diego": "CA", "san jose": "CA", "oakland": "CA", "irvine": "CA", "new york city": "NY", "nyc": "NY",
    "brooklyn": "NY", "manhattan": "NY", "boston": "MA", "cambridge, ma": "MA", "austin": "TX", "dallas": "TX",
    "houston": "TX", "san antonio": "TX", "seattle": "WA", "denver": "CO", "boulder": "CO", "chicago": "IL",
    "atlanta": "GA", "miami": "FL", "tampa": "FL", "orlando": "FL", "nashville": "TN", "raleigh": "NC",
    "durham": "NC", "charlotte": "NC", "philadelphia": "PA", "pittsburgh": "PA", "salt lake city": "UT",
    "phoenix": "AZ", "scottsdale": "AZ", "minneapolis": "MN", "detroit": "MI", "ann arbor": "MI",
    "columbus": "OH", "cleveland": "OH", "cincinnati": "OH", "st. louis": "MO", "kansas city": "MO",
    "portland": "OR", "baltimore": "MD", "washington, dc": "DC", "washington dc": "DC", "madison": "WI",
    "indianapolis": "IN", "las vegas": "NV", "new orleans": "LA", "birmingham, al": "AL", "omaha": "NE",
}

# country -> (region, aliases, cities)
COUNTRIES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "United States": ("North America", ("united states", "usa", "u.s.a.", "u.s.", "us",
                                        "united states of america"), ()),
    "Canada": ("North America", ("canada",), ("toronto", "vancouver", "montreal", "ottawa", "calgary",
                                              "waterloo", "edmonton")),
    "Mexico": ("Latin America", ("mexico",), ("mexico city", "guadalajara", "monterrey")),
    "Brazil": ("Latin America", ("brazil", "brasil"), ("sao paulo", "são paulo", "rio de janeiro")),
    "Argentina": ("Latin America", ("argentina",), ("buenos aires",)),
    "Colombia": ("Latin America", ("colombia",), ("bogota", "bogotá", "medellin")),
    "Chile": ("Latin America", ("chile",), ("santiago",)),
    "United Kingdom": ("Europe", ("united kingdom", "uk", "u.k.", "england", "scotland", "wales",
                                  "great britain", "britain"), ("london", "manchester", "edinburgh", "oxford",
                                                                "bristol", "leeds")),
    "Ireland": ("Europe", ("ireland",), ("dublin", "cork")),
    "Germany": ("Europe", ("germany", "deutschland"), ("berlin", "munich", "münchen", "hamburg", "frankfurt")),
    "France": ("Europe", ("france",), ("paris", "lyon")),
    "Netherlands": ("Europe", ("netherlands", "holland"), ("amsterdam", "rotterdam", "eindhoven")),
    "Switzerland": ("Europe", ("switzerland",), ("zurich", "zürich", "geneva", "lausanne")),
    "Spain": ("Europe", ("spain",), ("madrid", "barcelona")),
    "Italy": ("Europe", ("italy",), ("milan", "rome")),
    "Sweden": ("Europe", ("sweden",), ("stockholm",)),
    "Denmark": ("Europe", ("denmark",), ("copenhagen",)),
    "Norway": ("Europe", ("norway",), ("oslo",)),
    "Finland": ("Europe", ("finland",), ("helsinki",)),
    "Estonia": ("Europe", ("estonia",), ("tallinn",)),
    "Poland": ("Europe", ("poland",), ("warsaw", "krakow")),
    "Portugal": ("Europe", ("portugal",), ("lisbon", "porto")),
    "Belgium": ("Europe", ("belgium",), ("brussels", "antwerp")),
    "Austria": ("Europe", ("austria",), ("vienna",)),
    "Israel": ("Middle East & Africa", ("israel",), ("tel aviv", "jerusalem", "haifa")),
    "United Arab Emirates": ("Middle East & Africa", ("united arab emirates", "uae"), ("dubai", "abu dhabi")),
    "Saudi Arabia": ("Middle East & Africa", ("saudi arabia", "ksa"), ("riyadh",)),
    "Nigeria": ("Middle East & Africa", ("nigeria",), ("lagos",)),
    "Kenya": ("Middle East & Africa", ("kenya",), ("nairobi",)),
    "South Africa": ("Middle East & Africa", ("south africa",), ("cape town", "johannesburg")),
    "Egypt": ("Middle East & Africa", ("egypt",), ("cairo",)),
    "India": ("Asia-Pacific", ("india",), ("bangalore", "bengaluru", "mumbai", "delhi", "new delhi",
                                          "hyderabad", "pune", "chennai")),
    "Singapore": ("Asia-Pacific", ("singapore",), ()),
    "Australia": ("Asia-Pacific", ("australia",), ("sydney", "melbourne", "brisbane", "perth")),
    "New Zealand": ("Asia-Pacific", ("new zealand",), ("auckland", "wellington")),
    "Japan": ("Asia-Pacific", ("japan",), ("tokyo", "osaka")),
    "South Korea": ("Asia-Pacific", ("south korea", "korea"), ("seoul",)),
    "China": ("Asia-Pacific", ("china", "prc"), ("beijing", "shanghai", "shenzhen")),
    "Indonesia": ("Asia-Pacific", ("indonesia",), ("jakarta",)),
    "Vietnam": ("Asia-Pacific", ("vietnam",), ("ho chi minh city", "hanoi")),
}

REGIONS = sorted({v[0] for v in COUNTRIES.values()})
_REGION_ALIASES: dict[str, str] = {
    "north america": "North America", "na": "North America", "europe": "Europe", "eu": "Europe",
    "emea": "Europe", "western europe": "Europe", "nordics": "Europe", "dach": "Europe",
    "latin america": "Latin America", "latam": "Latin America", "south america": "Latin America",
    "apac": "Asia-Pacific", "asia": "Asia-Pacific", "asia-pacific": "Asia-Pacific", "asia pacific": "Asia-Pacific",
    "mena": "Middle East & Africa", "middle east": "Middle East & Africa", "africa": "Middle East & Africa",
    "middle east & africa": "Middle East & Africa",
}
US_SUBREGIONS: dict[str, set[str]] = {
    "midwest": {"IL", "IN", "IA", "KS", "MI", "MN", "MO", "NE", "ND", "OH", "SD", "WI"},
    "southeast": {"AL", "AR", "FL", "GA", "KY", "LA", "MS", "NC", "SC", "TN", "VA", "WV"},
    "northeast": {"CT", "ME", "MA", "NH", "NJ", "NY", "PA", "RI", "VT"},
    "southwest": {"AZ", "NM", "OK", "TX"},
    "west coast": {"CA", "OR", "WA"},
    "mountain west": {"CO", "ID", "MT", "NV", "UT", "WY"},
    "mid-atlantic": {"DE", "MD", "NJ", "NY", "PA", "DC", "VA"},
}
GLOBAL_TERMS = {"global", "worldwide", "any", "all", "international", "anywhere"}


@dataclass
class Location:
    country: str | None = None
    region: str | None = None
    state: str | None = None
    city: str | None = None

    def label(self) -> str:
        if self.country == "United States" and self.state:
            prefix = f"{self.city.title()}, " if self.city else ""
            return f"{prefix}{self.state}, US"
        if self.country:
            return f"{self.city.title()}, {self.country}" if self.city else self.country
        return self.region or "Unknown"

    def as_dict(self) -> dict[str, str | None]:
        return {"country": self.country, "region": self.region, "state": self.state, "city": self.city}


def _word_in(term: str, text: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text) is not None


def parse_location(text: str | None) -> Location | None:
    """Best-effort location from free text such as 'Austin, TX' or 'Berlin, Germany'."""
    if not text:
        return None
    raw = str(text).strip()
    low = raw.lower()
    if not low or low in {"remote", "distributed", "n/a"}:
        return None
    # A known non-US city before the comma wins over a two-letter code ("Berlin, DE").
    head = low.split(",")[0].strip()
    for country, (region, _aliases, cities) in COUNTRIES.items():
        if head in cities:
            return Location(country, region, None, head)
    # US state code after a comma: "Austin, TX" / "Austin, TX 78701"
    code = re.search(r",\s*([A-Z]{2})(?:\s+\d{5})?\b", raw)
    if code and code.group(1) in US_STATES:
        city = raw.split(",")[0].strip().lower() or None
        return Location("United States", "North America", code.group(1), city)
    for name, state in sorted(_STATE_NAME_TO_CODE.items(), key=lambda kv: -len(kv[0])):
        if _word_in(name, low) and not (name == "georgia" and "tbilisi" in low):
            if name == "washington" and ("washington, dc" in low or "washington dc" in low):
                continue
            city = raw.split(",")[0].strip().lower() if "," in raw else None
            return Location("United States", "North America", state, city if city != name else None)
    for city, state in sorted(US_CITIES.items(), key=lambda kv: -len(kv[0])):
        if _word_in(city, low):
            return Location("United States", "North America", state, city.split(",")[0])
    for country, (region, aliases, cities) in COUNTRIES.items():
        for alias in aliases:
            if alias in {"us", "u.s."}:
                if re.search(r"(?<![A-Za-z])(?:US|U\.S\.)(?![A-Za-z])", raw):
                    return Location(country, region)
                continue
            if _word_in(alias, low):
                city = raw.split(",")[0].strip().lower() if "," in raw else None
                return Location(country, region, None, city if city and city != alias else None)
        for city in cities:
            if _word_in(city, low):
                return Location(country, region, None, city)
    for alias, region in _REGION_ALIASES.items():
        if len(alias) > 2 and _word_in(alias, low):
            return Location(None, region)
    return None


@dataclass
class GeoFocus:
    """A parsed investor geography preference."""

    label: str
    kind: str  # global | region | country | state | us_subregion
    value: str
    states: frozenset[str] = frozenset()

    def matches(self, loc: Location | None) -> bool:
        if loc is None:
            return False
        if self.kind == "global":
            return True
        if self.kind == "region":
            return loc.region == self.value
        if self.kind == "country":
            return loc.country == self.value
        if self.kind in {"state", "us_subregion"}:
            return loc.country == "United States" and loc.state in self.states
        return False


def parse_geo_focus(value: str) -> GeoFocus | None:
    text = value.strip()
    low = text.lower()
    if not low:
        return None
    if low in GLOBAL_TERMS:
        return GeoFocus(text, "global", "Global")
    if low in _REGION_ALIASES:
        return GeoFocus(text, "region", _REGION_ALIASES[low])
    if low in US_SUBREGIONS:
        return GeoFocus(text, "us_subregion", low, frozenset(US_SUBREGIONS[low]))
    if text.upper() in US_STATES and len(text) == 2 and text.isupper():
        return GeoFocus(text, "state", text.upper(), frozenset({text.upper()}))
    if low in _STATE_NAME_TO_CODE:
        code = _STATE_NAME_TO_CODE[low]
        return GeoFocus(text, "state", code, frozenset({code}))
    for country, (_region, aliases, _cities) in COUNTRIES.items():
        if low == country.lower() or low in aliases:
            return GeoFocus(text, "country", country)
    loc = parse_location(text)
    if loc and loc.country:
        if loc.state:
            return GeoFocus(text, "state", loc.state, frozenset({loc.state}))
        return GeoFocus(text, "country", loc.country)
    if loc and loc.region:
        return GeoFocus(text, "region", loc.region)
    return None


def locations_in_text(text: str | None) -> list[Location]:
    """Distinct locations mentioned in a comma/semicolon separated list."""
    if not text:
        return []
    out: list[Location] = []
    seen: set[tuple[str | None, str | None, str | None]] = set()
    for part in re.split(r"[;/|\n]|\band\b", text):
        loc = parse_location(part)
        if loc:
            key = (loc.country, loc.region, loc.state)
            if key not in seen:
                seen.add(key)
                out.append(loc)
    return out
