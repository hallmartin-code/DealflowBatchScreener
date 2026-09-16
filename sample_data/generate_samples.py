"""Generate SYNTHETIC sample data. Every company, person and figure here is fictitious.

Outputs (in this folder):
  synthetic_companies.csv          26 hand-built companies: strong/weak fits, exclusions,
                                   missing, conflicting and duplicate records
  pipedrive_export_120.xlsx        Pipedrive-style export, 120 deals (acceptance test)
  dealum_export.csv                Dealum-style export, 30 startups
  decks/*.pdf, decks/*.pptx        4 synthetic pitch decks (2 match CRM rows, 2 are new)
  decks.zip                        the decks above in one archive
  portfolio.csv                    3 portfolio companies for conflict checks
  investor_acceptance.json         acceptance-test investor profile
Run:  python sample_data/generate_samples.py
"""

from __future__ import annotations

import csv
import random
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from openpyxl import Workbook  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.util import Inches, Pt  # noqa: E402
from reportlab.lib.pagesizes import landscape, letter  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from app.models.enums import HardFilterType, InvestorType, LeadPreference  # noqa: E402
from app.models.investor import InvestmentCriteria, InvestorProfile, PortfolioCompany  # noqa: E402

GENERIC_HEADERS = ["Company Name", "Website", "Description", "Industry", "Business Model", "Customer Type",
                   "HQ Location", "Stage", "Current Round", "Round Size", "Committed", "Pre-Money Valuation",
                   "ARR", "Revenue Growth", "Customers", "Pilots", "TAM", "Lead Investor", "Founders",
                   "CRM ID", "Deal Owner", "Source", "Notes"]

