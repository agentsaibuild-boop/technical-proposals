"""Orchestrate indexing, planning, writing, review, checkpoints, and export."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import (
    citation_checker,
    config,
    document_indexer,
    export_docx,
    facts_registry,
    intake,
    rag_retriever,
    requirements_matrix,
)
from .anthropic_client import BudgetExceededError
from .citation_checker import CitationIssue
from .proposal_writer import WrittenSection, revise_with_patches, write_section
from .section_planner import Section, plan_proposal
from .storage import InvalidStateError, delete_if_exists, read_json, write_json

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Uploading and indexing
# ---------------------------------------------------------------------------


def save_uploads(uploaded_files, subdir: str) -> list[Path]:
    """Persist unique Streamlit uploads under ``uploads/<subdir>``."""
    target = config.UPLOADS_DIR / subdir
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for uf in uploaded_files or []:
        name = Path(uf.name).name
        if not name:
            raise ValueError("Uploaded file has no filename.")
        path = target / name
        data = bytes(uf.getbuffer())
        if path.exists() and path.read_bytes() != data:
            raise ValueError(
                f"Duplicate filename with different content: {name}. "
                "Rename one of the files before uploading."
            )
        try:
            path.write_bytes(data)
        except PermissionError:
            if path.exists() and path.read_bytes() == data:
                log.info("Файлът е заключен, но идентичен — ползвам го: %s",
                         path.name)
            else:
                raise PermissionError(
                    f"„{name}“ е отворен в друга програма (Word/преглед). "
                    "Затвори я и опитай отново."
                )
        if path not in paths:
            paths.append(path)
    return paths


def index_tender(paths: list[Path]) -> tuple[int, str, list[str]]:
    """Replace the current tender index and return its combined text."""
    document_indexer.reset_collection(config.COLLECTION_TENDER)
    total, markdown_paths = document_indexer.index_paths(
        paths, config.COLLECTION_TENDER
    )
    texts = [path.read_text(encoding="utf-8") for path in markdown_paths]
    combined = "\n\n".join(texts)
    # Persist the tender so it survives an application restart.
    tender_text_path().write_text(combined, encoding="utf-8")
    write_json(tender_files_path(), [path.name for path in paths])
    # A new tender invalidates the prior interview, matrix, and facts.
    intake.clear()
    requirements_matrix.clear()
    facts_registry.clear()
    return total, combined, document_indexer.pop_warnings()


def tender_text_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_current_tender.txt"


def tender_files_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_tender_files.json"


# Document categories required for a structurally correct plan. A technical
# specification alone does not define the proposal structure.
_TENDER_DOC_CATEGORIES = {
    "Документация/Указания към участниците": ("документац", "указани",
                                              "изисквания"),
    "Образец на техническото предложение": ("образец",),
    "Методика за оценка": ("методика",),
}


def check_tender_completeness(file_names: list[str] | None = None) -> list[str]:
    """Return missing tender categories using intake data or filename heuristics."""
    if file_names is None:
        result = intake.load_result()
        if result is not None and result.classifications:
            return result.missing_structure_classes()
        path = tender_files_path()
        file_names = read_json(path, [])
    lowered = [n.lower() for n in file_names]
    missing = []
    for label, keywords in _TENDER_DOC_CATEGORIES.items():
        if not any(k in name for k in keywords for name in lowered):
            missing.append(label)
    return missing


# ---------------------------------------------------------------------------
# Input status before spending on planning or writing.
# ---------------------------------------------------------------------------


def input_status() -> list[str]:
    """Return non-blocking warnings for missing workflow inputs."""
    warnings: list[str] = []

    if document_indexer.collection_count(config.COLLECTION_TENDER) == 0:
        warnings.append(
            "Няма индексирана тръжна документация — качи документите на "
            "поръчката в слот 1 и натисни 📥."
        )
        return warnings  # Remaining checks are meaningless without a tender.

    missing_docs = check_tender_completeness()
    if missing_docs:
        warnings.append(
            "Липсват документи, определящи структурата на ТП: "
            + ", ".join(missing_docs)
            + " — правилно ТП не се прави само по Техническа спецификация."
        )

    intake_result = intake.load_result()
    if intake_result is None:
        warnings.append(
            "Не е правено 🕵️ входно интервю — препоръчително преди плана "
            "(класифицира документите по съдържание и пита за липсващото)."
        )
    elif not any(
        c.get("class") == "raziasnenia" for c in intake_result.classifications
    ):
        warnings.append(
            "Няма качени разяснения/кориджендуми от възложителя. Провери в "
            "ЦАИС дали има публикувани — те имат НАЙ-ВИСОК приоритет и могат "
            "да изменят всички други документи."
        )

    if document_indexer.collection_count(config.COLLECTION_SCHEDULE) == 0:
        warnings.append(
            "Няма индексиран линеен график/КСС (слот 2) — сроковете и "
            f"количествата ще останат {config.CITATION_PLACEHOLDER}."
        )

    if document_indexer.collection_count(config.COLLECTION_REGULATIONS) == 0:
        warnings.append(
            "Папка knowledge\\ е празна — разделите няма да цитират нормативи "
            "(ЗУТ, Наредба №2, БДС)."
        )

    if document_indexer.collection_count(config.COLLECTION_OFFERS) == 0:
        warnings.append(
            "Архивът с минали оферти е празен — няма референции за стил и "
            "технологии. Копирай предишни предложения в archive\\ и натисни 🔄."
        )

    if not requirements_matrix.load():
        warnings.append(
            "Матрицата на изискванията не е извличана — без нея покритието "
            "на изискванията не се проверява и чистият експорт няма да е "
            "обвързан с тях."
        )

    return warnings


# ---------------------------------------------------------------------------
# Intake interview
# ---------------------------------------------------------------------------


def run_intake() -> intake.IntakeResult:
    """Classify tender documents and generate intake questions."""
    documents = _load_documents(tender_files_path(), config.UPLOADS_DIR / "tender")
    if not documents:
        raise RuntimeError("Няма индексирана тръжна документация.")
    return intake.analyze(documents)


def load_tender_text() -> str | None:
    """Load persisted tender text after an application restart."""
    path = tender_text_path()
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


def index_schedule(paths: list[Path]) -> tuple[int, list[str]]:
    """Replace the current schedule index."""
    document_indexer.reset_collection(config.COLLECTION_SCHEDULE)
    total, _ = document_indexer.index_paths(paths, config.COLLECTION_SCHEDULE)
    write_json(schedule_files_path(), [path.name for path in paths])
    return total, document_indexer.pop_warnings()


def schedule_files_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_schedule_files.json"


def _load_documents(
    files_json: Path, source_dir: Path
) -> list[tuple[str, str]]:
    """Load saved documents from their source-specific Markdown artifacts."""
    documents: list[tuple[str, str]] = []
    for name in read_json(files_json, []):
        md_path = document_indexer.markdown_path(source_dir / name)
        if md_path.exists():
            documents.append((name, md_path.read_text(encoding="utf-8")))
    return documents


# ---------------------------------------------------------------------------
# Requirements matrix and facts registry (Tier 3)
# ---------------------------------------------------------------------------


def run_requirements_extraction() -> list[requirements_matrix.Requirement]:
    """Extract requirements from the persisted tender documents."""
    documents = _load_documents(tender_files_path(), config.UPLOADS_DIR / "tender")
    if not documents:
        raise RuntimeError("Няма индексирана тръжна документация.")
    return requirements_matrix.extract_all(documents)


def map_requirements(plan: list[Section]) -> requirements_matrix.CoverageReport:
    """Map saved requirements to a plan and return its coverage report."""
    requirements = requirements_matrix.load()
    if not requirements:
        raise RuntimeError("Първо извлечи изискванията.")
    requirements = requirements_matrix.map_to_plan(requirements, plan)
    return requirements_matrix.coverage_report(requirements)


def propose_facts() -> list[facts_registry.Fact]:
    """Propose canonical facts from tender and schedule documents."""
    documents = _load_documents(
        tender_files_path(), config.UPLOADS_DIR / "tender"
    ) + _load_documents(
        schedule_files_path(), config.UPLOADS_DIR / "schedule"
    )
    if not documents:
        raise RuntimeError("Няма индексирани документи.")
    return facts_registry.propose(documents)


def reindex_archive() -> tuple[int, list[str]]:
    """Rebuild the prior-offer index from disk."""
    document_indexer.reset_collection(config.COLLECTION_OFFERS)
    if not config.ARCHIVE_DIR.exists():
        return 0, []
    n = document_indexer.index_documents(config.ARCHIVE_DIR, config.COLLECTION_OFFERS)
    return n, document_indexer.pop_warnings()


def reindex_knowledge() -> tuple[int, list[str]]:
    """Rebuild the regulations index from disk."""
    document_indexer.reset_collection(config.COLLECTION_REGULATIONS)
    if not config.KNOWLEDGE_DIR.exists():
        return 0, []
    n = document_indexer.index_documents(
        config.KNOWLEDGE_DIR, config.COLLECTION_REGULATIONS
    )
    return n, document_indexer.pop_warnings()


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def _plan_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_plan.json"


def generate_plan(tender_text: str, feedback: str | None = None) -> list[Section]:
    plan = plan_proposal(
        tender_text,
        feedback=feedback,
        intake_context=intake.build_planner_context(),
    )
    clear_checkpoints()  # A new plan invalidates old checkpoints.
    write_json(_plan_path(), [vars(section) for section in plan])
    return plan


def load_plan() -> list[Section] | None:
    """Load a persisted plan after an application restart."""
    data = read_json(_plan_path(), None)
    if data is None:
        return None
    return [Section(**item) for item in data]


# ---------------------------------------------------------------------------
# Writing: validation and review loop
# ---------------------------------------------------------------------------


@dataclass
class SectionReport:
    written: WrittenSection
    issues: list[CitationIssue] = field(default_factory=list)
    revisions: int = 0
    sanitized_citations: int = 0
    warnings: list[str] = field(default_factory=list)  # Non-blocking review notes.
    evidence: dict = field(default_factory=dict)  # Grouped retrieved evidence.

    @property
    def verified(self) -> bool:
        """Return whether validation found no blocking citation problems."""
        return not self.issues and self.sanitized_citations == 0


def _check(written: WrittenSection, retrieved) -> list[CitationIssue]:
    """Run deterministic citation validation and model review."""
    issues = citation_checker.validate_citations(written.text, retrieved)
    issues += citation_checker.review_section(written, retrieved)
    return issues


def _serialize_evidence(retrieved) -> dict:
    return {
        group: [
            {"source": c.source, "page": c.page, "text": c.text,
             "score": round(c.score, 3)}
            for c in chunks
        ]
        for group, chunks in retrieved.items()
    }


def write_one_section(section: Section) -> SectionReport:
    """Retrieve, write, review, revise, and sanitize one section."""
    retrieved = rag_retriever.retrieve_for_section(
        section.title, section.brief, section.required_sources
    )
    # Approved canonical facts are injected as the highest-priority source.
    facts_chunk = facts_registry.approved_facts_chunk()
    if facts_chunk is not None:
        retrieved = {"facts": [facts_chunk], **retrieved}

    # Matrix requirements that this section must cover.
    section_reqs = requirements_matrix.requirements_for_section(section.index)
    req_texts = [f"[{r.rtype}] {r.text}" for r in section_reqs] or None

    written = write_section(section, retrieved, requirements=req_texts)

    revisions = 0
    issues = _check(written, retrieved)
    while issues and revisions < config.MAX_REVISION_ROUNDS:
        feedback = citation_checker.format_feedback(issues)
        # Try patches first; a failure falls back to a full rewrite.
        patched = revise_with_patches(written, retrieved, feedback)
        if patched is not None:
            written = patched
        else:
            written = write_section(
                section, retrieved, previous_text=written.text,
                feedback=feedback, requirements=req_texts,
            )
        revisions += 1
        issues = _check(written, retrieved)

    # Last defense: replace remaining invalid citations with the placeholder.
    clean_text, sanitized = citation_checker.sanitize_citations(
        written.text, retrieved
    )
    if sanitized:
        log.warning(
            "Раздел %d: %d невалидни цитата заменени с %s",
            section.index, sanitized, config.CITATION_PLACEHOLDER,
        )
        written = WrittenSection(
            section=written.section,
            text=clean_text,
            sources_used=written.sources_used,
            placeholder_count=clean_text.count(config.CITATION_PLACEHOLDER),
        )

    return SectionReport(
        written=written,
        issues=issues,
        revisions=revisions,
        sanitized_citations=sanitized,
        warnings=citation_checker.applicability_warnings(written.text, retrieved),
        evidence=_serialize_evidence(retrieved),
    )


# ---------------------------------------------------------------------------
# Checkpoints: persist every completed section to disk.
# ---------------------------------------------------------------------------


def _checkpoint_path(index: int) -> Path:
    return config.CHECKPOINT_DIR / f"section_{index:03d}.json"


def save_checkpoint(report: SectionReport) -> None:
    config.CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "section": vars(report.written.section),
        "text": report.written.text,
        "sources_used": report.written.sources_used,
        "placeholder_count": report.written.placeholder_count,
        "issues": [vars(i) for i in report.issues],
        "revisions": report.revisions,
        "sanitized_citations": report.sanitized_citations,
        "warnings": report.warnings,
        "evidence": report.evidence,
    }
    write_json(_checkpoint_path(report.written.section.index), data)


def load_checkpoints(plan: list[Section]) -> dict[int, SectionReport]:
    """Load checkpoints matching the current plan by index and title."""
    by_index = {s.index: s for s in plan}
    reports: dict[int, SectionReport] = {}
    if not config.CHECKPOINT_DIR.exists():
        return reports
    for path in sorted(config.CHECKPOINT_DIR.glob("section_*.json")):
        try:
            data = read_json(path, None)
            section = Section(**data["section"])
        except (InvalidStateError, KeyError, TypeError, ValueError) as exc:
            log.warning("Skipping invalid checkpoint %s: %s", path.name, exc)
            continue
        current = by_index.get(section.index)
        if current is None or current.title != section.title:
            continue  # Checkpoint belongs to a different plan.
        written = WrittenSection(
            section=section,
            text=data["text"],
            sources_used=data.get("sources_used", []),
            placeholder_count=data.get("placeholder_count", 0),
        )
        reports[section.index] = SectionReport(
            written=written,
            issues=[CitationIssue(**i) for i in data.get("issues", [])],
            revisions=data.get("revisions", 0),
            sanitized_citations=data.get("sanitized_citations", 0),
            warnings=data.get("warnings", []),
            evidence=data.get("evidence", {}),
        )
    return reports


def clear_checkpoints() -> None:
    if config.CHECKPOINT_DIR.exists():
        for path in config.CHECKPOINT_DIR.glob("section_*.json"):
            delete_if_exists(path)


def write_full_proposal(
    plan: list[Section],
    progress_cb: Callable[[int, int, str], None] | None = None,
    resume: bool = True,
) -> tuple[list[SectionReport], str | None]:
    """Write planned sections, optionally resuming from matching checkpoints."""
    done = load_checkpoints(plan) if resume else {}
    reports: list[SectionReport] = []
    todo = [s for s in plan if s.index not in done]
    stop_message: str | None = None

    for i, section in enumerate(todo):
        if progress_cb:
            progress_cb(i, len(todo), section.title)
        try:
            report = write_one_section(section)
        except BudgetExceededError as exc:
            stop_message = str(exc)
            break
        save_checkpoint(report)
        done[section.index] = report

    if progress_cb and stop_message is None:
        progress_cb(len(todo), len(todo), "Готово")

    reports = [done[s.index] for s in plan if s.index in done]
    return reports, stop_message


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def export(
    reports: list[SectionReport],
    title: str = "Техническо предложение",
    metadata: dict | None = None,
    mode: str = "draft",
    approved_despite_issues: bool = False,
) -> Path:
    """Export a draft or gated clean DOCX proposal."""
    if mode == "clean":
        unverified = [r for r in reports if not r.verified]
        if unverified and not approved_despite_issues:
            titles = ", ".join(
                f"{r.written.section.index}. {r.written.section.title}"
                for r in unverified[:5]
            )
            raise export_docx.UnverifiedExportError(
                f"Чист експорт е блокиран: {len(unverified)} неверифицирани "
                f"раздела ({titles}...). Прегледай ги в работната версия или "
                "одобри изрично експорта."
            )
        # Requirement-matrix coverage, when extraction has been run.
        requirements = requirements_matrix.load()
        if requirements and not approved_despite_issues:
            coverage = requirements_matrix.coverage_report(requirements)
            if coverage.blocks_clean_export:
                raise export_docx.UnverifiedExportError(
                    f"Чист експорт е блокиран: изисквания БЕЗ назначен раздел "
                    f"в плана — {len(coverage.missing_mandatory)} задължителни, "
                    f"{len(coverage.missing_scored)} оценявани. Виж матрицата "
                    "на изискванията, коригирай плана или одобри изрично."
                )

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    suffix = "chista" if mode == "clean" else "rabotna"
    out_path = config.OUTPUT_DIR / f"tehnichesko_predlozhenie_{suffix}_{stamp}.docx"
    return export_docx.export_proposal(
        [r.written for r in reports],
        out_path,
        title=title,
        metadata=metadata,
        mode=mode,
        reports=reports,
    )
