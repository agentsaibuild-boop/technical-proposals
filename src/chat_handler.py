"""Chat handler — оркестрация на пълния workflow за Streamlit UI.

Индексиране → план → писане (с review loop) → експорт.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import citation_checker, config, document_indexer, export_docx, rag_retriever
from .citation_checker import CitationIssue
from .proposal_writer import WrittenSection, write_section
from .section_planner import Section, plan_proposal

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Качване и индексиране
# ---------------------------------------------------------------------------


def save_uploads(uploaded_files, subdir: str) -> list[Path]:
    """Записва Streamlit UploadedFile обекти в uploads/<subdir>/."""
    target = config.UPLOADS_DIR / subdir
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for uf in uploaded_files or []:
        path = target / uf.name
        path.write_bytes(uf.getbuffer())
        paths.append(path)
    return paths


def index_tender(paths: list[Path]) -> tuple[int, str]:
    """Индексира тръжната документация (нова поръчка → нулира колекцията).

    Returns:
        (брой чанкове, обединен Markdown текст за planner-а)
    """
    document_indexer.reset_collection(config.COLLECTION_TENDER)
    total = 0
    texts: list[str] = []
    for path in paths:
        md_path = document_indexer.convert_to_markdown(path)
        chunks = document_indexer.chunk_markdown(md_path, source_name=path.name)
        total += document_indexer._index_chunks(chunks, config.COLLECTION_TENDER)
        texts.append(md_path.read_text(encoding="utf-8"))
    return total, "\n\n".join(texts)


def index_schedule(paths: list[Path]) -> int:
    """Индексира линейния график (нулира колекцията)."""
    document_indexer.reset_collection(config.COLLECTION_SCHEDULE)
    return sum(
        document_indexer.index_file(p, config.COLLECTION_SCHEDULE) for p in paths
    )


def reindex_archive() -> int:
    """Индексира архива от стари оферти."""
    if not config.ARCHIVE_DIR.exists():
        return 0
    return document_indexer.index_documents(
        config.ARCHIVE_DIR, config.COLLECTION_OFFERS
    )


def reindex_knowledge() -> int:
    """Индексира нормативите."""
    if not config.KNOWLEDGE_DIR.exists():
        return 0
    return document_indexer.index_documents(
        config.KNOWLEDGE_DIR, config.COLLECTION_REGULATIONS
    )


# ---------------------------------------------------------------------------
# План
# ---------------------------------------------------------------------------


def generate_plan(tender_text: str, feedback: str | None = None) -> list[Section]:
    return plan_proposal(tender_text, feedback=feedback)


# ---------------------------------------------------------------------------
# Писане с review loop
# ---------------------------------------------------------------------------


@dataclass
class SectionReport:
    written: WrittenSection
    issues: list[CitationIssue] = field(default_factory=list)
    revisions: int = 0


def write_one_section(section: Section) -> SectionReport:
    """Retrieve → write → review → (revise)* за един раздел."""
    retrieved = rag_retriever.retrieve_for_section(section.title, section.brief)
    written = write_section(section, retrieved)

    revisions = 0
    issues = citation_checker.review_section(written)
    while issues and revisions < config.MAX_REVISION_ROUNDS:
        feedback = citation_checker.format_feedback(issues)
        written = write_section(
            section, retrieved, previous_text=written.text, feedback=feedback
        )
        revisions += 1
        issues = citation_checker.review_section(written)

    return SectionReport(written=written, issues=issues, revisions=revisions)


def write_full_proposal(
    plan: list[Section],
    progress_cb: Callable[[int, int, str], None] | None = None,
    skip_indices: set[int] | None = None,
) -> list[SectionReport]:
    """Пише всички раздели от плана последователно.

    Args:
        plan: Одобреният план
        progress_cb: callback(готови, общо, текущо_заглавие) за UI прогрес
        skip_indices: индекси на вече написани раздели (при продължаване)
    """
    reports: list[SectionReport] = []
    skip = skip_indices or set()
    todo = [s for s in plan if s.index not in skip]
    for i, section in enumerate(todo):
        if progress_cb:
            progress_cb(i, len(todo), section.title)
        reports.append(write_one_section(section))
    if progress_cb:
        progress_cb(len(todo), len(todo), "Готово")
    return reports


# ---------------------------------------------------------------------------
# Експорт
# ---------------------------------------------------------------------------


def export(
    reports: list[SectionReport],
    title: str = "Техническо предложение",
    metadata: dict | None = None,
) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out_path = config.OUTPUT_DIR / f"tehnichesko_predlozhenie_{stamp}.docx"
    return export_docx.export_proposal(
        [r.written for r in reports], out_path, title=title, metadata=metadata
    )