# name, website, description, industry, model, customer, hq, stage, round, raise, committed, valuation,
# arr, growth, customers, pilots, tam, lead, founders, crm_id, notes
COMPANIES: list[list[str]] = [
    # --- strong fits
    ["LedgerLoop", "ledgerloop.com", "LedgerLoop automates accounts payable workflows for mid-market finance teams.",
     "B2B SaaS / Fintech", "SaaS subscription", "B2B", "Austin, TX", "Seed", "Seed", "$3M", "$1M", "$15M",
     "$1.2M", "150%", "45", "", "$12B", "", "Maya Ortiz; Dev Patel", "PD-1001", "Priority lead from partner"],
    ["Shipwise Analytics", "shipwise.io", "Shipwise gives manufacturers real-time supply chain visibility software.",
     "Supply Chain SaaS", "SaaS", "B2B", "Chicago, IL", "Series A", "Series A", "$5M", "$2M", "$28M",
     "$2.4M", "180%", "60", "", "$9B", "Lakeshore Ventures", "Priya Shah", "PD-1002", ""],
    ["ClinicFlow", "clinicflow.health", "ClinicFlow provides scheduling software that helps outpatient clinics fill "
     "cancelled appointments.", "Healthcare IT software", "SaaS", "B2B", "Nashville, TN", "Seed", "Seed", "$2M",
     "$500K", "$10M", "$600K", "120%", "30", "", "$4B", "", "Sam Reed", "PD-1003", ""],
    ["PermitPilot", "permitpilot.com", "PermitPilot is workflow software that automates construction permitting "
     "for contractors.", "Vertical SaaS", "Subscription", "B2B", "Denver, CO", "Seed", "Seed", "$1.5M", "", "$8M",
     "$400K", "90%", "25", "", "$2B", "", "Ana Lima", "PD-1004", ""],
    ["VendorShield", "vendorshield.com", "VendorShield is a cybersecurity platform for third-party risk management "
     "at regional banks.", "Cybersecurity", "SaaS", "B2B", "New York, NY", "Series A", "Series A", "$4.5M",
     "$1.5M", "$25M", "$1.8M", "140%", "38", "", "$7B", "Hudson Peak Capital", "Leo Grant", "PD-1005", ""],
    ["PayTrellis", "paytrellis.com", "PayTrellis offers payments software for property management companies.",
     "Fintech SaaS", "SaaS + transaction fees", "B2B", "Atlanta, GA", "Series A", "Series A", "$5.5M", "$3M",
     "$30M", "$3M", "95%", "110", "", "$6B", "", "Grace Kim", "PD-1006", ""],
    ["FleetMind", "fleetmind.ai", "FleetMind uses AI route optimization software to cut fuel costs for trucking "
     "fleets.", "AI / Logistics software", "SaaS", "B2B", "Dallas, TX", "Seed", "Seed", "$2.5M", "", "$11M",
     "Pre-revenue", "", "", "3", "$15B", "", "Omar Haddad", "PD-1007", "3 paid pilots with regional carriers"],
    # --- hard exclusions / weak fits
    ["GlowBox", "glowbox.co", "GlowBox sells a direct-to-consumer skincare subscription box.", "Consumer goods",
     "D2C subscription", "B2C", "Los Angeles, CA", "Seed", "Seed", "$2M", "", "$9M", "$900K", "60%", "12000", "",
     "$20B", "", "Tia Brooks", "PD-1008", ""],
    ["TerraForge", "terraforge.com", "TerraForge builds industrial 3D printing machines for metal parts.",
     "Advanced manufacturing hardware", "Hardware sales", "B2B", "Pittsburgh, PA", "Series A", "Series A", "$8M",
     "", "$40M", "$1.1M", "", "9", "", "$10B", "", "Karl Weiss", "PD-1009", ""],
    ["Kinetix Bio", "kinetixbio.com", "Kinetix Bio is developing a small-molecule oncology therapeutic.",
     "Biotech", "Licensing", "B2B", "Boston, MA", "Series A", "Series A", "$15M", "", "$45M", "Pre-revenue", "",
     "", "", "$30B", "", "Dr. Ellen Park", "PD-1010", ""],
    ["Mapleleaf Payroll", "mapleleafpayroll.ca", "Mapleleaf Payroll is payroll software for Canadian small "
     "businesses.", "HR Tech SaaS", "SaaS", "B2B", "Toronto, Canada", "Seed", "Seed", "$2M", "", "$9M", "$700K",
     "80%", "150", "", "$3B", "", "Nadia Roy", "PD-1011", ""],
    ["BerlinOps", "berlinops.de", "BerlinOps is a DevOps platform for platform engineering teams.", "Developer tools",
     "SaaS", "B2B", "Berlin, Germany", "Series A", "Series A", "EUR 4M", "", "EUR 20M", "EUR 1.5M", "130%", "70", "",
     "$8B", "", "Jonas Richter", "PD-1012", ""],
    ["Northstar Lending", "northstarlending.com", "Northstar Lending provides working-capital loans to small "
     "businesses.", "Fintech", "Lending", "B2B", "Phoenix, AZ", "Series B", "Series B", "$20M", "$10M", "$120M",
     "$9M", "70%", "2400", "", "$50B", "", "Rick Alvarez", "PD-1013", ""],
    ["QuickCart", "quickcart.app", "QuickCart is a grocery delivery marketplace for busy consumers.",
     "Consumer marketplace", "Marketplace", "B2C", "Miami, FL", "Pre-Seed", "Pre-Seed", "$500K", "", "$4M",
     "$30K", "", "900", "", "$100B", "", "Bea Santos", "PD-1014", ""],
    ["DataNimbus", "datanimbus.io", "DataNimbus is building a data platform for analytics engineers.",
     "Data infrastructure software", "SaaS", "B2B", "Seattle, WA", "Pre-Seed", "Pre-Seed", "$750K", "", "$5M",
     "Pre-revenue", "", "0", "0", "$12B", "", "Wei Zhang", "PD-1015", ""],
    ["SeedSpark", "seedspark.io", "SeedSpark is sales enablement software for B2B sales teams.", "B2B SaaS",
     "SaaS", "B2B", "Boulder, CO", "Seed", "Seed", "$1.2M", "$1.1M", "$7M", "$350K", "100%", "20", "", "$5B",
     "Front Range Angels", "Cody Hale", "PD-1016", "Round nearly full"],
    ["CardioSense", "cardiosense.com", "CardioSense makes a wearable medical device for remote cardiac "
     "monitoring.", "Medical devices", "Hardware + subscription", "B2B", "Minneapolis, MN", "Seed", "Seed", "$3M",
     "", "$14M", "$200K", "", "8", "", "$6B", "", "Dr. Ian Moss", "PD-1017", "FDA 510(k) submission planned"],
    # --- missing data
    ["Quanta Ledger", "quantaledger.com", "Quanta Ledger builds B2B software for reconciliation.", "", "", "", "",
     "", "", "", "", "", "", "", "", "", "", "", "", "PD-1018", ""],
    ["Harbor AI", "", "", "Artificial intelligence", "", "", "Portland, OR", "", "", "", "", "", "", "", "", "",
     "", "", "", "PD-1019", "Met at conference"],
    ["OpenCanvas", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "PD-1020",
     "Intro from a founder; deck to follow"],
    # --- conflicting data
    ["Stackwise", "stackwise.ai", "Stackwise is a revenue operations platform for B2B software companies.",
     "B2B SaaS", "SaaS", "B2B", "San Francisco, CA", "Seed", "Seed", "$4M", "$1.5M", "$18M", "$1.8M", "200%",
     "60", "", "$11B", "", "Riya Menon", "PD-1021", ""],
    ["Brightpath HR", "brightpathhr.com", "Brightpath HR is onboarding software for hourly workforces.",
     "HR Tech", "SaaS", "B2B", "Columbus, OH", "Seed", "Series B", "$3M", "", "$12M", "$500K", "70%", "40", "",
     "$4B", "", "Tom Nguyen", "PD-1022", ""],
    ["Cobalt Metrics", "cobaltmetrics.com", "Cobalt Metrics is an analytics platform for B2B marketing teams.",
     "Analytics software", "SaaS", "B2B", "Raleigh, NC", "Seed", "Seed", "$6M", "", "$4M", "$800K", "60%", "35",
     "", "$5B", "", "Lena Fox", "PD-1023", "Founder says they are raising $3M; ARR $1.1M per call"],
    # --- duplicates
    ["LedgerLoop Inc.", "https://www.ledgerloop.com", "Accounts payable automation for mid-market finance teams.",
     "Fintech", "SaaS", "B2B", "Austin, Texas", "Seed", "", "$3,000,000", "", "", "", "", "", "", "", "",
     "Maya Ortiz", "DL-77", "Duplicate submission via Dealum"],
    ["Shipwise", "shipwise.io", "Supply chain visibility for manufacturers.", "Logistics software", "SaaS", "B2B",
     "Chicago, IL", "Series A", "", "$5M", "", "", "", "", "", "", "", "", "Priya Shah", "DL-78", ""],
    ["Formwise", "formwise.app", "Formwise is a no-code forms platform for operations teams.", "B2B SaaS", "SaaS",
     "B2B", "Remote", "Seed", "Seed", "$2M", "", "$9M", "$150K", "40%", "18", "", "$1B", "", "Ivy Chen",
     "PD-1026", ""],
]

