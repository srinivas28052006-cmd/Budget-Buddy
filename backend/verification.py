"""Strict evidence verification and query intent analysis for BudgetBuddy."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from backend.database import normalize_budget_year
from backend.paragraph_extractor import extract_financial_figures
from config import Config

NOT_MENTIONED_MSG = "Not mentioned in the budget speeches."

# Detect explicit financial year references in natural-language questions
_YEAR_PATTERNS = [
    re.compile(r"\b(202[2-6])\s*[-–/]\s*(20)?(2[3-7])\b"),
    re.compile(r"\bFY\s*(202[2-6])\s*[-–/]?\s*(2[3-7])?\b", re.IGNORECASE),
]

# Detect explicit requests to perform independent math/calculations
_CALCULATION_RE = re.compile(
    r"\b(?:calculate|compute|sum|total\s+of\s+all|add\s+up|growth\s+rate\s+between|"
    r"percentage\s+increase\s+from|percentage\s+change\s+between|difference\s+between\s+202\d)\b",
    re.IGNORECASE,
)

# Detect figure-lookup questions ("In which paragraph was X mentioned?")
_PARA_LOOKUP_RE = re.compile(
    r"\b(?:which\s+paragraph|what\s+paragraph|paragraph\s+number|where\s+was)\b",
    re.IGNORECASE,
)

# Detect unsupported out-of-range years (e.g., 2019-20, 2020-21, 2021-22, 2028-29)
_ANY_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\s*[-–/]\s*(?:\d{2,4})\b|\b(20(?:1\d|2[0189]|3\d))\b")

# Detect pure greetings / conversational small-talk so they don't falsely match speech substrings
_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|hlo|hola|namaste|good\s+(?:morning|afternoon|evening)|"
    r"how\s+are\s+you|thanks|thank\s+you|ok|okay|bye|goodbye)\s*[!?.]*\s*$",
    re.IGNORECASE,
)


def detect_budget_year_in_question(question: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Identify a supported or unsupported budget year mentioned in the question.

    Returns (supported_year, unsupported_year_text).
    """
    for pat in _YEAR_PATTERNS:
        m = pat.search(question)
        if m:
            start_yr = m.group(1)
            end_short = m.group(3) if len(m.groups()) >= 3 else m.group(2)
            if start_yr and end_short:
                candidate = normalize_budget_year(f"{start_yr}-{end_short}")
                if candidate:
                    return candidate, None
            elif start_yr:
                idx = int(start_yr)
                candidate = normalize_budget_year(f"{idx}-{str(idx + 1)[2:]}")
                if candidate:
                    return candidate, None

    # Check single year mention like "in 2025" or "2024 budget"
    single_match = re.search(r"\b(202[2-6])\b", question)
    if single_match:
        yr = int(single_match.group(1))
        candidate = normalize_budget_year(f"{yr}-{str(yr + 1)[2:]}")
        if candidate:
            return candidate, None

    # Check out-of-range years
    unsupported = _ANY_YEAR_RE.search(question)
    if unsupported:
        return None, unsupported.group(0)

    return None, None


def is_calculation_request(question: str) -> bool:
    """Detect whether the user is asking for independent arithmetic/growth computation."""
    return bool(_CALCULATION_RE.search(question))


def is_greeting(question: str) -> bool:
    """Detect pure greetings / conversational small-talk."""
    return bool(_GREETING_RE.match(question))


def is_paragraph_lookup_question(question: str) -> bool:
    """Detect whether the user asks which paragraph mentions a figure or topic."""
    return bool(_PARA_LOOKUP_RE.search(question))


