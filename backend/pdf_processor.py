"""PDF ingestion and text extraction using PyMuPDF."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pymupdf

from config import Config


class PDFProcessingError(Exception):
    """Raised when an uploaded PDF cannot be parsed or contains no extractable text."""


def compute_file_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _is_toc_or_cover_page(page_text: str, page_number: int) -> bool:
    """Detect front-matter cover pages and Table of Contents pages in official Budget PDFs."""
    stripped = page_text.strip()
    if not stripped:
        return True
    upper_text = stripped.upper()
    upper_lines = [ln.strip().upper() for ln in stripped.splitlines() if ln.strip()]
    if page_number <= 5:
        if any(ln in {"CONTENTS", "TABLE OF CONTENTS"} for ln in upper_lines[:4]):
            return True
        if "PART – A" in upper_text and "PAGE NO." in upper_text:
            return True
        # Cover page containing only title/minister/date metadata
        if (
            len(stripped) < 220
            and ("MINISTER OF FINANCE" in upper_text or "SPEECH OF" in upper_text)
            and "HON’BLE SPEAKER" not in upper_text
            and "HON'BLE SPEAKER" not in upper_text
        ):
            return True
    return False


def _clean_page_lines(raw_lines: List[str], page_number: int) -> List[str]:
    """Normalize PDF page lines while preserving blank paragraph separators and stripping page headers/footers."""
    cleaned: List[str] = []
    total_lines = len(raw_lines)
    for idx, line in enumerate(raw_lines):
        stripped = re.sub(r"[ \t]+", " ", line).strip()
        if not stripped:
            if cleaned and cleaned[-1] != "":
                cleaned.append("")
            continue
        # Drop isolated printed or PDF page numbers at top or bottom of a page (no trailing period)
        if (idx <= 2 or idx >= total_lines - 3) and re.fullmatch(r"\d{1,3}", stripped):
            continue
        if (idx <= 2 or idx >= total_lines - 3) and re.fullmatch(r"(?:Page\s*)?\d+\s*(?:of\s*\d+)?", stripped, re.I):
            continue
        cleaned.append(stripped)
    return cleaned


def _extract_lines_with_layout_gaps(page: pymupdf.Page, page_number: int) -> List[str]:
    """
    Extract text lines using PyMuPDF text blocks & line bounding boxes so visual
    paragraph breaks (vertical gaps) are preserved as blank lines.
    """
    page_dict = page.get_text("dict")
    blocks = [b for b in page_dict.get("blocks", []) if b.get("type") == 0]
    if not blocks:
        raw = page.get_text("text") or ""
        return _clean_page_lines(raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"), page_number)

    blocks.sort(key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))

    lines_out: List[str] = []
    prev_line_bottom: float | None = None
    prev_line_height: float | None = None

    for block in blocks:
        block_lines = block.get("lines", [])
        for line_obj in block_lines:
            bbox = line_obj.get("bbox", (0, 0, 0, 0))
            top_y, bottom_y = float(bbox[1]), float(bbox[3])
            line_height = max(bottom_y - top_y, 8.0)

            spans_text = "".join(span.get("text", "") for span in line_obj.get("spans", []))
            stripped = re.sub(r"[ \t]+", " ", spans_text).strip()
            if not stripped:
                continue

            if prev_line_bottom is not None and prev_line_height is not None:
                gap = top_y - prev_line_bottom
                if gap > max(prev_line_height * 0.85, 10.0):
                    if lines_out and lines_out[-1] != "":
                        lines_out.append("")

            lines_out.append(stripped)
            prev_line_bottom = bottom_y
            prev_line_height = line_height

        if lines_out and lines_out[-1] != "":
            lines_out.append("")

    return _clean_page_lines(lines_out, page_number)


def extract_pdf_pages(pdf_path: Path) -> Dict[str, Any]:
    """
    Extract text page-by-page from a PDF using PyMuPDF.

    Reads bytes into memory before opening so OS file handles are never locked on Windows.
    """
    if not pdf_path.exists() or not pdf_path.is_file():
        raise PDFProcessingError("Uploaded PDF file could not be found on disk.")

    if pdf_path.stat().st_size == 0:
        raise PDFProcessingError("The uploaded PDF file is empty (0 bytes).")

    pdf_bytes = pdf_path.read_bytes()
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFProcessingError(f"Invalid or corrupted PDF file: {exc}") from exc

    try:
        if doc.needs_pass:
            raise PDFProcessingError("The PDF is password-protected and cannot be processed.")

        total_pages = doc.page_count
        if total_pages == 0:
            raise PDFProcessingError("The PDF contains zero pages.")

        pages: List[Dict[str, Any]] = []
        total_chars = 0

        for page_idx in range(total_pages):
            page = doc.load_page(page_idx)
            page_number = page_idx + 1
            raw_text = page.get_text("text") or ""
            total_chars += len(raw_text.strip())

            if _is_toc_or_cover_page(raw_text, page_number):
                continue

            cleaned_lines = _extract_lines_with_layout_gaps(page, page_number)
            page_text = "\n".join(cleaned_lines).strip()
            if page_text:
                pages.append(
                    {
                        "page_number": page_number,
                        "text": page_text,
                        "lines": cleaned_lines,
                    }
                )

        if total_chars < 20 or not pages:
            raise PDFProcessingError(
                "No extractable text found in the PDF. Ensure this is a text-based official Budget Speech PDF rather than an un-OCRed scanned image."
            )

        return {
            "total_pages": total_pages,
            "pages": pages,
        }
    finally:
        doc.close()


def save_processed_artifact(
    speech_id: str,
    budget_year: str,
    source_pdf: str,
    total_pages: int,
    paragraphs: List[Dict[str, Any]],
) -> Path:
    """Persist structured extracted paragraphs to dataset/processed/<speech_id>.json."""
    Config.ensure_directories()
    out_path = Config.PROCESSED_DIR / f"{speech_id}.json"
    payload = {
        "speech_id": speech_id,
        "budget_year": budget_year,
        "source_pdf": source_pdf,
        "total_pages": total_pages,
        "paragraph_count": len(paragraphs),
        "paragraphs": paragraphs,
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path