FIRST = ["Nova", "Blue", "Iron", "Bright", "Clear", "Swift", "True", "Peak", "Arc", "Core", "Keen", "Vivid",
         "North", "Pixel", "Quantum", "Silver", "Terra", "Urban", "Vector", "Zen", "Echo", "Lumen", "Orbit", "Sage"]
SECOND = ["ledger", "stack", "flow", "path", "grid", "works", "metrics", "labs", "loop", "sense", "logic", "bridge",
          "forge", "wave", "point", "scale", "shift", "base", "mind", "track"]
PROFILES = [  # industry, description template, model, customer, weight
    ("B2B SaaS", "{n} is workflow software that helps {c} automate {t}.", "SaaS", "B2B", 5),
    ("Fintech", "{n} is a payments platform for {c}.", "SaaS + transaction fees", "B2B", 3),
    ("Cybersecurity", "{n} is a security platform that protects {c} from {t} threats.", "SaaS", "B2B", 2),
    ("Digital Health", "{n} is a digital health platform for {c}.", "SaaS", "B2B", 2),
    ("Consumer app", "{n} is a mobile app for consumers who want {t}.", "Subscription", "B2C", 2),
    ("Medical devices", "{n} develops a medical device for {t}.", "Hardware sales", "B2B", 1),
    ("Biotech", "{n} is a therapeutics company targeting {t}.", "Licensing", "B2B", 1),
    ("Climate tech", "{n} builds carbon accounting software for {c}.", "SaaS", "B2B", 2),
    ("Robotics", "{n} builds warehouse robots for {c}.", "Hardware + software", "B2B", 1),
    ("E-commerce", "{n} is an online marketplace for {t}.", "Marketplace", "B2C", 1),
    ("Edtech", "{n} is a learning platform for {c}.", "SaaS", "B2B", 1),
    ("AI software", "{n} uses machine learning to help {c} with {t}.", "SaaS", "B2B", 3),
]
CUSTOMERS = ["mid-market finance teams", "hospitals", "regional banks", "manufacturers", "retailers",
             "logistics companies", "HR teams", "insurers", "construction firms", "law firms"]
