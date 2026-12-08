"""Evidence-grounded answer formatting for BudgetBuddy."""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Dict, List, Optional

from backend.verification import (
    NOT_MENTIONED_MSG,
    is_paragraph_lookup_question,
    verify_generated_figures_in_evidence,
)
from config import Config


def _select_focused_sentences(question: str, paragraph_text: str, max_sentences: int = 2) -> str:
    """Pick the most relevant verbatim sentences from a retrieved paragraph."""
    sentences = re.split(r"(?<=[.!?])\s+", paragraph_text.strip())
    if len(sentences) <= max_sentences:
        return paragraph_text.strip()

    q_words = {
        w for w in re.findall(r"[a-zA-Z0-9%.₹]+", question.lower()) if len(w) > 2
    }
    scored = []
    for idx, sent in enumerate(sentences):
        s_lower = sent.lower()
        overlap = sum(1 for w in q_words if w in s_lower)
        has_fig = 1 if re.search(r"(?:₹|rs\.?|crore|lakh|%|per\s*cent)", s_lower) else 0
        scored.append((overlap * 2 + has_fig, -idx, idx, sent))

    scored.sort(reverse=True)
    chosen_indices = sorted(item[2] for item in scored[:max_sentences])
    return " ".join(sentences[i] for i in chosen_indices)


def _format_deterministic_answer(
    question: str,
    verification_result: Dict[str, Any],
) -> str:
    """Compose a strictly grounded answer solely from verified budget speech paragraphs."""
    status = verification_result["status"]
    evidence: List[Dict[str, Any]] = verification_result.get("verified_evidence", [])
    notice: Optional[str] = verification_result.get("notice")

    if status in {"not_found", "year_conflict"}:
        return notice or NOT_MENTIONED_MSG

    if status == "calculation_disallowed":
        lines = [notice or "Independent calculations are not permitted."]
        if evidence:
            lines.append("")
            lines.append("Relevant figures mentioned directly in the official speech text:")
            for item in evidence:
                figs = ", ".join(item.get("exact_figures") or [])
                fig_note = f" (Figures: {figs})" if figs else ""
                lines.append(
                    f"- Budget {item['budget_year']} | Paragraph {item['paragraph_number']}, "
                    f"Page {item['page_number']}{fig_note}: \"{_select_focused_sentences(question, item['paragraph_text'])}\""
                )
        else:
            lines.append(NOT_MENTIONED_MSG)
        return "\n".join(lines)

    if not evidence:
        return NOT_MENTIONED_MSG

    conflict_info = verification_result.get("conflict_info") or {}
    lines: List[str] = []

    if status == "ambiguous":
        lines.append(
            "The available budget speech text contains multiple figures or references for this query "
            "and does not establish a single unambiguous figure without additional context. "
            "Below are the exact statements from the official speech:"
        )
        lines.append("")
        for item in evidence:
            snippet = _select_focused_sentences(question, item["paragraph_text"])
            lines.append(
                f"- Budget {item['budget_year']} (Paragraph {item['paragraph_number']}, Page {item['page_number']}): "
                f"\"{snippet}\""
            )
        return "\n".join(lines)

    if is_paragraph_lookup_question(question):
        lines.append("Matching figure/topic reference(s) found in the official Union Budget speeches:")
        lines.append("")
        for item in evidence:
            snippet = _select_focused_sentences(question, item["paragraph_text"])
            lines.append(
                f"- Budget {item['budget_year']} — Paragraph {item['paragraph_number']} (Page {item['page_number']}): "
                f"\"{snippet}\""
            )
        return "\n".join(lines)

    if conflict_info.get("multiple_years") and not verification_result.get("effective_year"):
        lines.append(
            "No single budget year was specified; below are the relevant official statements grouped by budget year "
            "(figures from different years are kept separate):"
        )
        lines.append("")
        by_year: Dict[str, List[Dict[str, Any]]] = {}
        for item in evidence:
            by_year.setdefault(item["budget_year"], []).append(item)

        for yr in sorted(by_year.keys()):
            for item in by_year[yr]:
                snippet = _select_focused_sentences(question, item["paragraph_text"])
                lines.append(
                    f"- Budget {yr} (Paragraph {item['paragraph_number']}, Page {item['page_number']}): "
                    f"\"{snippet}\""
                )
        return "\n".join(lines)

    # Single-year or focused verified response
    primary = evidence[0]
    lead_snippet = _select_focused_sentences(question, primary["paragraph_text"], max_sentences=2)
    lines.append(
        f"According to the Union Budget {primary['budget_year']} speech "
        f"(Paragraph {primary['paragraph_number']}, Page {primary['page_number']}): "
        f"{lead_snippet}"
    )

    if primary.get("exact_figures"):
        lines.append(f"Exact figure(s) cited: {', '.join(primary['exact_figures'])}.")

    if len(evidence) > 1:
        lines.append("")
        lines.append("Additional supporting paragraph(s):")
        for extra in evidence[1:]:
            extra_snippet = _select_focused_sentences(question, extra["paragraph_text"], max_sentences=2)
            lines.append(
                f"- Budget {extra['budget_year']} (Paragraph {extra['paragraph_number']}, Page {extra['page_number']}): "
                f"{extra_snippet}"
            )

    return "\n".join(lines)


