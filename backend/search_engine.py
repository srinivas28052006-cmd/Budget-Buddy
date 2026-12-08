"""FAISS + SentenceTransformer semantic search engine with hybrid lexical boosting."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import faiss
import numpy as np

from backend.database import DatabaseManager
from config import Config

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "in", "on", "at", "to", "for", "of", "by", "with", "from", "about",
    "what", "which", "who", "whom", "when", "where", "why", "how",
    "did", "do", "does", "has", "have", "had", "much", "many", "there",
    "mention", "mentioned", "government", "budget", "speech", "speeches",
    "allocated", "allocation", "target", "announcements", "regarding",
    "major", "year", "years", "paragraph", "figure", "particular", "india",
    "union", "explain", "tell", "give", "show", "find", "fy",
    "2022", "2023", "2024", "2025", "2026", "2027", "23", "24", "25", "26", "27",
}

_GENERIC_BUDGET_TERMS = {
    "mission", "scheme", "yojana", "program", "programme", "fund", "sector",
    "sectors", "policy", "project", "initiative", "plan", "crore", "lakh",
    "percent", "cent", "rupees", "rs", "total", "outlay", "amount", "cost",
}

_YEAR_PHRASE_RE = re.compile(r"\b(?:in\s+)?(?:FY\s*)?202[2-6](?:\s*[-–/]\s*(?:20)?2[3-7])?\b", re.IGNORECASE)


def _strip_year_phrases(query: str) -> str:
    """Remove budget-year phrases from semantic query when already filtered by year."""
    cleaned = _YEAR_PHRASE_RE.sub(" ", query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ?.,")
    return cleaned or query


def _token_variants(tok: str) -> List[str]:
    """Generate simple singular/plural variants for cleaner keyword recall."""
    variants = [tok]
    if len(tok) > 4 and tok.endswith("ies"):
        variants.append(tok[:-3] + "y")
    elif len(tok) > 3 and tok.endswith("es"):
        variants.append(tok[:-2])
        variants.append(tok[:-1])
    elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        variants.append(tok[:-1])
    return variants


def _token_matches_text(tok: str, text_lower: str) -> bool:
    """Check whether token or its singular/plural stem appears in text_lower."""
    for v in _token_variants(tok):
        if re.search(rf"\b{re.escape(v)}\b", text_lower) or (len(v) > 4 and v in text_lower):
            return True
    return False


def _tokenize_keywords(text: str) -> List[str]:
    """Extract meaningful lowercase content tokens from a query (excluding year tokens)."""
    tokens = re.findall(r"[a-zA-Z0-9%.₹]+", text.lower())
    return [t for t in tokens if len(t) > 1 and t not in _STOPWORDS]


def _extract_query_numbers(text: str) -> List[str]:
    """Extract numeric tokens (e.g. '2,62,200', '4.9', '1.52') for exact figure matching."""
    nums = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    return [n for n in nums if n not in {"2022", "2023", "2024", "2025", "2026", "2027", "23", "24", "25", "26", "27"}]


class SemanticSearchEngine:
    """Manages SentenceTransformer embeddings and FAISS similarity search."""

    def __init__(
        self,
        index_path: Optional[Path] = None,
        meta_path: Optional[Path] = None,
        model_name: Optional[str] = None,
    ) -> None:
        self.index_path = Path(index_path) if index_path else Config.FAISS_INDEX_PATH
        self.meta_path = Path(meta_path) if meta_path else Config.FAISS_META_PATH
        self.model_name = model_name or Config.EMBEDDING_MODEL
        self._model = None
        self._index: Optional[faiss.Index] = None
        self._metadata: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def _get_model(self):
        """Lazy-load lightweight FastEmbed ONNX model (or SentenceTransformer fallback) once."""
        if self._model is None:
            try:
                from fastembed import TextEmbedding

                fe_name = (
                    f"sentence-transformers/{self.model_name}"
                    if "/" not in self.model_name
                    else self.model_name
                )
                self._model = ("fastembed", TextEmbedding(model_name=fe_name, threads=1))
            except ImportError:
                from sentence_transformers import SentenceTransformer

                self._model = ("st", SentenceTransformer(self.model_name))
        return self._model

    def encode_texts(self, texts: List[str]) -> np.ndarray:
        """Encode texts into L2-normalized float32 embeddings."""
        kind, model = self._get_model()
        if kind == "fastembed":
            vectors = np.asarray(list(model.embed(texts, batch_size=32)), dtype="float32")
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            vectors = vectors / np.maximum(norms, 1e-12)
            return vectors

        vectors = model.encode(
            texts,
            batch_size=32,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return np.asarray(vectors, dtype="float32")

    def rebuild_index(self, db: DatabaseManager) -> int:
        """Rebuild the FAISS index from all processed paragraphs in SQLite."""
        with self._lock:
            paragraphs = db.get_all_paragraphs()
            self.index_path.parent.mkdir(parents=True, exist_ok=True)

            if not paragraphs:
                self._index = None
                self._metadata = []
                if self.index_path.exists():
                    self.index_path.unlink()
                if self.meta_path.exists():
                    self.meta_path.unlink()
                return 0

            texts = [p["paragraph_text"] for p in paragraphs]
            embeddings = self.encode_texts(texts)
            dim = embeddings.shape[1]

            index = faiss.IndexFlatIP(dim)
            index.add(embeddings)

            metadata: List[Dict[str, Any]] = []
            id_pairs: List[tuple[int, int]] = []
            for emb_id, p in enumerate(paragraphs):
                metadata.append(
                    {
                        "embedding_id": emb_id,
                        "paragraph_id": p["paragraph_id"],
                        "speech_id": p["speech_id"],
                        "budget_year": p["budget_year"],
                        "paragraph_number": p["paragraph_number"],
                        "page_number": p["page_number"],
                        "topic": p["topic"],
                    }
                )
                id_pairs.append((emb_id, p["paragraph_id"]))

            faiss.write_index(index, str(self.index_path))
            self.meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            db.update_embedding_ids(id_pairs)

            self._index = index
            self._metadata = metadata
            return len(paragraphs)

    def _ensure_loaded(self, db: DatabaseManager) -> bool:
        """Load FAISS index from disk, or rebuild from SQLite if needed."""
        if self._index is not None and self._metadata:
            return True

        if self.index_path.exists() and self.meta_path.exists():
            try:
                self._index = faiss.read_index(str(self.index_path))
                self._metadata = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if self._index.ntotal == len(self._metadata) and self._index.ntotal > 0:
                    return True
            except Exception:
                self._index = None
                self._metadata = []

        count = self.rebuild_index(db)
        return count > 0

    def search(
        self,
        query: str,
        db: DatabaseManager,
        budget_year: Optional[str] = None,
        top_k: int = 8,
    ) -> List[Dict[str, Any]]:
        """
        Retrieve and rank relevant budget speech paragraphs using FAISS cosine similarity
        combined with exact keyword, topic, and financial-figure overlap signals.
        """
        with self._lock:
            if not self._ensure_loaded(db):
                return []

            assert self._index is not None
            total_vectors = self._index.ntotal
            if total_vectors == 0:
                return []

            semantic_query = _strip_year_phrases(query) if budget_year else query
            query_vec = self.encode_texts([semantic_query])
            # Search all vectors so year filtering and lexical hybrid ranking never miss exact matches
            pool_size = total_vectors
            scores, indices = self._index.search(query_vec, pool_size)

            candidate_meta: List[tuple[float, Dict[str, Any]]] = []
            for score, idx in zip(scores[0], indices[0]):
                if idx < 0 or idx >= len(self._metadata):
                    continue
                meta = self._metadata[idx]
                if budget_year and meta["budget_year"] != budget_year:
                    continue
                candidate_meta.append((float(score), meta))

            if not candidate_meta:
                return []

            para_ids = [m["paragraph_id"] for _, m in candidate_meta]
            paragraphs = db.get_paragraphs_by_ids(para_ids)
            para_map = {p["paragraph_id"]: p for p in paragraphs}

            kw_tokens = _tokenize_keywords(query)
            num_tokens = _extract_query_numbers(query)

            ranked: List[Dict[str, Any]] = []
            for sem_score, meta in candidate_meta:
                p = para_map.get(meta["paragraph_id"])
                if not p:
                    continue

                text_lower = p["paragraph_text"].lower()
                topic_lower = p["topic"].lower()
                text_matches = [tok for tok in kw_tokens if _token_matches_text(tok, text_lower)]
                topic_only_matches = [
                    tok for tok in kw_tokens if tok not in text_matches and _token_matches_text(tok, topic_lower)
                ]
                matched_keywords = text_matches + topic_only_matches

                specific_query_tokens = [t for t in kw_tokens if t not in _GENERIC_BUDGET_TERMS]
                specific_text_matches = [t for t in text_matches if t not in _GENERIC_BUDGET_TERMS]
                specific_matches = [t for t in matched_keywords if t not in _GENERIC_BUDGET_TERMS]

                lexical_ratio = (len(matched_keywords) / len(kw_tokens)) if kw_tokens else 0.0
                # Exact matches in paragraph text carry full weight; topic-only matches carry partial weight
                weighted_hits = len(specific_text_matches) + (0.35 * len([t for t in topic_only_matches if t not in _GENERIC_BUDGET_TERMS]))
                specific_ratio = (
                    min(1.0, weighted_hits / len(specific_query_tokens))
                    if specific_query_tokens
                    else lexical_ratio
                )

                matched_numbers = [n for n in num_tokens if n in p["paragraph_text"]]
                number_bonus = 0.25 if (num_tokens and matched_numbers) else 0.0

                combined_score = (0.65 * sem_score) + (0.35 * specific_ratio) + number_bonus

                enriched = dict(p)
                enriched["semantic_score"] = round(sem_score, 4)
                enriched["lexical_score"] = round(lexical_ratio, 4)
                enriched["combined_score"] = round(combined_score, 4)
                enriched["matched_keywords"] = matched_keywords
                enriched["specific_matches"] = specific_matches
                enriched["specific_query_tokens"] = specific_query_tokens
                enriched["matched_numbers"] = matched_numbers
                ranked.append(enriched)

            ranked.sort(key=lambda item: item["combined_score"], reverse=True)
            return ranked[:top_k]