TASKS = ["invoice processing", "compliance reporting", "inventory planning", "customer onboarding",
         "fraud detection", "claims review", "procurement", "scheduling"]
LOCATIONS = ["Austin, TX", "San Francisco, CA", "New York, NY", "Boston, MA", "Chicago, IL", "Denver, CO",
             "Atlanta, GA", "Seattle, WA", "Miami, FL", "Nashville, TN", "Salt Lake City, UT", "Raleigh, NC",
             "Toronto, Canada", "London, UK", "Berlin, Germany", "Tel Aviv, Israel", "Columbus, OH", ""]
STAGES = ["Pre-Seed", "Seed", "Seed", "Seed", "Series A", "Series A", "Series B", "Seed+", ""]
PIPELINE = ["Inbound", "Screening", "First meeting", "Diligence", "Parked"]
OWNERS = ["A. Rivera", "J. Chen", "M. Okafor"]
SOURCES = ["Referral", "Website", "Accelerator", "Conference", "Cold outreach"]


def money_text(value: float, rng: random.Random) -> str:
    style = rng.choice(["short", "full", "mm"])
    if style == "full":
        return f"{value:,.0f}"
    if style == "mm" and value >= 1e6:
        return f"${value / 1e6:.1f}mm"
    return f"${value / 1e6:.1f}M" if value >= 1e6 else f"${value / 1e3:.0f}K"


def build_generic_csv() -> Path:
    path = ROOT / "synthetic_companies.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(GENERIC_HEADERS)
        for row in COMPANIES:
            name, web, desc, ind, model, cust, hq, stage, rnd, raise_, comm, val, arr, growth, custs, pilots, \
                tam, lead, founders, crm_id, notes = row
            writer.writerow([name, web, desc, ind, model, cust, hq, stage, rnd, raise_, comm, val, arr, growth,
                             custs, pilots, tam, lead, founders, crm_id, "A. Rivera", "Referral", notes])
    return path


