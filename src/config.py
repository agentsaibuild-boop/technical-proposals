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

# Симулационен режим: AI отговорите се заместват локално ($0) — репетиция на
# процеса, НЕ тест за качество. Виж src/simulator.py.
SIMULATION_MODE = os.getenv("SIMULATION_MODE", "").lower() in ("1", "true", "yes")

# OpenRouter режим: реални AI отговори през openrouter.ai (вкл. безплатни
# модели). Активира се, когато OPENROUTER_API_KEY е зададен в .env.
# ⚠️ Безплатните модели са по-слаби за дълъг български технически текст и
# документите минават през допълнителна трета страна. Не е валидно за
# бенчмарка (той изисква claude-sonnet-4-6).
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"
)

# --- Модели по роли (cost optimization по ревюто) --------------------------
# Писането и планирането остават на скъпия модел; одиторът (constrained JSON
# проверка, не проза) върви на Haiku — ⅓ от цената. Override през .env.
REVIEWER_MODEL = os.getenv("REVIEWER_MODEL", "claude-haiku-4-5")
OPENROUTER_REVIEWER_MODEL = os.getenv(
    "OPENROUTER_REVIEWER_MODEL", "anthropic/claude-haiku-4.5"
)

WRITER_MAX_TOKENS = 8000
PLANNER_MAX_TOKENS = 16000
REVIEWER_MAX_TOKENS = 2000

# ~символа на страница A4 официален текст
CHARS_PER_PAGE = 3000

# Максимум ревизии на раздел при проблеми с цитати
MAX_REVISION_ROUNDS = 2

# Максимум символи тръжна документация, подавани на planner-а наведнъж
# (~150-180k токена при 300k; струва ~$0.5-0.6 на plan заявка, но покрива
# много по-голяма част от документацията)
PLANNER_CONTEXT_CHARS = 300_000

# Минимална similarity оценка за retrieval резултат (cosine: 1 - distance).
# Важи за dense кандидатите ПРЕДИ сливането — лексикалните минават отделно,
# защото точно съвпадение по идентификатор може да има ниско косинусово сходство.
MIN_RETRIEVAL_SCORE = 0.25

# --- Хибридно търсене (dense + BM25 + reranker) -----------------------------
# Колко кандидата влизат в реранкирането (от всяко класиране поотделно)
RETRIEVAL_CANDIDATES = 30

# RRF изглаждащ параметър (виж src/lexical.reciprocal_rank_fusion)
RRF_K = 60

# Cross-encoder за пренареждане. Празно → само RRF (без реранкиране).
# Моделът е локален и безплатен, но се тегли еднократно (~1 GB).
RERANKER_MODEL = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")

# Изключване на реранкирането без да се пипа моделът (за тестове/слаби машини)
RERANK_ENABLED = os.getenv("RERANK_ENABLED", "1").lower() in ("1", "true", "yes")

# Минимален брой раздели в приемлив план
MIN_PLAN_SECTIONS = 8

# Средно символи/страница, под които PDF се счита за вероятно сканиран
SCANNED_PDF_MIN_CHARS_PER_PAGE = 200

# Цени за claude-sonnet-4-6 (USD за 1M токена)
PRICE_INPUT_PER_MTOK = 3.0
PRICE_OUTPUT_PER_MTOK = 15.0

# Твърд лимит на разходите за сесия (USD); при достигане писането спира
MAX_BUDGET_USD = float(os.getenv("MAX_BUDGET_USD", "15"))

# Checkpoint директория — по един JSON на завършен раздел
CHECKPOINT_DIR = PROCESSED_DIR / "sections"

# --- Образец ---------------------------------------------------------------
# Стабилният документ, в който AI попълва само слотовете. Ако липсва,
# системата работи по стария начин: планьорът измисля структурата и писарят
# пише всичко.
TEMPLATE_DIR = ROOT / "templates"
TEMPLATE_PATH = TEMPLATE_DIR / "obrazec_tp.docx"

# Твърдият експортен гейт е ИЗКЛЮЧЕН по подразбиране: неверифицираните
# раздели и непокритите изисквания се показват като предупреждения, а
# решението е на човека. Включва се обратно с STRICT_EXPORT_GATE=1 — кодът
# на гейта остава на място именно за да може да се включи per клиент.
STRICT_EXPORT_GATE = os.getenv("STRICT_EXPORT_GATE", "").lower() in (
    "1", "true", "yes"
)

EMBEDDING_MODEL = "paraphrase-multilingual-mpnet-base-v2"

CHUNK_SIZE_CHARS = 1500
CHUNK_OVERLAP_CHARS = 200

# Моделът приема ~128 word-piece токена (~350 символа кирилица), а чанкът е
# 1500 — без прозорци embedder-ът вижда само първата ⅕ от всеки чанк и
# мълчи. Индексаторът кодира чанка на прозорци и усреднява векторите.
EMBED_WINDOW_CHARS = 350

# Версия на схемата за вграждане. Промяна → старият индекс е несравним и
# трябва преиндексиране; пази се в метаданните на колекцията.
EMBEDDING_VERSION = 2

COLLECTION_OFFERS = "prior_offers"
COLLECTION_REGULATIONS = "regulations"
COLLECTION_TENDER = "current_tender"
COLLECTION_SCHEDULE = "current_schedule"

CITATION_PLACEHOLDER = "[ИЗИСКВА ПРОВЕРКА]"
