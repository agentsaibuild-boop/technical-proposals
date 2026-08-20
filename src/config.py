"""Paths, model choices, and ChromaDB settings."""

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

# Simulation replaces model responses locally ($0); it is not a quality test.
SIMULATION_MODE = os.getenv("SIMULATION_MODE", "").lower() in ("1", "true", "yes")

# OpenRouter enables real model responses when OPENROUTER_API_KEY is set.
# Free models can be weaker for long technical Bulgarian text and send documents
# through a third party; the benchmark requires claude-sonnet-4-6 instead.
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"
)

# Role-specific models: planning and writing use the stronger model, while the
# constrained JSON reviewer uses Haiku. Values can be overridden in .env.
REVIEWER_MODEL = os.getenv("REVIEWER_MODEL", "claude-haiku-4-5")
OPENROUTER_REVIEWER_MODEL = os.getenv(
    "OPENROUTER_REVIEWER_MODEL", "anthropic/claude-haiku-4.5"
)

WRITER_MAX_TOKENS = 8000
PLANNER_MAX_TOKENS = 16000
REVIEWER_MAX_TOKENS = 2000

# Approximate characters per A4 page of formal text.
CHARS_PER_PAGE = 3000

# Maximum section revisions after citation problems.
MAX_REVISION_ROUNDS = 2

# Maximum tender-document characters sent to the planner in one request.
PLANNER_CONTEXT_CHARS = 300_000

# Minimum retrieval similarity (cosine similarity = 1 - distance).
MIN_RETRIEVAL_SCORE = 0.25

# Minimum number of sections in an acceptable plan.
MIN_PLAN_SECTIONS = 8

# Average characters per page below which a PDF is probably scanned.
SCANNED_PDF_MIN_CHARS_PER_PAGE = 200

# claude-sonnet-4-6 pricing in USD per million tokens.
PRICE_INPUT_PER_MTOK = 3.0
PRICE_OUTPUT_PER_MTOK = 15.0

# Hard per-session budget cap in USD; writing stops once reached.
MAX_BUDGET_USD = float(os.getenv("MAX_BUDGET_USD", "15"))

# Checkpoints: one JSON file per completed section.
CHECKPOINT_DIR = PROCESSED_DIR / "sections"

EMBEDDING_MODEL = "paraphrase-multilingual-mpnet-base-v2"

CHUNK_SIZE_CHARS = 1500
CHUNK_OVERLAP_CHARS = 200

COLLECTION_OFFERS = "prior_offers"
COLLECTION_REGULATIONS = "regulations"
COLLECTION_TENDER = "current_tender"
COLLECTION_SCHEDULE = "current_schedule"

CITATION_PLACEHOLDER = "[ИЗИСКВА ПРОВЕРКА]"