def build_pipedrive(rng: random.Random, count: int = 120) -> Path:
    headers = ["Deal - ID", "Deal - Title", "Organization - Name", "Deal - Company Description",
               "Organization - Industry", "Deal - Business Model", "Deal - Customer Type", "Organization - Address",
               "Deal - Funding Stage", "Deal - Value", "Deal - Currency", "Deal - Committed",
               "Deal - Pre-money Valuation", "Deal - ARR", "Deal - Customers", "Deal - Pilots", "Deal - TAM",
               "Deal - Lead Investor", "Person - Name", "Person - Email", "Deal - Stage", "Deal - Owner",
               "Deal - Source channel", "Deal - Notes", "Deal - Add time"]
    weights = [p[4] for p in PROFILES]
    used: set[str] = set()
    rows: list[list[object]] = []
    for i in range(count):
        while True:
            name = f"{rng.choice(FIRST)}{rng.choice(SECOND)}"
            if name not in used:
                used.add(name)
                break
        industry, template, model, customer, _w = rng.choices(PROFILES, weights=weights)[0]
        desc = template.format(n=name, c=rng.choice(CUSTOMERS), t=rng.choice(TASKS))
        stage = rng.choice(STAGES)
        base = {"Pre-Seed": 6e5, "Seed": 2.5e6, "Seed+": 3e6, "Series A": 6e6, "Series B": 18e6, "": 3e6}[stage]
        raise_amount = round(base * rng.uniform(0.5, 1.6), -5)
        valuation = raise_amount * rng.uniform(3.5, 6)
        committed = raise_amount * rng.choice([0, 0, 0.2, 0.4, 0.6, 0.95])
        stage_rev = {"Pre-Seed": 0.0, "Seed": 5e5, "Seed+": 8e5, "Series A": 2e6, "Series B": 8e6, "": 5e5}[stage]
        arr = 0.0 if rng.random() < 0.2 else stage_rev * rng.uniform(0.3, 2.0)
        currency = "EUR" if "Germany" in (loc := rng.choice(LOCATIONS)) else "USD"
        email_domain = f"{name.lower()}.com"
        row: list[object] = [
            5000 + i, f"{name} deal", name, desc, industry, model, customer, loc, stage,
            int(raise_amount), currency, int(committed) if committed else "",
            money_text(valuation, rng), money_text(arr, rng) if arr else "Pre-revenue",
            rng.randint(3, 120) if arr else "", rng.choice(["", "", 2, 4]) if not arr else "",
            f"${rng.choice([2, 5, 8, 12, 20])}B", rng.choice(["", "", "", "Summit Partners Fund"]),
            f"{rng.choice(['Alex', 'Jordan', 'Sam', 'Riley', 'Casey'])} {rng.choice(['Lee', 'Patel', 'Garcia', 'Nowak'])}",
            f"founder@{email_domain}", rng.choice(PIPELINE), rng.choice(OWNERS), rng.choice(SOURCES), "",
            f"2026-0{rng.randint(1, 8)}-{rng.randint(10, 28)} 10:00:00",
        ]
        # Inject missing data.
        if rng.random() < 0.12:
            row[8] = ""
        if rng.random() < 0.10:
            row[9] = ""
        if rng.random() < 0.08:
            row[4] = ""
            row[3] = ""
        rows.append(row)

    # Conflicting ARR in notes, formula error, negative value, raise > valuation, duplicates.
    rows[3][23] = "Founder call: ARR is actually $400K, not what the CRM says"
    rows[5][13] = "#REF!"
    rows[7][11] = -250000
    rows[9][12] = "$1M"
    rows[9][9] = 3000000
    for source_index in (0, 10, 20, 30, 40, 50):
        dup = list(rows[source_index])
        dup[0] = 9000 + source_index
        dup[1] = f"{dup[2]} - follow up"
        dup[2] = f"{dup[2]}, Inc."
        dup[21] = "M. Okafor"
        rows.append(dup)

    wb = Workbook()
    ws = wb.active
    ws.title = "Deals"
    ws.append(headers)
    for row in rows:
        ws.append(row)
    notes = wb.create_sheet("Export info")
    notes.append(["Exported from", "Pipedrive (synthetic sample)"])
    notes.append(["Rows", len(rows)])
    path = ROOT / "pipedrive_export_120.xlsx"
    wb.save(path)
    return path


