"""Application configuration for BudgetBuddy."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Central configuration for paths, database, search, and optional LLM."""

    BASE_DIR = BASE_DIR
    SECRET_KEY = os.getenv("SECRET_KEY", "budgetbuddy-local-dev-secret-key")
    DEBUG = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    HOST = os.getenv("FLASK_HOST", "0.0.0.0" if os.getenv("PORT") else "127.0.0.1")
    PORT = int(os.getenv("PORT") or os.getenv("FLASK_PORT", "5000"))

    # Storage directories
    DATASET_DIR = BASE_DIR / "dataset"
    RAW_PDFS_DIR = DATASET_DIR / "raw_pdfs"
    PROCESSED_DIR = DATASET_DIR / "processed"
    EMBEDDINGS_DIR = DATASET_DIR / "embeddings"
    INSTANCE_DIR = BASE_DIR / "instance"

    DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(INSTANCE_DIR / "budgetbuddy.db")))
    FAISS_INDEX_PATH = EMBEDDINGS_DIR / "budget_index.faiss"
    FAISS_META_PATH = EMBEDDINGS_DIR / "budget_index_meta.json"

    MAX_CONTENT_LENGTH = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024

    # Official Union Budget financial years supported by BudgetBuddy
    SUPPORTED_YEARS = [
        "2022-23",
        "2023-24",
        "2024-25",
        "2025-26",
        "2026-27",
    ]

    # Predefined official reference metadata (filenames/URLs from indiabudget.gov.in)
    OFFICIAL_BUDGET_REFS = {
        "2022-23": {
            "speech_id": "UB-2022_23",
            "default_title": "Union Budget 2022–23 Speech",
            "expected_filename": "budget_2022_23.pdf",
            "source_url": "https://www.indiabudget.gov.in/budget2022-23/doc/Budget_Speech.pdf",
        },
        "2023-24": {
            "speech_id": "UB-2023_24",
            "default_title": "Union Budget 2023–24 Speech",
            "expected_filename": "bs2023_24.pdf",
            "source_url": "https://www.indiabudget.gov.in/doc/bspeech/bs2023_24.pdf",
        },
        "2024-25": {
            "speech_id": "UB-2024_25",
            "default_title": "Union Budget 2024–25 Speech",
            "expected_filename": "bs2024_25.pdf",
            "source_url": "https://www.indiabudget.gov.in/doc/bspeech/bs2024_25.pdf",
        },
        "2025-26": {
            "speech_id": "UB-2025_26",
            "default_title": "Union Budget 2025–26 Speech",
            "expected_filename": "bs2025_26.pdf",
            "source_url": "https://www.indiabudget.gov.in/doc/bspeech/bs2025_26.pdf",
        },
        "2026-27": {
            "speech_id": "UB-2026_27",
            "default_title": "Union Budget 2026–27 Speech",
            "expected_filename": "Budget_Speech_2026_27.pdf",
            "source_url": "https://www.indiabudget.gov.in/doc/Budget_Speech.pdf",
        },
    }

    # Semantic search settings
    EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    TOP_K_RETRIEVAL = int(os.getenv("TOP_K_RETRIEVAL", "8"))
    MIN_SIMILARITY_SCORE = float(os.getenv("MIN_SIMILARITY_SCORE", "0.28"))

    # Optional LLM formatting (strictly grounded in verified evidence)
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "none").lower()  # none | openai
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

    @classmethod
    def ensure_directories(cls) -> None:
        """Create required runtime directories if they do not exist."""
        for directory in (
            cls.DATASET_DIR,
            cls.RAW_PDFS_DIR,
            cls.PROCESSED_DIR,
            cls.EMBEDDINGS_DIR,
            cls.INSTANCE_DIR,
        ):
            directory.mkdir(parents=True, exist_ok=True)
