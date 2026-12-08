"""BudgetBuddy – Budget Speech Assistant Flask Application."""

from __future__ import annotations

import os

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

from pathlib import Path
from typing import Any, Dict, Optional

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from werkzeug.utils import secure_filename

from backend.answer_generator import generate_grounded_answer
from backend.database import DatabaseManager, normalize_budget_year
from backend.dataset_loader import (
    download_and_ingest_entry,
    export_populated_dataset_csv,
    load_dataset_manifest,
    sync_all_from_manifest,
)
from backend.paragraph_extractor import extract_paragraphs_from_pages
from backend.pdf_processor import (
    PDFProcessingError,
    compute_file_sha256,
    extract_pdf_pages,
    save_processed_artifact,
)
from backend.search_engine import SemanticSearchEngine
from backend.verification import (
    detect_budget_year_in_question,
    is_greeting,
    verify_retrieval_evidence,
)
from config import Config


def create_app(test_config: Optional[Dict[str, Any]] = None) -> Flask:
    """Application factory for BudgetBuddy."""
    Config.ensure_directories()

    app = Flask(
        __name__,
        template_folder=str(Config.BASE_DIR / "frontend" / "templates"),
        static_folder=str(Config.BASE_DIR / "frontend" / "static"),
    )
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    db_path = Path(app.config["DATABASE_PATH"])
    raw_pdfs_dir = Path(app.config.get("RAW_PDFS_DIR", Config.RAW_PDFS_DIR))
    processed_dir = Path(app.config.get("PROCESSED_DIR", Config.PROCESSED_DIR))
    faiss_index_path = Path(app.config.get("FAISS_INDEX_PATH", Config.FAISS_INDEX_PATH))
    faiss_meta_path = Path(app.config.get("FAISS_META_PATH", Config.FAISS_META_PATH))

    for d in (db_path.parent, raw_pdfs_dir, processed_dir, faiss_index_path.parent):
        d.mkdir(parents=True, exist_ok=True)

    db = DatabaseManager(db_path=db_path)
    search_engine = SemanticSearchEngine(
        index_path=faiss_index_path,
        meta_path=faiss_meta_path,
        model_name=app.config.get("EMBEDDING_MODEL", Config.EMBEDDING_MODEL),
    )

    app.extensions["db"] = db
    app.extensions["search_engine"] = search_engine

    # ------------------------------------------------------------------
    # Frontend Page Routes
    # ------------------------------------------------------------------
    @app.route("/")
    def index_page():
        return render_template("index.html", active_page="home")

    @app.route("/dashboard")
    def dashboard_page():
        return render_template("dashboard.html", active_page="dashboard")

    @app.route("/chat")
    def chat_page():
        return render_template("chat.html", active_page="chat", supported_years=Config.SUPPORTED_YEARS)

    @app.route("/explorer")
    def explorer_page():
        return render_template("explorer.html", active_page="explorer", supported_years=Config.SUPPORTED_YEARS)

    @app.route("/documents")
    def documents_page():
        return render_template(
            "documents.html",
            active_page="documents",
            supported_years=Config.SUPPORTED_YEARS,
            official_refs=Config.OFFICIAL_BUDGET_REFS,
        )

    @app.route("/history")
    def history_page():
        return render_template("history.html", active_page="history")

    @app.route("/about")
    def about_page():
        return render_template("about.html", active_page="about")

    # ------------------------------------------------------------------
    # REST API Routes
    # ------------------------------------------------------------------
    @app.route("/api/health", methods=["GET"])
    def api_health():
        stats = db.get_dashboard_stats()
        return jsonify(
            {
                "status": "ok",
                "uploaded_speeches": stats["uploaded_speeches"],
                "indexed_paragraphs": stats["indexed_paragraphs"],
            }
        )

    @app.route("/api/dashboard", methods=["GET"])
    def api_dashboard():
        stats = db.get_dashboard_stats()
        return jsonify(stats)

    @app.route("/api/speeches", methods=["GET"])
    def api_list_speeches():
        speeches = db.list_speeches()
        return jsonify(
            {
                "speeches": speeches,
                "supported_years": Config.SUPPORTED_YEARS,
                "official_refs": Config.OFFICIAL_BUDGET_REFS,
                "dataset_manifest": load_dataset_manifest(),
            }
        )

    @app.route("/api/speeches/sync-dataset", methods=["POST"])
    def api_sync_dataset():
        try:
            summary = sync_all_from_manifest(
                db=db,
                search_engine=search_engine,
                raw_pdfs_dir=raw_pdfs_dir,
                processed_dir=processed_dir,
            )
            return jsonify(
                {
                    "message": "Official budget speeches synced from dataset template.",
                    **summary,
                }
            )
        except Exception as exc:
            return jsonify({"error": f"Failed to sync dataset PDFs: {exc}"}), 500

    @app.route("/api/speeches/fetch/<raw_year>", methods=["POST"])
    def api_fetch_single_dataset(raw_year: str):
        budget_year = normalize_budget_year(raw_year)
        if not budget_year:
            return jsonify({"error": f"Unsupported budget year '{raw_year}'."}), 400
        manifest = {e["budget_year"]: e for e in load_dataset_manifest()}
        entry = manifest.get(budget_year)
        if not entry:
            return jsonify({"error": f"No dataset entry found for {budget_year}."}), 404
        try:
            res = download_and_ingest_entry(
                entry=entry,
                db=db,
                raw_pdfs_dir=raw_pdfs_dir,
                processed_dir=processed_dir,
                search_engine=search_engine,
                rebuild_index=True,
            )
            return jsonify({"message": f"Processed official PDF for {budget_year}.", "result": res})
        except Exception as exc:
            return jsonify({"error": f"Failed to fetch {budget_year}: {exc}"}), 400

    @app.route("/api/dataset/export.csv", methods=["GET"])
    def api_export_dataset_csv():
        csv_data = export_populated_dataset_csv(db)
        return Response(
            csv_data,
            mimetype="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=budgetbuddy_dataset_populated.csv"
            },
        )

    @app.route("/api/speeches/upload", methods=["POST"])
    def api_upload_speech():
        if "pdf_file" not in request.files:
            return jsonify({"error": "No PDF file provided in request."}), 400

        file_storage = request.files["pdf_file"]
        if not file_storage or not file_storage.filename:
            return jsonify({"error": "Please select a PDF file to upload."}), 400

        raw_year = request.form.get("budget_year", "").strip()
        budget_year = normalize_budget_year(raw_year)
        if not budget_year:
            return jsonify(
                {
                    "error": (
                        f"Unsupported budget year '{raw_year}'. "
                        f"Supported years: {', '.join(Config.SUPPORTED_YEARS)}."
                    )
                }
            ), 400

        filename = secure_filename(file_storage.filename)
        if not filename.lower().endswith(".pdf"):
            return jsonify({"error": "Only .pdf files are supported."}), 400

        speech_title = (
            request.form.get("speech_title", "").strip()
            or Config.OFFICIAL_BUDGET_REFS[budget_year]["default_title"]
        )
        speech_id = Config.OFFICIAL_BUDGET_REFS[budget_year]["speech_id"]

        # Save to temporary staging path first to compute SHA-256 and validate duplicates
        temp_path = raw_pdfs_dir / f"__tmp_{speech_id}_{filename}"
        file_storage.save(str(temp_path))

        try:
            file_hash = compute_file_sha256(temp_path)
            dup = db.find_duplicate_speech(budget_year, filename, file_hash=file_hash)
            if dup and dup["speech"].get("processing_status") == "Processed":
                temp_path.unlink(missing_ok=True)
                reason_map = {
                    "identical_file": (
                        f"Duplicate upload rejected: an identical PDF file has already been processed "
                        f"for Budget {dup['speech']['budget_year']} ({dup['speech']['source_pdf']})."
                    ),
                    "budget_year_exists": (
                        f"Duplicate upload rejected: Budget {budget_year} already has a processed speech "
                        f"({dup['speech']['source_pdf']}). Delete the existing document first to replace it."
                    ),
                    "filename_exists": (
                        f"Duplicate upload rejected: a PDF named '{filename}' is already uploaded "
                        f"for Budget {dup['speech']['budget_year']}."
                    ),
                }
                return jsonify(
                    {
                        "error": reason_map.get(dup["reason"], "Duplicate document detected."),
                        "duplicate": True,
                    }
                ), 409

            final_pdf_path = raw_pdfs_dir / filename
            if final_pdf_path.exists():
                final_pdf_path.unlink()
            temp_path.replace(final_pdf_path)

            db.upsert_speech(
                speech_id=speech_id,
                budget_year=budget_year,
                speech_title=speech_title,
                source_pdf=filename,
                processing_status="Processing",
                file_hash=file_hash,
                total_pages=0,
            )

            extracted = extract_pdf_pages(final_pdf_path)
            paragraphs = extract_paragraphs_from_pages(extracted["pages"])
            if not paragraphs:
                raise PDFProcessingError(
                    "Could not extract any readable paragraphs from the uploaded PDF."
                )

            db.insert_paragraphs(speech_id, paragraphs)

            # Save processed JSON snapshot
            processed_out = processed_dir / f"{speech_id}.json"
            if processed_dir == Config.PROCESSED_DIR:
                save_processed_artifact(
                    speech_id=speech_id,
                    budget_year=budget_year,
                    source_pdf=filename,
                    total_pages=extracted["total_pages"],
                    paragraphs=paragraphs,
                )
            else:
                import json

                processed_out.write_text(
                    json.dumps(
                        {
                            "speech_id": speech_id,
                            "budget_year": budget_year,
                            "source_pdf": filename,
                            "total_pages": extracted["total_pages"],
                            "paragraphs": paragraphs,
                        },
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

            db.update_speech_status(
                speech_id=speech_id,
                processing_status="Processed",
                total_pages=extracted["total_pages"],
            )
            indexed_total = search_engine.rebuild_index(db)

            speech_record = db.get_speech(speech_id)
            return jsonify(
                {
                    "message": f"Successfully processed {filename} for Union Budget {budget_year}.",
                    "speech": speech_record,
                    "extracted_paragraphs": len(paragraphs),
                    "total_indexed_paragraphs": indexed_total,
                }
            ), 201

        except PDFProcessingError as exc:
            temp_path.unlink(missing_ok=True)
            final_pdf = raw_pdfs_dir / filename
            try:
                final_pdf.unlink(missing_ok=True)
            except OSError:
                pass
            db.upsert_speech(
                speech_id=speech_id,
                budget_year=budget_year,
                speech_title=speech_title,
                source_pdf=filename,
                processing_status="Failed",
                file_hash=None,
                total_pages=0,
            )
            return jsonify({"error": str(exc), "processing_status": "Failed"}), 400
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            return jsonify({"error": f"Unexpected processing error: {exc}"}), 500

    @app.route("/api/speeches/<speech_id>", methods=["DELETE"])
    def api_delete_speech(speech_id: str):
        deleted = db.delete_speech(speech_id)
        if not deleted:
            return jsonify({"error": "Speech not found."}), 404

        pdf_file = raw_pdfs_dir / deleted["source_pdf"]
        if pdf_file.exists():
            pdf_file.unlink()
        processed_file = processed_dir / f"{speech_id}.json"
        if processed_file.exists():
            processed_file.unlink()

        indexed_total = search_engine.rebuild_index(db)
        return jsonify(
            {
                "message": f"Deleted {deleted['source_pdf']} ({deleted['budget_year']}).",
                "total_indexed_paragraphs": indexed_total,
            }
        )

    @app.route("/api/speeches/<speech_id>/pdf", methods=["GET"])
    def api_serve_pdf(speech_id: str):
        speech = db.get_speech(speech_id)
        if not speech:
            return jsonify({"error": "Speech not found."}), 404
        pdf_path = raw_pdfs_dir / speech["source_pdf"]
        if not pdf_path.exists():
            return jsonify({"error": "Source PDF file not found on disk."}), 404
        return send_from_directory(str(raw_pdfs_dir), speech["source_pdf"], as_attachment=False)

    @app.route("/api/chat", methods=["POST"])
    def api_chat():
        data = request.get_json(silent=True) or {}
        question = (data.get("question") or "").strip()
        if not question:
            return jsonify({"error": "Please enter a question."}), 400

        raw_selected_year = (data.get("budget_year") or "").strip()
        selected_year = None
        if raw_selected_year and raw_selected_year.lower() not in {"all", "all years"}:
            selected_year = normalize_budget_year(raw_selected_year)
            if not selected_year:
                return jsonify({"error": f"Invalid budget year filter: {raw_selected_year}"}), 400

        detected_year, unsupported_year = detect_budget_year_in_question(question)
        effective_search_year = selected_year or detected_year

        speeches = [s for s in db.list_speeches() if s["processing_status"] == "Processed"]
        uploaded_years = [s["budget_year"] for s in speeches]

        candidates = []
        if (
            uploaded_years
            and not is_greeting(question)
            and not (unsupported_year and not detected_year and not selected_year)
            and not (selected_year and detected_year and selected_year != detected_year)
        ):
            if not effective_search_year or effective_search_year in uploaded_years:
                candidates = search_engine.search(
                    query=question,
                    db=db,
                    budget_year=effective_search_year,
                    top_k=app.config.get("TOP_K_RETRIEVAL", Config.TOP_K_RETRIEVAL),
                )

        verification = verify_retrieval_evidence(
            question=question,
            selected_year=selected_year,
            detected_year=detected_year,
            unsupported_year=unsupported_year,
            candidates=candidates,
            uploaded_years=uploaded_years,
        )

        result = generate_grounded_answer(question, verification)
        query_id = db.save_query(
            user_question=question,
            answer=result["answer"],
            budget_year=result["budget_year"],
            sources=result["sources"],
        )

        return jsonify(
            {
                "query_id": query_id,
                "question": question,
                "answer": result["answer"],
                "status": result["status"],
                "budget_year": result["budget_year"],
                "sources": result["sources"],
            }
        )

    @app.route("/api/explorer/paragraphs", methods=["GET"])
    def api_explorer_paragraphs():
        raw_year = request.args.get("budget_year", "").strip()
        budget_year = None
        if raw_year and raw_year.lower() not in {"all", "all years"}:
            budget_year = normalize_budget_year(raw_year)

        topic = request.args.get("topic", "").strip() or None
        search_text = request.args.get("q", "").strip() or None
        limit = min(max(int(request.args.get("limit", 50)), 1), 200)
        offset = max(int(request.args.get("offset", 0)), 0)

        results = db.query_paragraphs(
            budget_year=budget_year,
            topic=topic,
            search_text=search_text,
            limit=limit,
            offset=offset,
        )
        topics = db.get_topics_summary(budget_year=budget_year)
        speeches = [s for s in db.list_speeches() if s["processing_status"] == "Processed"]

        return jsonify(
            {
                "total": results["total"],
                "paragraphs": results["items"],
                "topics": topics,
                "available_years": [s["budget_year"] for s in speeches],
            }
        )

    @app.route("/api/history", methods=["GET"])
    def api_list_history():
        limit = min(max(int(request.args.get("limit", 100)), 1), 500)
        items = db.list_history(limit=limit)
        return jsonify({"history": items})

    @app.route("/api/history/<int:query_id>", methods=["DELETE"])
    def api_delete_history_item(query_id: int):
        deleted = db.delete_history_item(query_id)
        if not deleted:
            return jsonify({"error": "History item not found."}), 404
        return jsonify({"message": "History entry deleted."})

    @app.route("/api/history", methods=["DELETE"])
    def api_clear_history():
        count = db.clear_history()
        return jsonify({"message": f"Cleared {count} history record(s).", "deleted": count})

    return app


app = create_app()

if __name__ == "__main__":
    app.run(
        host=Config.HOST,
        port=Config.PORT,
        debug=Config.DEBUG,
    )