def build_dealum(rng: random.Random, count: int = 30) -> Path:
    headers = ["Startup name", "Website", "Short description", "Industry", "Stage", "Funding sought",
               "Already committed", "Pre-money valuation", "Country", "City", "Revenue (last 12 months)",
               "Team size", "Evaluation status", "Application date"]
    path = ROOT / "dealum_export.csv"
    weights = [p[4] for p in PROFILES]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for i in range(count):
            name = f"{rng.choice(FIRST)} {rng.choice(SECOND).title()}"
            industry, template, _m, _c, _w = rng.choices(PROFILES, weights=weights)[0]
            country, city = rng.choice([("USA", "Austin"), ("USA", "Boston"), ("United States", "Denver"),
                                        ("Canada", "Toronto"), ("USA", "Chicago"), ("United Kingdom", "London")])
            stage = rng.choice(["Seed", "Seed", "Series A", "Pre-seed", "Early revenue"])
            writer.writerow([name, f"www.{name.replace(' ', '').lower()}.com",
                             template.format(n=name, c=rng.choice(CUSTOMERS), t=rng.choice(TASKS)), industry, stage,
                             f"{rng.choice([0.8, 1.5, 2, 3, 4.5, 7])}M USD", rng.choice(["", "250k", "500k"]),
                             f"{rng.choice([6, 9, 12, 18])}M", country, city,
                             rng.choice(["", "0", "120000", "450000", "1,300,000"]), rng.randint(2, 30),
                             rng.choice(["New", "Screening", "Rejected"]), f"03/{i % 28 + 1:02d}/2026"])
    return path


DECKS = {
    "Stackwise_Seed_Deck_2026.pdf": [
        ("Stackwise", ["Revenue operations on autopilot", "stackwise.ai | Confidential"]),
        ("Problem", ["B2B software companies lose 12% of pipeline to broken handoffs."]),
        ("Solution", ["Stackwise is a revenue operations platform that syncs CRM, billing and product data."]),
        ("Traction", ["$1.3M ARR, growing 200% year over year", "60 paying customers including mid-market SaaS teams"]),
        ("Market", ["$11B total addressable market"]),
        ("Team", ["Riya Menon, CEO & Co-founder", "Ex-Salesforce product lead"]),
        ("The Ask", ["We are raising a $4M Seed round", "$1.5M already committed", "Headquartered in San Francisco, CA"]),
    ],
    "VerdantGrid - Series A deck.pdf": [
        ("VerdantGrid", ["Grid-scale energy storage", "verdantgrid.energy"]),
        ("Product", ["Modular battery systems for utilities and industrial sites."]),
        ("Traction", ["$2.1M revenue in 2025 from 4 utility customers"]),
        ("Financing", ["Raising a $12M Series A to scale manufacturing", "Based in Houston, TX"]),
    ],
    "Tidewater Compliance pitch.pdf": [
        ("Tidewater Compliance", ["Compliance automation for community banks", "tidewatercompliance.com"]),
        ("What we do", ["Tidewater Compliance is SaaS that automates regulatory reporting for community banks."]),
        ("Traction", ["$900K ARR", "22 paying customers", "Net revenue retention 125%"]),
        ("Market", ["TAM of $3.5B across 4,000 US community banks"]),
        ("Team", ["Marcus Bell, CEO & Founder", "Former bank examiner"]),
        ("Round", ["Raising $2.5M Seed", "Headquartered in Charlotte, NC"]),
    ],
}


def _pdf_deck(path: Path, slides: list[tuple[str, list[str]]]) -> None:
    c = canvas.Canvas(str(path), pagesize=landscape(letter))
    width, height = landscape(letter)
    for title, lines in slides:
        c.setFont("Helvetica-Bold", 28)
        c.drawString(60, height - 90, title)
        c.setFont("Helvetica", 18)
        y = height - 150
        for line in lines:
            c.drawString(60, y, line)
            y -= 34
        c.setFont("Helvetica", 9)
        c.drawString(60, 30, "SYNTHETIC SAMPLE - fictitious company")
        c.showPage()
    c.save()


