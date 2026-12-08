"""SQLite database management for BudgetBuddy."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from config import Config


def normalize_budget_year(year_str: Optional[str]) -> Optional[str]:
    """Normalize year strings like '2025–26', '2025-2026', '2025/26' to '2025-26'."""
    if not year_str:
        return None
    cleaned = year_str.strip().replace("\u2013", "-").replace("\u2014", "-").replace("/", "-")
    if len(cleaned) == 9 and cleaned[4] == "-" and cleaned[:2] == cleaned[5:7]:
        # e.g. 2025-2026 -> 2025-26
        cleaned = f"{cleaned[:4]}-{cleaned[7:]}"
    if cleaned in Config.SUPPORTED_YEARS:
        return cleaned
    return None


class DatabaseManager:
    """Encapsulates all SQLite persistence operations for BudgetBuddy."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else Config.DATABASE_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        """Return a configured SQLite connection with foreign keys enabled."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self) -> None:
        """Create required database tables and indexes if they do not exist."""
        with self.get_connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS budget_speeches (
                    speech_id TEXT PRIMARY KEY,
                    budget_year TEXT NOT NULL UNIQUE,
                    speech_title TEXT NOT NULL,
                    source_pdf TEXT NOT NULL,
                    upload_date TEXT NOT NULL,
                    processing_status TEXT NOT NULL,
                    file_hash TEXT,
                    total_pages INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS budget_paragraphs (
                    paragraph_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    speech_id TEXT NOT NULL,
                    paragraph_number TEXT NOT NULL,
                    page_number INTEGER NOT NULL,
                    paragraph_text TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    embedding_id INTEGER,
                    FOREIGN KEY (speech_id) REFERENCES budget_speeches(speech_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS query_history (
                    query_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    budget_year TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS answer_sources (
                    source_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query_id INTEGER NOT NULL,
                    paragraph_id INTEGER NOT NULL,
                    quoted_text TEXT NOT NULL,
                    FOREIGN KEY (query_id) REFERENCES query_history(query_id) ON DELETE CASCADE,
                    FOREIGN KEY (paragraph_id) REFERENCES budget_paragraphs(paragraph_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_paragraphs_speech_id
                    ON budget_paragraphs(speech_id);
                CREATE INDEX IF NOT EXISTS idx_paragraphs_topic
                    ON budget_paragraphs(topic);
                CREATE INDEX IF NOT EXISTS idx_paragraphs_embedding_id
                    ON budget_paragraphs(embedding_id);
                CREATE INDEX IF NOT EXISTS idx_sources_query_id
                    ON answer_sources(query_id);
                """
            )

    # ------------------------------------------------------------------
    # Speech operations
    # ------------------------------------------------------------------
    def find_duplicate_speech(
        self,
        budget_year: str,
        source_pdf: str,
        file_hash: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Detect if a PDF is already uploaded by hash, budget year, or filename."""
        with self.get_connection() as conn:
            if file_hash:
                row = conn.execute(
                    "SELECT * FROM budget_speeches WHERE file_hash = ?",
                    (file_hash,),
                ).fetchone()
                if row:
                    return {"reason": "identical_file", "speech": dict(row)}

            row = conn.execute(
                "SELECT * FROM budget_speeches WHERE budget_year = ?",
                (budget_year,),
            ).fetchone()
            if row:
                return {"reason": "budget_year_exists", "speech": dict(row)}

            row = conn.execute(
                "SELECT * FROM budget_speeches WHERE LOWER(source_pdf) = LOWER(?)",
                (source_pdf,),
            ).fetchone()
            if row:
                return {"reason": "filename_exists", "speech": dict(row)}

        return None

    def upsert_speech(
        self,
        speech_id: str,
        budget_year: str,
        speech_title: str,
        source_pdf: str,
        processing_status: str,
        file_hash: Optional[str] = None,
        total_pages: int = 0,
    ) -> Dict[str, Any]:
        """Insert a budget speech record."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO budget_speeches (
                    speech_id, budget_year, speech_title, source_pdf,
                    upload_date, processing_status, file_hash, total_pages
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(speech_id) DO UPDATE SET
                    budget_year = excluded.budget_year,
                    speech_title = excluded.speech_title,
                    source_pdf = excluded.source_pdf,
                    upload_date = excluded.upload_date,
                    processing_status = excluded.processing_status,
                    file_hash = excluded.file_hash,
                    total_pages = excluded.total_pages
                """,
                (
                    speech_id,
                    budget_year,
                    speech_title,
                    source_pdf,
                    now_iso,
                    processing_status,
                    file_hash,
                    total_pages,
                ),
            )
            row = conn.execute(
                "SELECT * FROM budget_speeches WHERE speech_id = ?",
                (speech_id,),
            ).fetchone()
            return dict(row)

    def update_speech_status(
        self,
        speech_id: str,
        processing_status: str,
        total_pages: Optional[int] = None,
    ) -> None:
        """Update the processing status (and optionally page count) for a speech."""
        with self.get_connection() as conn:
            if total_pages is not None:
                conn.execute(
                    """
                    UPDATE budget_speeches
                    SET processing_status = ?, total_pages = ?
                    WHERE speech_id = ?
                    """,
                    (processing_status, total_pages, speech_id),
                )
            else:
                conn.execute(
                    "UPDATE budget_speeches SET processing_status = ? WHERE speech_id = ?",
                    (processing_status, speech_id),
                )

    def get_speech(self, speech_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a single speech record by speech_id."""
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT s.*, COUNT(p.paragraph_id) AS paragraph_count
                FROM budget_speeches s
                LEFT JOIN budget_paragraphs p ON s.speech_id = p.speech_id
                WHERE s.speech_id = ?
                GROUP BY s.speech_id
                """,
                (speech_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_speech_by_year(self, budget_year: str) -> Optional[Dict[str, Any]]:
        """Fetch a speech record by normalized budget_year."""
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT s.*, COUNT(p.paragraph_id) AS paragraph_count
                FROM budget_speeches s
                LEFT JOIN budget_paragraphs p ON s.speech_id = p.speech_id
                WHERE s.budget_year = ?
                GROUP BY s.speech_id
                """,
                (budget_year,),
            ).fetchone()
            return dict(row) if row else None

    def list_speeches(self) -> List[Dict[str, Any]]:
        """Return all uploaded budget speeches ordered by budget year."""
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*, COUNT(p.paragraph_id) AS paragraph_count
                FROM budget_speeches s
                LEFT JOIN budget_paragraphs p ON s.speech_id = p.speech_id
                GROUP BY s.speech_id
                ORDER BY s.budget_year ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_speech(self, speech_id: str) -> Optional[Dict[str, Any]]:
        """Delete a speech and cascade-delete its paragraphs."""
        existing = self.get_speech(speech_id)
        if not existing:
            return None
        with self.get_connection() as conn:
            conn.execute("DELETE FROM budget_speeches WHERE speech_id = ?", (speech_id,))
        return existing

    # ------------------------------------------------------------------
    # Paragraph operations
    # ------------------------------------------------------------------
    def insert_paragraphs(self, speech_id: str, paragraphs: List[Dict[str, Any]]) -> List[int]:
        """Insert extracted paragraphs for a speech and return inserted paragraph_ids."""
        inserted_ids: List[int] = []
        with self.get_connection() as conn:
            conn.execute("DELETE FROM budget_paragraphs WHERE speech_id = ?", (speech_id,))
            cursor = conn.cursor()
            for p in paragraphs:
                cursor.execute(
                    """
                    INSERT INTO budget_paragraphs (
                        speech_id, paragraph_number, page_number,
                        paragraph_text, topic, embedding_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        speech_id,
                        str(p["paragraph_number"]),
                        int(p["page_number"]),
                        p["paragraph_text"],
                        p["topic"],
                        p.get("embedding_id"),
                    ),
                )
                inserted_ids.append(cursor.lastrowid)
        return inserted_ids

    def update_embedding_ids(self, id_pairs: Iterable[tuple[int, int]]) -> None:
        """Update embedding_id for paragraphs (embedding_id, paragraph_id)."""
        with self.get_connection() as conn:
            conn.executemany(
                "UPDATE budget_paragraphs SET embedding_id = ? WHERE paragraph_id = ?",
                list(id_pairs),
            )

    def get_all_paragraphs(self) -> List[Dict[str, Any]]:
        """Fetch all paragraphs joined with speech metadata, ordered deterministically."""
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.paragraph_id, p.speech_id, p.paragraph_number,
                    p.page_number, p.paragraph_text, p.topic, p.embedding_id,
                    s.budget_year, s.speech_title, s.source_pdf
                FROM budget_paragraphs p
                JOIN budget_speeches s ON p.speech_id = s.speech_id
                WHERE s.processing_status = 'Processed'
                ORDER BY s.budget_year ASC, p.paragraph_id ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_paragraphs_by_ids(self, paragraph_ids: List[int]) -> List[Dict[str, Any]]:
        """Fetch paragraphs by their primary keys, preserving speech metadata."""
        if not paragraph_ids:
            return []
        placeholders = ",".join("?" for _ in paragraph_ids)
        with self.get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    p.paragraph_id, p.speech_id, p.paragraph_number,
                    p.page_number, p.paragraph_text, p.topic, p.embedding_id,
                    s.budget_year, s.speech_title, s.source_pdf
                FROM budget_paragraphs p
                JOIN budget_speeches s ON p.speech_id = s.speech_id
                WHERE p.paragraph_id IN ({placeholders})
                """,
                paragraph_ids,
            ).fetchall()
            by_id = {row["paragraph_id"]: dict(row) for row in rows}
            return [by_id[pid] for pid in paragraph_ids if pid in by_id]

    def query_paragraphs(
        self,
        budget_year: Optional[str] = None,
        topic: Optional[str] = None,
        search_text: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Browse and filter paragraphs for Budget Explorer."""
        clauses = ["s.processing_status = 'Processed'"]
        params: List[Any] = []

        if budget_year:
            clauses.append("s.budget_year = ?")
            params.append(budget_year)
        if topic and topic != "All":
            clauses.append("p.topic = ?")
            params.append(topic)
        if search_text:
            clauses.append("(LOWER(p.paragraph_text) LIKE ? OR LOWER(p.paragraph_number) LIKE ?)")
            like_term = f"%{search_text.strip().lower()}%"
            params.extend([like_term, like_term])

        where_sql = " AND ".join(clauses)
        with self.get_connection() as conn:
            total_row = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM budget_paragraphs p
                JOIN budget_speeches s ON p.speech_id = s.speech_id
                WHERE {where_sql}
                """,
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            rows = conn.execute(
                f"""
                SELECT
                    p.paragraph_id, p.speech_id, p.paragraph_number,
                    p.page_number, p.paragraph_text, p.topic, p.embedding_id,
                    s.budget_year, s.speech_title, s.source_pdf
                FROM budget_paragraphs p
                JOIN budget_speeches s ON p.speech_id = s.speech_id
                WHERE {where_sql}
                ORDER BY s.budget_year ASC, p.page_number ASC, p.paragraph_id ASC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        return {"total": total, "items": [dict(r) for r in rows]}

    def get_topics_summary(self, budget_year: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return distinct topics and paragraph counts from indexed speeches."""
        clauses = ["s.processing_status = 'Processed'"]
        params: List[Any] = []
        if budget_year:
            clauses.append("s.budget_year = ?")
            params.append(budget_year)
        where_sql = " AND ".join(clauses)
        with self.get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT p.topic, COUNT(*) AS count
                FROM budget_paragraphs p
                JOIN budget_speeches s ON p.speech_id = s.speech_id
                WHERE {where_sql}
                GROUP BY p.topic
                ORDER BY count DESC, p.topic ASC
                """,
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Query history & answer sources
    # ------------------------------------------------------------------
    def save_query(
        self,
        user_question: str,
        answer: str,
        budget_year: Optional[str],
        sources: List[Dict[str, Any]],
    ) -> int:
        """Persist a question, answer, and its cited source paragraphs."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO query_history (user_question, answer, budget_year, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_question, answer, budget_year or "All Years", now_iso),
            )
            query_id = cur.lastrowid

            for src in sources:
                paragraph_id = src.get("paragraph_id")
                quoted_text = src.get("quoted_text") or src.get("paragraph_text", "")
                if paragraph_id is not None and quoted_text:
                    cur.execute(
                        """
                        INSERT INTO answer_sources (query_id, paragraph_id, quoted_text)
                        VALUES (?, ?, ?)
                        """,
                        (query_id, int(paragraph_id), quoted_text),
                    )
        return int(query_id)

    def list_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return saved Q&A history with cited paragraph details."""
        with self.get_connection() as conn:
            queries = conn.execute(
                """
                SELECT query_id, user_question, answer, budget_year, created_at
                FROM query_history
                ORDER BY query_id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

            results: List[Dict[str, Any]] = []
            for q in queries:
                q_dict = dict(q)
                src_rows = conn.execute(
                    """
                    SELECT
                        a.source_id, a.paragraph_id, a.quoted_text,
                        p.paragraph_number, p.page_number, p.topic,
                        s.budget_year, s.source_pdf, s.speech_id
                    FROM answer_sources a
                    JOIN budget_paragraphs p ON a.paragraph_id = p.paragraph_id
                    JOIN budget_speeches s ON p.speech_id = s.speech_id
                    WHERE a.query_id = ?
                    ORDER BY a.source_id ASC
                    """,
                    (q_dict["query_id"],),
                ).fetchall()
                q_dict["sources"] = [dict(s) for s in src_rows]
                results.append(q_dict)
            return results

    def delete_history_item(self, query_id: int) -> bool:
        """Delete a single query from history."""
        with self.get_connection() as conn:
            cur = conn.execute("DELETE FROM query_history WHERE query_id = ?", (query_id,))
            return cur.rowcount > 0

    def clear_history(self) -> int:
        """Clear all chat history records."""
        with self.get_connection() as conn:
            cur = conn.execute("DELETE FROM query_history")
            return cur.rowcount

    # ------------------------------------------------------------------
    # Dashboard statistics (strictly from real database records)
    # ------------------------------------------------------------------
    def get_dashboard_stats(self) -> Dict[str, Any]:
        """Compute dashboard counts exclusively from actual SQLite records."""
        with self.get_connection() as conn:
            speeches_count = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM budget_speeches WHERE processing_status = 'Processed'"
                ).fetchone()["c"]
            )
            total_uploaded_records = int(
                conn.execute("SELECT COUNT(*) AS c FROM budget_speeches").fetchone()["c"]
            )
            paragraphs_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM budget_paragraphs").fetchone()["c"]
            )
            topics_count = int(
                conn.execute("SELECT COUNT(DISTINCT topic) AS c FROM budget_paragraphs").fetchone()["c"]
            )
            questions_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM query_history").fetchone()["c"]
            )

            speech_rows = conn.execute(
                """
                SELECT s.speech_id, s.budget_year, s.speech_title, s.source_pdf,
                       s.upload_date, s.processing_status, s.total_pages,
                       COUNT(p.paragraph_id) AS paragraph_count
                FROM budget_speeches s
                LEFT JOIN budget_paragraphs p ON s.speech_id = p.speech_id
                GROUP BY s.speech_id
                """
            ).fetchall()
            speech_by_year = {row["budget_year"]: dict(row) for row in speech_rows}

            year_coverage = []
            for yr in Config.SUPPORTED_YEARS:
                if yr in speech_by_year:
                    rec = speech_by_year[yr]
                    year_coverage.append(
                        {
                            "budget_year": yr,
                            "uploaded": True,
                            "processing_status": rec["processing_status"],
                            "paragraph_count": int(rec["paragraph_count"]),
                            "total_pages": int(rec["total_pages"] or 0),
                            "source_pdf": rec["source_pdf"],
                            "speech_title": rec["speech_title"],
                            "upload_date": rec["upload_date"],
                        }
                    )
                else:
                    year_coverage.append(
                        {
                            "budget_year": yr,
                            "uploaded": False,
                            "processing_status": "Not Uploaded",
                            "paragraph_count": 0,
                            "total_pages": 0,
                            "source_pdf": None,
                            "speech_title": Config.OFFICIAL_BUDGET_REFS[yr]["default_title"],
                            "upload_date": None,
                        }
                    )

            topic_rows = conn.execute(
                """
                SELECT p.topic, COUNT(*) AS count
                FROM budget_paragraphs p
                GROUP BY p.topic
                ORDER BY count DESC, p.topic ASC
                """
            ).fetchall()

        return {
            "uploaded_speeches": speeches_count,
            "total_speech_records": total_uploaded_records,
            "indexed_paragraphs": paragraphs_count,
            "supported_topics": topics_count,
            "questions_asked": questions_count,
            "supported_years_total": len(Config.SUPPORTED_YEARS),
            "year_coverage": year_coverage,
            "topic_distribution": [dict(r) for r in topic_rows],
        }