def _format_with_optional_llm(
    question: str,
    evidence: List[Dict[str, Any]],
    deterministic_fallback: str,
) -> str:
    """
    Optionally format the verified evidence using an OpenAI-compatible LLM.
    If disabled, unreachable, or if the LLM introduces any ungrounded figure,
    immediately return the deterministic grounded answer.
    """
    if Config.LLM_PROVIDER != "openai" or not Config.OPENAI_API_KEY:
        return deterministic_fallback

    evidence_block = "\n\n".join(
        f"[Year: {e['budget_year']} | Paragraph: {e['paragraph_number']} | Page: {e['page_number']}]\n{e['paragraph_text']}"
        for e in evidence
    )

    system_prompt = (
        "You are BudgetBuddy, an official Indian Union Budget speech research assistant. "
        "Answer the user's question using ONLY the exact facts and figures present in the provided official paragraphs. "
        "Do NOT invent numbers, do NOT compute sums or growth rates, and do NOT mix figures across years. "
        "Cite the exact budget year, paragraph number, and page number."
    )
    user_prompt = f"Question: {question}\n\nVerified Official Speech Paragraphs:\n{evidence_block}"

    payload = json.dumps(
        {
            "model": Config.OPENAI_MODEL,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        f"{Config.OPENAI_BASE_URL.rstrip('/')}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {Config.OPENAI_API_KEY}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"].strip()
            if content and verify_generated_figures_in_evidence(content, evidence):
                return content
    except Exception:
        pass

    return deterministic_fallback


def generate_grounded_answer(
    question: str,
    verification_result: Dict[str, Any],
) -> Dict[str, Any]:
    """Produce final grounded answer and structured source citation list."""
    deterministic = _format_deterministic_answer(question, verification_result)
    evidence = verification_result.get("verified_evidence", [])

    if verification_result["status"] in {"verified", "ambiguous"} and evidence:
        final_answer = _format_with_optional_llm(question, evidence, deterministic)
    else:
        final_answer = deterministic

    sources = [
        {
            "paragraph_id": item["paragraph_id"],
            "speech_id": item["speech_id"],
            "budget_year": item["budget_year"],
            "paragraph_number": item["paragraph_number"],
            "page_number": item["page_number"],
            "topic": item["topic"],
            "source_pdf": item["source_pdf"],
            "quoted_text": item["paragraph_text"],
            "exact_figures": item.get("exact_figures", []),
            "relevance_score": item.get("combined_score", 0.0),
        }
        for item in evidence
    ]

    return {
        "answer": final_answer,
        "status": verification_result["status"],
        "budget_year": verification_result.get("effective_year") or "All Years",
        "sources": sources,
    }
