"""Конфигурация — пътища, модели, ChromaDB настройки."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent

ARCHIVE_DIR = ROOT / "archive"
PROCESSED_DIR = ROOT / "processed"
KNOWLEDGE_DIR = ROOT / "knowledge"
CHROMA_DIR = ROOT / "chroma_db"
UPLOADS_DIR = ROOT / "uploads"
OUTPUT_DIR = ROOT / "output"

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")

WRITER_MAX_TOKENS = 8000
PLANNER_MAX_TOKENS = 8000
REVIEWER_MAX_TOKENS = 2000

# ~символа на страница A4 официален текст
CHARS_PER_PAGE = 3000

# Максимум ревизии на раздел при проблеми с цитати
MAX_REVISION_ROUNDS = 2

# Максимум символи тръжна документация, подавани на planner-а наведнъж
PLANNER_CONTEXT_CHARS = 120_000

EMBEDDING_MODEL = "paraphrase-multilingual-mpnet-base-v2"

CHUNK_SIZE_CHARS = 1500
CHUNK_OVERLAP_CHARS = 200

COLLECTION_OFFERS = "prior_offers"
COLLECTION_REGULATIONS = "regulations"
COLLECTION_TENDER = "current_tender"
COLLECTION_SCHEDULE = "current_schedule"

CITATION_PLACEHOLDER = "[ИЗИСКВА ПРОВЕРКА]"