def _pptx_deck(path: Path) -> None:
    prs = Presentation()
    slides = [
        ("LedgerLoop", ["Accounts payable automation for mid-market finance teams", "ledgerloop.com"]),
        ("Traction", ["$1.2M ARR", "45 paying customers", "150% year-over-year growth"]),
        ("Team", ["Maya Ortiz, CEO & Co-founder", "Dev Patel, CTO & Co-founder"]),
        ("Use of Funds", ["Engineering 45%", "Go-to-market 40%", "G&A 15%"]),
        ("Investment", ["Raising a $3M Seed round", "$1M committed", "Headquartered in Austin, TX"]),
    ]
    for title, lines in slides:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        body = slide.placeholders[1].text_frame
        body.text = lines[0]
        for line in lines[1:]:
            body.add_paragraph().text = line
        box = slide.shapes.add_textbox(Inches(0.3), Inches(7.0), Inches(6), Inches(0.4))
        box.text_frame.text = "SYNTHETIC SAMPLE - fictitious company"
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(9)
    prs.save(str(path))


def build_decks() -> list[Path]:
    folder = ROOT / "decks"
    folder.mkdir(exist_ok=True)
    paths = []
    for filename, slides in DECKS.items():
        path = folder / filename
        _pdf_deck(path, slides)
        paths.append(path)
    pptx = folder / "LedgerLoop_Investor_Presentation.pptx"
    _pptx_deck(pptx)
    paths.append(pptx)
    with zipfile.ZipFile(ROOT / "decks.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for path in paths:
            zf.write(path, arcname=f"decks/{path.name}")
    return paths


def build_portfolio() -> Path:
    path = ROOT / "portfolio.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Company", "Sector", "Description", "Website"])
        writer.writerow(["PayablesPro", "Fintech", "Accounts payable automation software for mid-market "
                                                  "finance teams and controllers", "payablespro.com"])
        writer.writerow(["RouteLogic", "Supply Chain / Logistics", "AI route optimization software that reduces "
                                                                   "fuel costs for trucking fleets", "routelogic.io"])
        writer.writerow(["ShiftBoard", "HR Tech", "Scheduling software for hourly workforces in retail",
                         "shiftboard.example"])
    return path


def build_investor() -> Path:
    criteria = InvestmentCriteria(
        preferred_sectors=["B2B Software"],
        excluded_sectors=["Biotech / Therapeutics", "Medical Devices"],
        preferred_stages=["Seed", "Series A"],
        min_raise=1_000_000, max_raise=5_000_000,
        min_check=250_000, max_check=1_000_000,
        lead_preference=LeadPreference.EITHER,
        geographic_focus=["United States"],
        traction_required=True,
        customer_type_preference=["B2B"],
        product_type_preference=["Software"],
        min_market_size=1_000_000_000,
        key_terms=["workflow automation", "vertical SaaS", "B2B Software"],
        hard_filters=[HardFilterType.SECTOR, HardFilterType.EXCLUDED_SECTOR, HardFilterType.STAGE,
                      HardFilterType.GEOGRAPHY, HardFilterType.RAISE_RANGE, HardFilterType.CHECK_SIZE,
                      HardFilterType.TRACTION],
    )
    profile = InvestorProfile(
        name="Synthetic Seed Fund (acceptance test)",
        investor_type=InvestorType.VENTURE_FUND,
        mandate_summary="Seed–Series A B2B software in the United States; $250K–$1M checks into $1M–$5M rounds; "
                        "commercial traction required.",
        criteria=criteria,
        thesis_text="We invest in B2B software companies from Seed through Series A in the United States. "
                    "We write checks of $250K to $1M in rounds of $1M-$5M. Companies must have commercial traction. "
                    "We do not invest in biotech or medical devices. We prefer vertical SaaS and workflow automation.",
        portfolio=[PortfolioCompany(name="PayablesPro", sector="Fintech",
                                    description="Accounts payable automation software for mid-market finance teams")],
    )
    path = ROOT / "investor_acceptance.json"
    path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    return path


def main() -> None:
    rng = random.Random(20260916)
    outputs = [build_generic_csv(), build_pipedrive(rng), build_dealum(rng), *build_decks(), build_portfolio(),
               build_investor()]
    for path in outputs:
        print(f"wrote {path.relative_to(ROOT.parent)}")


if __name__ == "__main__":
    main()
