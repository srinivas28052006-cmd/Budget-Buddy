"""Dataset manifest loader and CSV export for BudgetBuddy."""

from __future__ import annotations

import csv
import io
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.database import DatabaseManager, normalize_budget_year
from backend.paragraph_extractor import extract_financial_figures, extract_paragraphs_from_pages
from backend.pdf_processor import (
    PDFProcessingError,
    compute_file_sha256,
    extract_pdf_pages,
    save_processed_artifact,
)
from backend.search_engine import SemanticSearchEngine
from config import Config


def find_dataset_template_csv() -> Optional[Path]:
    """Locate budgetbuddy_dataset_template.csv in project or parent workspace."""
    candidates = [
        Config.BASE_DIR / "budgetbuddy_dataset_template.csv",
        Config.DATASET_DIR / "budgetbuddy_dataset_template.csv",
        Config.BASE_DIR.parent / "budgetbuddy_dataset_template.csv",
    ]
    for path in candidates:
        if path.exists() and path.is_file():
            return path
    return None


def load_dataset_manifest(csv_path: Optional[Path] = None) -> List[Dict[str, str]]:
    """Read official speech entries from budgetbuddy_dataset_template.csv."""
    target = csv_path or find_dataset_template_csv()
    if not target:
        return [
            {
                "speech_id": ref["speech_id"],
                "budget_year": yr,
                "source_pdf": ref["expected_filename"],
                "source_url": ref["source_url"],
                "extraction_status": "Pending PDF extraction",
            }
            for yr, ref in Config.OFFICIAL_BUDGET_REFS.items()
        ]

    entries: List[Dict[str, str]] = []
    with open(target, mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            yr = normalize_budget_year(row.get("budget_year", ""))
            if not yr:
                continue
            entries.append(
                {
                    "speech_id": (row.get("speech_id") or Config.OFFICIAL_BUDGET_REFS[yr]["speech_id"]).strip(),
                    "budget_year": yr,
                    "source_pdf": (row.get("source_pdf") or Config.OFFICIAL_BUDGET_REFS[yr]["expected_filename"]).strip(),
                    "source_url": (row.get("source_url") or Config.OFFICIAL_BUDGET_REFS[yr]["source_url"]).strip(),
                    "extraction_status": (row.get("extraction_status") or "Pending PDF extraction").strip(),
                }
            )
    return entries


def download_and_ingest_entry(
    entry: Dict[str, str],
    db: DatabaseManager,
    raw_pdfs_dir: Path,
    processed_dir: Path,
    search_engine: Optional[SemanticSearchEngine] = None,
    rebuild_index: bool = True,
) -> Dict[str, Any]:
    """Download an official Budget Speech PDF from its dataset URL and process it."""
    budget_year = entry["budget_year"]
    speech_id = entry["speech_id"]
    filename = entry["source_pdf"]
    source_url = entry["source_url"]
    speech_title = Config.OFFICIAL_BUDGET_REFS.get(budget_year, {}).get(
        "default_title", f"Union Budget {budget_year} Speech"
    )

    existing = db.get_speech_by_year(budget_year)
    if existing and existing.get("processing_status") == "Processed":
        return {
            "budget_year": budget_year,
            "speech_id": speech_id,
            "source_pdf": existing["source_pdf"],
            "status": "skipped_existing",
            "paragraph_count": existing.get("paragraph_count", 0),
        }

    raw_pdfs_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = raw_pdfs_dir / filename

    req = urllib.request.Request(
        source_url,
        headers={"User-Agent": "Mozilla/5.0 (BudgetBuddy/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        pdf_bytes = resp.read()

    if not pdf_bytes.startswith(b"%PDF"):
        raise PDFProcessingError(f"Downloaded content from {source_url} is not a valid PDF document.")

    pdf_path.write_bytes(pdf_bytes)
    file_hash = compute_file_sha256(pdf_path)

    db.upsert_speech(
        speech_id=speech_id,
        budget_year=budget_year,
        speech_title=speech_title,
        source_pdf=filename,
        processing_status="Processing",
        file_hash=file_hash,
        total_pages=0,
    )

    try:
        extracted = extract_pdf_pages(pdf_path)
        paragraphs = extract_paragraphs_from_pages(extracted["pages"])
        if not paragraphs:
            raise PDFProcessingError(f"No readable paragraphs extracted from {filename}.")

        db.insert_paragraphs(speech_id, paragraphs)
        if processed_dir == Config.PROCESSED_DIR:
            save_processed_artifact(
                speech_id=speech_id,
                budget_year=budget_year,
                source_pdf=filename,
                total_pages=extracted["total_pages"],
                paragraphs=paragraphs,
            )

        db.update_speech_status(
            speech_id=speech_id,
            processing_status="Processed",
            total_pages=extracted["total_pages"],
        )
        if rebuild_index and search_engine is not None:
            search_engine.rebuild_index(db)

        return {
            "budget_year": budget_year,
            "speech_id": speech_id,
            "source_pdf": filename,
            "status": "processed",
            "total_pages": extracted["total_pages"],
            "paragraph_count": len(paragraphs),
        }
    except Exception:
        db.upsert_speech(
            speech_id=speech_id,
            budget_year=budget_year,
            speech_title=speech_title,
            source_pdf=filename,
            processing_status="Failed",
            file_hash=None,
            total_pages=0,
        )
        raise


def sync_all_from_manifest(
    db: DatabaseManager,
    search_engine: SemanticSearchEngine,
    raw_pdfs_dir: Path,
    processed_dir: Path,
) -> Dict[str, Any]:
    """Download and process all pending official speeches listed in budgetbuddy_dataset_template.csv."""
    entries = load_dataset_manifest()
    results = []
    any_new = False

    for entry in entries:
        res = download_and_ingest_entry(
            entry=entry,
            db=db,
            raw_pdfs_dir=raw_pdfs_dir,
            processed_dir=processed_dir,
            search_engine=None,
            rebuild_index=False,
        )
        if res["status"] == "processed":
            any_new = True
        results.append(res)

    total_indexed = search_engine.rebuild_index(db) if any_new else db.get_dashboard_stats()["indexed_paragraphs"]
    return {
        "results": results,
        "total_indexed_paragraphs": total_indexed,
    }


def export_populated_dataset_csv(db: DatabaseManager) -> str:
    """Export all indexed paragraphs in the exact schema of budgetbuddy_dataset_template.csv."""
    manifest_by_year = {e["budget_year"]: e for e in load_dataset_manifest()}
    paragraphs = db.get_all_paragraphs()

    buf = io.StringIO()
    fieldnames = [
        "speech_id",
        "budget_year",
        "paragraph_number",
        "topic",
        "paragraph_text",
        "exact_figures",
        "page_number",
        "source_pdf",
        "source_url",
        "extraction_status",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()

    for p in paragraphs:
        yr = p["budget_year"]
        ref_url = manifest_by_year.get(yr, {}).get(
            "source_url", Config.OFFICIAL_BUDGET_REFS.get(yr, {}).get("source_url", "")
        )
        figs = "; ".join(extract_financial_figures(p["paragraph_text"]))
        writer.writerow(
            {
                "speech_id": p["speech_id"],
                "budget_year": yr,
                "paragraph_number": p["paragraph_number"],
                "topic": p["topic"],
                "paragraph_text": p["paragraph_text"],
                "exact_figures": figs,
                "page_number": p["page_number"],
                "source_pdf": p["source_pdf"],
                "source_url": ref_url,
                "extraction_status": "Processed",
            }
        )

    return buf.getvalue()
