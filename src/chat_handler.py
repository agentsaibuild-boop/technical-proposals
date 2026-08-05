"""Chat handler — оркестрация на пълния workflow за Streamlit UI.

Индексиране → план → писане (validate + review loop, checkpoint на диск,
бюджетен лимит) → експорт.
"""

from __future__ import annotations

import json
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
    intake,
    rag_retriever,
)
from .anthropic_client import BudgetExceededError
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


def index_tender(paths: list[Path]) -> tuple[int, str, list[str]]:
    """Индексира тръжната документация (нова поръчка → нулира колекцията).

    Returns:
        (брой чанкове, обединен Markdown текст за planner-а, предупреждения)
    """
    document_indexer.reset_collection(config.COLLECTION_TENDER)
    total = 0
    texts: list[str] = []
    for path in paths:
        md_path = document_indexer.convert_to_markdown(path)
        chunks = document_indexer.chunk_markdown(md_path, source_name=path.name)
        total += document_indexer._index_chunks(chunks, config.COLLECTION_TENDER)
        texts.append(md_path.read_text(encoding="utf-8"))
    combined = "\n\n".join(texts)
    # пази се на диск → tender-ът оцелява рестарт на приложението
    tender_text_path().write_text(combined, encoding="utf-8")
    tender_files_path().write_text(
        json.dumps([p.name for p in paths], ensure_ascii=False), encoding="utf-8"
    )
    intake.clear()  # нова поръчка → старото интервю не важи
    return total, combined, document_indexer.pop_warnings()


def tender_text_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_current_tender.txt"


def tender_files_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_tender_files.json"


# Категории документи, нужни за правилен план („няма как да се създаде
# правилно ТП само по Техническа спецификация“ — изискванията към
# съдържанието му са в Документацията/Образеца/Методиката)
_TENDER_DOC_CATEGORIES = {
    "Документация/Указания към участниците": ("документац", "указани"),
    "Образец на техническото предложение": ("образец",),
    "Методика за оценка": ("методика",),
}


def check_tender_completeness(file_names: list[str] | None = None) -> list[str]:
    """Връща списък от липсващи категории тръжни документи.

    Предпочита съдържателната класификация от входното интервю (ако е
    правено); иначе пада до евристика по имена на файлове. Празен списък =
    всичко нужно за структурата на ТП изглежда налично.
    """
    if file_names is None:
        result = intake.load_result()
        if result is not None and result.classifications:
            return result.missing_structure_classes()
        path = tender_files_path()
        file_names = (
            json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        )
    lowered = [n.lower() for n in file_names]
    missing = []
    for label, keywords in _TENDER_DOC_CATEGORIES.items():
        if not any(k in name for k in keywords for name in lowered):
            missing.append(label)
    return missing


# ---------------------------------------------------------------------------
# Входно интервю
# ---------------------------------------------------------------------------


def run_intake() -> intake.IntakeResult:
    """Класифицира качените тръжни документи и генерира въпросите (1 API call)."""
    path = tender_files_path()
    if not path.exists():
        raise RuntimeError("Няма индексирана тръжна документация.")
    file_names = json.loads(path.read_text(encoding="utf-8"))
    documents: list[tuple[str, str]] = []
    for name in file_names:
        md_path = config.PROCESSED_DIR / f"{Path(name).stem}.md"
        if md_path.exists():
            documents.append((name, md_path.read_text(encoding="utf-8")))
    if not documents:
        raise RuntimeError("Няма конвертирани документи в processed/.")
    return intake.analyze(documents)


def load_tender_text() -> str | None:
    """Възстановява текста на текущата поръчка след рестарт (ако има)."""
    path = tender_text_path()
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


def index_schedule(paths: list[Path]) -> tuple[int, list[str]]:
    """Индексира линейния график (нулира колекцията)."""
    document_indexer.reset_collection(config.COLLECTION_SCHEDULE)
    total = sum(
        document_indexer.index_file(p, config.COLLECTION_SCHEDULE) for p in paths
    )
    return total, document_indexer.pop_warnings()


def reindex_archive() -> tuple[int, list[str]]:
    """Преиндексира архива от нулата (премахнати файлове не оставят чанкове)."""
    document_indexer.reset_collection(config.COLLECTION_OFFERS)
    if not config.ARCHIVE_DIR.exists():
        return 0, []
    n = document_indexer.index_documents(config.ARCHIVE_DIR, config.COLLECTION_OFFERS)
    return n, document_indexer.pop_warnings()


