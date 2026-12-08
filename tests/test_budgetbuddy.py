"""Comprehensive automated test suite for BudgetBuddy."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import List

import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app


def _build_pdf_bytes(pages_lines: List[List[str]]) -> bytes:
    """Create a multi-page text-based PDF in memory using reportlab."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for page_lines in pages_lines:
        y = 750
        for line in page_lines:
            c.drawString(50, y, line)
            y -= 18
        c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path: Path):
    """Provide an isolated Flask test client with temporary SQLite & FAISS paths."""
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": tmp_path / "test_budgetbuddy.db",
            "RAW_PDFS_DIR": tmp_path / "raw_pdfs",
            "PROCESSED_DIR": tmp_path / "processed",
            "FAISS_INDEX_PATH": tmp_path / "embeddings" / "test.faiss",
            "FAISS_META_PATH": tmp_path / "embeddings" / "test_meta.json",
        }
    )
    with app.test_client() as test_client:
        yield test_client


def _upload_sample_pdf(client, year: str, filename: str, pages_lines: List[List[str]]):
    pdf_bytes = _build_pdf_bytes(pages_lines)
    return client.post(
        "/api/speeches/upload",
        data={
            "budget_year": year,
            "speech_title": f"Union Budget {year} Speech",
            "pdf_file": (io.BytesIO(pdf_bytes), filename),
        },
        content_type="multipart/form-data",
    )


def test_pages_render_and_empty_dashboard_counts(client):
    """All 7 pages render HTTP 200 and empty DB shows strictly zero counts."""
    for route in ["/", "/dashboard", "/chat", "/explorer", "/documents", "/history", "/about"]:
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} failed"

    dash = client.get("/api/dashboard").get_json()
    assert dash["uploaded_speeches"] == 0
    assert dash["indexed_paragraphs"] == 0
    assert dash["supported_topics"] == 0
    assert dash["questions_asked"] == 0
    assert len(dash["year_coverage"]) == 5


def test_invalid_and_corrupted_pdf_uploads(client):
    """Empty PDF, corrupted PDF bytes, and non-PDF extension are rejected cleanly."""
    # Empty 0-byte PDF
    r1 = client.post(
        "/api/speeches/upload",
        data={"budget_year": "2022-23", "pdf_file": (io.BytesIO(b""), "empty.pdf")},
        content_type="multipart/form-data",
    )
    assert r1.status_code == 400
    assert r1.get_json()["processing_status"] == "Failed"

    # Corrupted bytes with .pdf extension
    r2 = client.post(
        "/api/speeches/upload",
        data={"budget_year": "2022-23", "pdf_file": (io.BytesIO(b"not-a-real-pdf-header"), "bad.pdf")},
        content_type="multipart/form-data",
    )
    assert r2.status_code == 400
    assert "Invalid or corrupted PDF" in r2.get_json()["error"]

    # Wrong file extension
    r3 = client.post(
        "/api/speeches/upload",
        data={"budget_year": "2022-23", "pdf_file": (io.BytesIO(b"hello"), "notes.txt")},
        content_type="multipart/form-data",
    )
    assert r3.status_code == 400


def test_missing_paragraph_numbers_and_duplicate_upload(client):
    """Unnumbered PDFs are segmented safely and duplicate uploads are blocked."""
    unnumbered_pages = [
        [
            "Union Budget Overview",
            "",
            "The government has prioritized rural roads and clean drinking water infrastructure across all states.",
            "",
            "Special support for micro enterprises includes a credit guarantee outlay of Rs. 9,000 crore.",
        ]
    ]
    res = _upload_sample_pdf(client, "2022-23", "budget_2022_23.pdf", unnumbered_pages)
    assert res.status_code == 201
    payload = res.get_json()
    assert payload["extracted_paragraphs"] == 2

    explorer = client.get("/api/explorer/paragraphs?budget_year=2022-23").get_json()
    para_nums = [p["paragraph_number"] for p in explorer["paragraphs"]]
    assert para_nums == ["Unnumbered-1", "Unnumbered-2"]

    # Duplicate upload (same file content or same budget year)
    dup = _upload_sample_pdf(client, "2022-23", "budget_2022_23.pdf", unnumbered_pages)
    assert dup.status_code == 409
    assert dup.get_json()["duplicate"] is True