def _has_meaningful_overlap(question: str, candidates: List[Dict[str, Any]]) -> bool:
    """Verify at least one candidate passes semantic + specific lexical relevance threshold."""
    if not candidates:
        return False

    top = candidates[0]
    if top.get("matched_numbers"):
        return True

    specific_matches = top.get("specific_matches", [])
    specific_query_tokens = top.get("specific_query_tokens", [])
    sem_score = top.get("semantic_score", 0.0)
    combined_score = top.get("combined_score", 0.0)

    has_substantive_match = any(len(t) >= 3 for t in specific_matches) or (bool(specific_matches) and sem_score >= 0.22)
    if has_substantive_match and (sem_score >= 0.08 or combined_score >= 0.25):
        return True
    if not specific_query_tokens and sem_score >= 0.35:
        return True
    if sem_score >= 0.56:
        return True
    return False


def _detect_conflicting_or_multiple_mentions(
    question: str,
    evidence: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Detect if the retrieved evidence contains multiple distinct figures for the same
    query (e.g., multiple paragraphs mentioning different numbers or multiple years).
    """
    if len(evidence) <= 1:
        return {"ambiguous": False, "multiple_years": False, "distinct_figures": []}

    years_present = sorted({e["budget_year"] for e in evidence})
    all_figures: List[str] = []
    para_with_figures = 0
    for item in evidence:
        figs = extract_financial_figures(item["paragraph_text"])
        item["exact_figures"] = figs
        if figs:
            para_with_figures += 1
            for f in figs:
                if f not in all_figures:
                    all_figures.append(f)

    # Check if question seeks a single figure/target/allocation and multiple distinct figures exist
    asks_figure = bool(
        re.search(
            r"\b(?:how\s+much|allocation|allocated|target|deficit|figure|amount|outlay|crore|percent|%)\b",
            question,
            re.IGNORECASE,
        )
    )
    same_year_multiple_figs = len(years_present) == 1 and para_with_figures >= 2 and len(all_figures) >= 2 and asks_figure
    multi_year = len(years_present) > 1

    return {
        "ambiguous": same_year_multiple_figs,
        "multiple_years": multi_year,
        "years_present": years_present,
        "distinct_figures": all_figures,
    }


def verify_retrieval_evidence(
    question: str,
    selected_year: Optional[str],
    detected_year: Optional[str],
    unsupported_year: Optional[str],
    candidates: List[Dict[str, Any]],
    uploaded_years: List[str],
) -> Dict[str, Any]:
    """
    Apply strict evidence verification rules before generating any answer.

    Returns a structured verification report:
    - status: 'verified' | 'ambiguous' | 'not_found' | 'year_conflict' | 'calculation_disallowed'
    - effective_year: Optional[str]
    - verified_evidence: list[dict]
    - notice: Optional[str]
    """
    # Handle greetings / conversational small-talk without matching random speech substrings
    if _GREETING_RE.match(question):
        return {
            "status": "not_found",
            "effective_year": selected_year,
            "verified_evidence": [],
            "notice": (
                "Hello! Ask a specific question about India's Union Budget speeches (2022–23 to 2026–27), "
                'such as "What was the fiscal deficit target in 2024-25?" or '
                '"How much was allocated for railways in 2025-26?".'
            ),
        }

    # Rule: Never invent answers for unsupported budget years (outside 2022-23..2026-27)
    if unsupported_year and not detected_year and not selected_year:
        return {
            "status": "not_found",
            "effective_year": None,
            "verified_evidence": [],
            "notice": (
                f"{NOT_MENTIONED_MSG} BudgetBuddy only supports India's official Union Budget speeches "
                f"from 2022–23 to 2026–27 (year '{unsupported_year}' is outside scope)."
            ),
        }

    # Rule: Never mix figures across different years when user explicitly conflicts filter vs question
    if selected_year and detected_year and selected_year != detected_year:
        return {
            "status": "year_conflict",
            "effective_year": selected_year,
            "verified_evidence": [],
            "notice": (
                f"Conflicting budget years specified: the year filter is set to {selected_year}, "
                f"while your question references {detected_year}. Please align the year filter with your question "
                "or select 'All Years' so figures from different financial years are never mixed."
            ),
        }

    effective_year = selected_year or detected_year

    # Check if no speeches are indexed at all
    if not uploaded_years:
        return {
            "status": "not_found",
            "effective_year": effective_year,
            "verified_evidence": [],
            "notice": (
                f"{NOT_MENTIONED_MSG} No official budget speech PDFs have been uploaded and processed yet."
            ),
        }

    # Check if the requested specific year hasn't been uploaded yet
    if effective_year and effective_year not in uploaded_years:
        return {
            "status": "not_found",
            "effective_year": effective_year,
            "verified_evidence": [],
            "notice": (
                f"{NOT_MENTIONED_MSG} The official Union Budget speech PDF for {effective_year} "
                "has not been uploaded yet."
            ),
        }

    # Rule: Never calculate totals or growth rates independently
    if is_calculation_request(question):
        relevant = [c for c in candidates if c.get("combined_score", 0.0) >= 0.32][:3]
        for item in relevant:
            item["exact_figures"] = extract_financial_figures(item["paragraph_text"])
        return {
            "status": "calculation_disallowed",
            "effective_year": effective_year,
            "verified_evidence": relevant,
            "notice": (
                "BudgetBuddy strictly reports figures verbatim from the official Union Budget speeches and "
                "does not independently calculate totals, differences, or growth rates."
            ),
        }

    # Filter candidates that meet relevance threshold
    if not _has_meaningful_overlap(question, candidates):
        return {
            "status": "not_found",
            "effective_year": effective_year,
            "verified_evidence": [],
            "notice": NOT_MENTIONED_MSG,
        }

    # Select top grounded paragraphs with meaningful similarity
    top_score = candidates[0]["combined_score"]
    verified: List[Dict[str, Any]] = []
    for c in candidates:
        if len(verified) >= 4:
            break
        # Keep paragraphs close in score to top hit, or with direct numeric/specific-keyword hits
        if (
            c["combined_score"] >= max(0.32, top_score - 0.14)
            or c.get("matched_numbers")
            or (c.get("specific_matches") and c["combined_score"] >= max(0.24, top_score - 0.15))
        ):
            item = dict(c)
            item["exact_figures"] = extract_financial_figures(item["paragraph_text"])
            verified.append(item)

    if not verified:
        return {
            "status": "not_found",
            "effective_year": effective_year,
            "verified_evidence": [],
            "notice": NOT_MENTIONED_MSG,
        }

    # If user asked "In which paragraph was <figure> mentioned?", narrow to paragraphs containing that figure if any
    if is_paragraph_lookup_question(question):
        numeric_hits = [v for v in verified if v.get("matched_numbers")]
        if numeric_hits:
            verified = numeric_hits

    conflict_info = _detect_conflicting_or_multiple_mentions(question, verified)

    status = "ambiguous" if conflict_info["ambiguous"] else "verified"
    return {
        "status": status,
        "effective_year": effective_year,
        "verified_evidence": verified,
        "conflict_info": conflict_info,
        "notice": None,
    }


def verify_generated_figures_in_evidence(answer_text: str, evidence: List[Dict[str, Any]]) -> bool:
    """
    Safety guard (especially when optional LLM formatting is enabled):
    Ensure every numeric token in the generated answer appears in either the
    evidence text or the evidence metadata (budget years, paragraph numbers, page numbers).
    """
    allowed_numbers = set()
    for item in evidence:
        allowed_numbers.update(re.findall(r"\d[\d,]*(?:\.\d+)?", item["paragraph_text"]))
        allowed_numbers.update(re.findall(r"\d+", str(item["budget_year"])))
        allowed_numbers.update(re.findall(r"\d+(?:\.\d+)?", str(item["paragraph_number"])))
        allowed_numbers.add(str(item["page_number"]))

    answer_numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", answer_text)
    for num in answer_numbers:
        if num not in allowed_numbers:
            return False
    return True
