"""Paragraph segmentation, numbering preservation, topic tagging, and figure extraction."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

# Patterns that match official budget speech paragraph numbering at line start
# Examples: "1. Text...", "14.2 Text...", "(15) Text..." (sub-bullets like "1)" are kept inside paragraphs)
_NUMBERED_INLINE_RE = re.compile(
    r"^\s*(?:\((\d{1,3}(?:\.\d{1,2})?)\)|(\d{1,3}(?:\.\d{1,2})?)\.)\s+(.+)$"
)
# Number alone on a line (common in PDF column/block extraction), e.g., "14."
_NUMBER_ONLY_RE = re.compile(r"^\s*(?:\((\d{1,3})\)|(\d{1,3})\.)\s*$")

# Heading / section title patterns (short title-case or ALL-CAPS lines without trailing period)
_HEADING_RE = re.compile(r"^[A-Z][A-Za-z0-9\s,&:/\-–()]{2,80}$")

# Financial figures / percentages / allocations regex (preserves exact surface text)
_FIGURE_RE = re.compile(
    r"(?:"
    r"(?:₹|Rs\.?|INR)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:lakh\s+crore|crore|lakh|thousand|million|billion))?"
    r"|"
    r"\d[\d,]*(?:\.\d+)?\s*(?:lakh\s+crore|crore|lakh|%|per\s*cent|percent|GW|MW|km|million|billion)"
    r")",
    re.IGNORECASE,
)

TOPIC_KEYWORDS: Dict[str, List[str]] = {
    "Railways & Transport": [
        "railway", "railways", "vande bharat", "train", "metro", "rail",
        "highway", "expressway", "road", "aviation", "airport", "port",
        "shipping", "logistics", "pm gati shakti", "gati shakti", "freight",
        "corridor", "transport", "bridge", "udān", "udan",
    ],
    "Agriculture & Rural Development": [
        "agriculture", "agricultural", "farmer", "farmers", "kisan", "crop",
        "irrigation", "mandi", "msp", "fertilizer", "fertiliser", "rural",
        "panchayat", "dairy", "fisheries", "animal husbandry", "horticulture",
        "oilseeds", "pulses", "millets", "shree anna", "natural farming",
        "mgnrega", "gramin", "agri",
    ],
    "Fiscal Policy & Deficit": [
        "fiscal deficit", "revenue deficit", "primary deficit", "gdp",
        "borrowing", "g-sec", "debt", "fiscal consolidation", "revised estimate",
        "budget estimate", "capital expenditure", "capex", "total expenditure",
        "total receipts", "fiscal", "frbm", "macroeconomic", "inflation",
    ],
    "Taxation & Customs": [
        "tax", "taxes", "income tax", "direct tax", "indirect tax", "gst",
        "customs", "duty", "tariff", "tds", "tcs", "rebate", "slab",
        "exemption", "deduction", "surcharge", "capital gains", "assessment",
        "cbdT", "cbic", "vivad se vishwas", "angel tax", "corporate tax",
    ],
    "Education & Skill Development": [
        "education", "school", "university", "college", "iit", "iim", "aiims",
        "skill", "skilling", "internship", "apprenticeship", "student", "students",
        "scholarship", "nep", "national education policy", "teacher", "training",
        "iti", "pm shri", "research fellowship", "literacy", "stem",
    ],
    "Health & Family Welfare": [
        "health", "healthcare", "hospital", "medical", "ayushman", "vaccine",
        "vaccination", "pharma", "pharmaceutical", "nutrition", "anganwadi",
        "saksham", "poshan", "maternal", "disease", "sickle cell", "cancer",
        "nursing", "doctor", "tele-mental", "mental health",
    ],
    "Infrastructure & Energy": [
        "infrastructure", "energy", "power", "electricity", "solar", "nuclear",
        "renewable", "grid", "hydrogen", "rooftop", "battery", "storage",
        "thermal", "transmission", "telecom", "5g", "broadband", "smart city",
        "water", "jal jeevan", "sanitation",
    ],
    "MSME, Industry & Commerce": [
        "msme", "startup", "start-up", "manufacturing", "make in india", "pli",
        "production linked", "export", "import", "trade", "credit guarantee",
        "mudra", "industry", "industrial", "textile", "semiconductor", "electronics",
        "ease of doing business", "jan vishwas", "entrepreneur",
    ],
    "Technology, Digital & AI": [
        "digital", "artificial intelligence", "ai", "dpi", "digital public infrastructure",
        "quantum", "space", "isro", "deep tech", "r&d", "innovation", "anusandhan",
        "data", "cyber", "fintech", "upi", "e-governance", "digilocker",
    ],
    "Social Welfare & Employment": [
        "employment", "job", "jobs", "youth", "women", "nari shakti", "mahila",
        "welfare", "garib", "poor", "pension", "insurance", "divyang",
        "tribal", "sc/st", "pm vishwakarma", "artisan", "lakhpati didi",
        "shg", "self help group", "social security",
    ],
    "Urban Development & Housing": [
        "urban", "housing", "pm awas", "awas yojana", "city", "cities",
        "municipal", "transit", "slum", "affordable housing", "real estate",
        "metro rail", "water supply", "waste management",
    ],
    "Environment & Green Growth": [
        "green", "climate", "carbon", "net zero", "environment", "forest",
        "mangrove", "mishti", "ev", "electric vehicle", "e-bus", "bio-manufacturing",
        "circular economy", "pollution", "clean", "sustainability",
    ],
    "Defence & Internal Security": [
        "defence", "defense", "military", "armed forces", "border",
        "security", "police", "modernisation", "modernization", "drdo",
    ],
    "Banking & Financial Sector": [
        "bank", "banking", "rbi", "sebi", "gift city", "ifsc", "nbfc",
        "bond", "equity", "insurance", "fdi", "financial sector", "credit",
        "ibc", "insolvency", "npa", "jan dhan",
    ],
}


def classify_topic(text: str) -> str:
    """Assign the best matching budget topic based on keyword frequencies."""
    lowered = text.lower()
    best_topic = "General / Economic Overview"
    best_score = 0

    for topic, keywords in TOPIC_KEYWORDS.items():
        score = 0
        for kw in keywords:
            # Word-boundary aware match for short tokens
            if len(kw) <= 4:
                matches = re.findall(rf"\b{re.escape(kw)}\b", lowered)
                score += len(matches) * 2
            else:
                if kw in lowered:
                    score += lowered.count(kw) * 2
        if score > best_score:
            best_score = score
            best_topic = topic

    return best_topic


def extract_financial_figures(text: str) -> List[str]:
    """Extract exact monetary/percentage/quantity strings from paragraph text."""
    seen = set()
    figures: List[str] = []
    for match in _FIGURE_RE.finditer(text):
        fig = re.sub(r"\s+", " ", match.group(0)).strip()
        if fig and fig not in seen:
            seen.add(fig)
            figures.append(fig)
    return figures


def _clean_paragraph_body(lines: List[str]) -> str:
    """Join wrapped PDF lines into a clean paragraph without altering wording or numbers."""
    joined = ""
    for line in lines:
        part = line.strip()
        if not part:
            continue
        if not joined:
            joined = part
        elif joined.endswith("-") and len(joined) >= 2 and joined[-2].isalpha() and part[0].islower():
            # Repair soft line-break hyphenation across PDF lines
            joined = joined[:-1] + part
        else:
            joined = f"{joined} {part}"
    return re.sub(r"\s+", " ", joined).strip()


def _is_likely_heading(line: str) -> bool:
    """Detect standalone section headings that should not be merged as numbered paragraphs."""
    stripped = line.strip()
    if not stripped or len(stripped) > 85:
        return False
    if stripped.endswith(".") or stripped.endswith(","):
        return False
    if _NUMBERED_INLINE_RE.match(stripped) or _NUMBER_ONLY_RE.match(stripped):
        return False
    if re.match(r"^(?:Part\s+[AB]|ANNEXURE|BUDGET\s+\d{4})", stripped, re.I):
        return True
    if _HEADING_RE.match(stripped) and len(stripped.split()) <= 10 and not any(c.isdigit() for c in stripped):
        return True
    return False


def extract_paragraphs_from_pages(pages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Extract structured paragraphs from page-by-page PDF text.

    - Preserves explicit paragraph numbers (e.g., '1', '24', '14.2') when present.
    - Preserves the page_number where each paragraph starts.
    - Handles PDFs with missing paragraph numbers or irregular formatting by
      segmenting on blank lines / section breaks and assigning 'Unnumbered-N'
      rather than inventing official paragraph numbers.
    """
    raw_paragraphs: List[Dict[str, Any]] = []

    current_num: str | None = None
    current_page: int | None = None
    current_lines: List[str] = []
    pending_number: str | None = None
    pending_number_page: int | None = None
    unnumbered_counter = 0

    def flush_current() -> None:
        nonlocal current_num, current_page, current_lines, unnumbered_counter
        body = _clean_paragraph_body(current_lines)
        if body and len(body) >= 15:
            if current_num is None:
                unnumbered_counter += 1
                para_num = f"Unnumbered-{unnumbered_counter}"
            else:
                para_num = current_num
            raw_paragraphs.append(
                {
                    "paragraph_number": para_num,
                    "page_number": current_page or 1,
                    "paragraph_text": body,
                    "is_explicitly_numbered": current_num is not None,
                }
            )
        current_num = None
        current_page = None
        current_lines = []

    for page in pages:
        page_num = int(page["page_number"])
        lines = page.get("lines") or page.get("text", "").splitlines()

        for raw_line in lines:
            line = raw_line.strip()

            # Blank line: if we're building an unnumbered block, treat blank line as paragraph separator
            if not line:
                if current_lines and current_num is None:
                    flush_current()
                continue

            # Check if a standalone number appeared on the previous line (e.g. "14.")
            if pending_number is not None:
                # Ignore if this line is also just a number or a short heading
                if not _NUMBER_ONLY_RE.match(line) and not _is_likely_heading(line):
                    flush_current()
                    current_num = pending_number
                    current_page = pending_number_page or page_num
                    current_lines = [line]
                    pending_number = None
                    pending_number_page = None
                    continue
                pending_number = None
                pending_number_page = None

            # Pattern 1: "14. Some text..." or "(14) Some text..."
            inline_match = _NUMBERED_INLINE_RE.match(line)
            if inline_match:
                num_val = inline_match.group(1) or inline_match.group(2)
                rest_text = inline_match.group(3).strip()
                # Avoid false positives like "2024. Economic growth..." (years >= 1900)
                numeric_head = float(num_val)
                if 1 <= numeric_head <= 500 and len(rest_text) >= 3:
                    flush_current()
                    current_num = num_val
                    current_page = page_num
                    current_lines = [rest_text]
                    continue

            # Pattern 2: standalone paragraph number on its own line, e.g. "14."
            num_only_match = _NUMBER_ONLY_RE.match(line)
            if num_only_match:
                num_val = num_only_match.group(1) or num_only_match.group(2)
                if num_val and 1 <= int(num_val) <= 500:
                    pending_number = num_val
                    pending_number_page = page_num
                    continue

            # Pattern 3: Standalone section heading
            if _is_likely_heading(line):
                # Flush only if we already have substantial content
                if current_lines:
                    flush_current()
                continue

            # Normal continuation line
            if current_page is None:
                current_page = page_num
            current_lines.append(line)

    flush_current()

    # Post-process: if a numbered paragraph accidentally swallowed an unnumbered block
    # or if a PDF had zero explicit numbers, split very long unnumbered blocks cleanly.
    structured: List[Dict[str, Any]] = []
    for item in raw_paragraphs:
        text = item["paragraph_text"]
        topic = classify_topic(text)
        figures = extract_financial_figures(text)
        structured.append(
            {
                "paragraph_number": item["paragraph_number"],
                "page_number": item["page_number"],
                "paragraph_text": text,
                "topic": topic,
                "exact_figures": figures,
                "is_explicitly_numbered": item["is_explicitly_numbered"],
            }
        )

    return structured