def reindex_knowledge() -> tuple[int, list[str]]:
    """Преиндексира нормативите от нулата."""
    document_indexer.reset_collection(config.COLLECTION_REGULATIONS)
    if not config.KNOWLEDGE_DIR.exists():
        return 0, []
    n = document_indexer.index_documents(
        config.KNOWLEDGE_DIR, config.COLLECTION_REGULATIONS
    )
    return n, document_indexer.pop_warnings()


# ---------------------------------------------------------------------------
# План
# ---------------------------------------------------------------------------


def generate_plan(tender_text: str, feedback: str | None = None) -> list[Section]:
    plan = plan_proposal(
        tender_text,
        feedback=feedback,
        intake_context=intake.build_planner_context(),
    )
    clear_checkpoints()  # нов план → старите checkpoint-и не важат
    return plan


# ---------------------------------------------------------------------------
# Писане: validate + review loop
# ---------------------------------------------------------------------------


@dataclass
class SectionReport:
    written: WrittenSection
    issues: list[CitationIssue] = field(default_factory=list)
    revisions: int = 0
    sanitized_citations: int = 0

    @property
    def verified(self) -> bool:
        """True само ако няма проблеми и никой цитат не е бил отхвърлен."""
        return not self.issues and self.sanitized_citations == 0


def _check(written: WrittenSection, retrieved) -> list[CitationIssue]:
    """Пълна проверка: детерминирана валидация на цитатите + AI reviewer."""
    issues = citation_checker.validate_citations(written.text, retrieved)
    issues += citation_checker.review_section(written, retrieved)
    return issues


def write_one_section(section: Section) -> SectionReport:
    """Retrieve → write → (validate + review) → (revise)* → sanitize."""
    retrieved = rag_retriever.retrieve_for_section(
        section.title, section.brief, section.required_sources
    )
    written = write_section(section, retrieved)

    revisions = 0
    issues = _check(written, retrieved)
    while issues and revisions < config.MAX_REVISION_ROUNDS:
        feedback = citation_checker.format_feedback(issues)
        written = write_section(
            section, retrieved, previous_text=written.text, feedback=feedback
        )
        revisions += 1
        issues = _check(written, retrieved)

    # Последна защита: остатъчни невалидни цитати се заменят с плейсхолдера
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
    )


# ---------------------------------------------------------------------------
# Checkpoints — всеки завършен раздел се пази на диск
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
    }
    _checkpoint_path(report.written.section.index).write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def load_checkpoints(plan: list[Section]) -> dict[int, SectionReport]:
    """Зарежда checkpoint-и, съвпадащи с плана (по индекс + заглавие)."""
    by_index = {s.index: s for s in plan}
    reports: dict[int, SectionReport] = {}
    if not config.CHECKPOINT_DIR.exists():
        return reports
    for path in sorted(config.CHECKPOINT_DIR.glob("section_*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            section = Section(**data["section"])
        except Exception:
            continue
        current = by_index.get(section.index)
        if current is None or current.title != section.title:
            continue  # checkpoint от друг план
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
        )
    return reports


def clear_checkpoints() -> None:
    if config.CHECKPOINT_DIR.exists():
        for path in config.CHECKPOINT_DIR.glob("section_*.json"):
            path.unlink()


def write_full_proposal(
    plan: list[Section],
    progress_cb: Callable[[int, int, str], None] | None = None,
    resume: bool = True,
) -> tuple[list[SectionReport], str | None]:
    """Пише разделите от плана; продължава от checkpoint-и при resume.

    Всеки завършен раздел се записва на диск ВЕДНАГА — прекъсване (грешка,
    бюджетен лимит, затворен браузър) не губи платена работа.

    Returns:
        (reports, stop_message) — stop_message е None при пълно завършване,
        иначе обяснение защо процесът е спрян по-рано.
    """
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
# Експорт
# ---------------------------------------------------------------------------


def export(
    reports: list[SectionReport],
    title: str = "Техническо предложение",
    metadata: dict | None = None,
    mode: str = "draft",
    approved_despite_issues: bool = False,
) -> Path:
    """Експортира DOCX.

    mode="draft": винаги позволен — воден знак, цитати, приложение с проблеми.
    mode="clean": цитатите се премахват; БЛОКИРАН при неверифицирани раздели,
        освен ако потребителят изрично не е одобрил (approved_despite_issues).
    """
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