def test_full_five_year_qa_verification_citations_and_history(client):
    """Upload all 5 years and verify year-specific Q&A, multi-year Q&A, ambiguity, unsupported, and citations."""
    speeches = {
        "2022-23": [
            [
                "1. For 2022-23, capital expenditure is stepped up to Rs. 7.50 lakh crore to boost infrastructure.",
                "2. Agriculture startups will be financed through NABARD for farm produce value chains.",
            ]
        ],
        "2023-24": [
            [
                "10. For education, 157 new nursing colleges will be established in core locations.",
                "11. A National Digital Library for children and adolescents will be set up for quality books.",
            ]
        ],
        "2024-25": [
            [
                "18. The fiscal deficit target for 2024-25 is estimated at 4.9 per cent of GDP.",
                "19. Agriculture and allied sectors receive Rs. 1.52 lakh crore allocation this year.",
            ]
        ],
        "2025-26": [
            [
                "25. Railways capital outlay allocation in 2025-26 is Rs. 2,62,200 crore for track modernization.",
                "26. Under agriculture, the Prime Minister Dhan-Dhaanya Krishi Yojana covers 100 districts.",
            ],
            [
                "27. Railways safety fund additionally allocates Rs. 1,08,795 crore for Kavach signalling.",
            ],
        ],
        "2026-27": [
            [
                "31. In 2026-27, the fiscal deficit is targeted at 4.3 per cent of GDP continuing consolidation.",
                "32. Green hydrogen mission receives Rs. 19,744 crore for clean energy transition.",
            ]
        ],
    }

    for yr, pages in speeches.items():
        up = _upload_sample_pdf(client, yr, f"speech_{yr}.pdf", pages)
        assert up.status_code == 201, up.get_json()

    # 1. Year-specific allocation question (2025-26 Railways - also tests multiple figures in same year)
    q_rail = client.post("/api/chat", json={"question": "How much was allocated for railways in 2025-26?"}).get_json()
    assert "2,62,200" in q_rail["answer"]
    assert q_rail["budget_year"] == "2025-26"
    assert q_rail["status"] == "ambiguous"
    assert len(q_rail["sources"]) >= 2
    assert any(s["paragraph_number"] == "25" and s["page_number"] == 1 for s in q_rail["sources"])

    # 2. Fiscal deficit target in 2024-25
    q_fd = client.post("/api/chat", json={"question": "What was the fiscal deficit target in 2024-25?"}).get_json()
    assert "4.9 per cent" in q_fd["answer"]
    assert q_fd["sources"][0]["budget_year"] == "2024-25"
    assert q_fd["sources"][0]["paragraph_number"] == "18"

    # 3. Education in 2023-24
    q_edu = client.post("/api/chat", json={"question": "What did the government mention about education in 2023-24?"}).get_json()
    assert "157 new nursing colleges" in q_edu["answer"] or "Digital Library" in q_edu["answer"]
    assert q_edu["sources"][0]["budget_year"] == "2023-24"

    # 4. 2022-23 infrastructure & 2026-27 green hydrogen
    q_22 = client.post("/api/chat", json={"question": "What was the capital expenditure in 2022-23?"}).get_json()
    assert "7.50 lakh crore" in q_22["answer"]

    q_26 = client.post("/api/chat", json={"question": "What was mentioned about green hydrogen in 2026-27?"}).get_json()
    assert "19,744 crore" in q_26["answer"]

    # 5. Question without a specified year (Agriculture across years)
    q_agri = client.post("/api/chat", json={"question": "What were the major announcements regarding agriculture?"}).get_json()
    assert len(q_agri["sources"]) >= 1
    assert q_agri["budget_year"] == "All Years"

    # 6. Figure lookup ("In which paragraph was Rs. 1,08,795 crore mentioned?")
    q_para = client.post("/api/chat", json={"question": "In which paragraph was 1,08,795 crore mentioned?"}).get_json()
    assert "27" in q_para["answer"]
    assert q_para["sources"][0]["paragraph_number"] == "27"
    assert q_para["sources"][0]["page_number"] == 2

    # 7. Question with no supporting information
    q_none = client.post("/api/chat", json={"question": "What was the Mars rover mission budget for ISRO?"}).get_json()
    assert q_none["answer"] == "Not mentioned in the budget speeches."
    assert q_none["sources"] == []

    # 8. Unsupported out-of-range year
    q_old = client.post("/api/chat", json={"question": "What was the fiscal deficit in 2018-19?"}).get_json()
    assert "Not mentioned in the budget speeches." in q_old["answer"]

    # 9. Independent calculation disallowed
    q_calc = client.post("/api/chat", json={"question": "Calculate the sum of railways allocation in 2025-26."}).get_json()
    assert q_calc["status"] == "calculation_disallowed"

    # 10. Year filter conflict
    q_conflict = client.post(
        "/api/chat",
        json={"question": "What was the fiscal deficit in 2024-25?", "budget_year": "2023-24"},
    ).get_json()
    assert q_conflict["status"] == "year_conflict"

    # 11. PDF serving & Dashboard counts & History clear
    pdf_resp = client.get("/api/speeches/UB-2025_26/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"

    dash = client.get("/api/dashboard").get_json()
    assert dash["uploaded_speeches"] == 5
    assert dash["indexed_paragraphs"] == 11
    assert dash["questions_asked"] == 11

    hist = client.get("/api/history").get_json()
    assert len(hist["history"]) == 11

    cleared = client.delete("/api/history").get_json()
    assert cleared["deleted"] == 11
    assert client.get("/api/history").get_json()["history"] == []

    # 12. Speech deletion updates dashboard and FAISS index cleanly
    del_resp = client.delete("/api/speeches/UB-2022_23")
    assert del_resp.status_code == 200
    assert del_resp.get_json()["total_indexed_paragraphs"] == 9
    assert client.get("/api/dashboard").get_json()["uploaded_speeches"] == 4
