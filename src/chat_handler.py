"""Orchestrate indexing, planning, writing, review, checkpoints, and export."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import (
    citation_checker,
    config,
    document_indexer,
    export_docx,
    facts_registry,
    intake,
    proposal_writer,
    rag_retriever,
    requirements_matrix,
    workflow_state,
)
from .anthropic_client import BudgetExceededError
from .citation_checker import CitationIssue
from .proposal_writer import WrittenSection, revise_with_patches, write_section
from .section_planner import Section, plan_proposal
from .storage import InvalidStateError, delete_if_exists, read_json, write_json

log = logging.getLogger(__name__)


def _log_run_event(level: int, event: str, run_id: str, **details) -> None:
    """Emit one machine-readable lifecycle event for a proposal run."""
    log.log(
        level,
        json.dumps(
            {"event": event, "run_id": run_id, **details},
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ),
    )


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
    total, markdown_paths = document_indexer.replace_index(
        paths, config.COLLECTION_TENDER, strict_extraction=True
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
    invalidate_writing_state(clear_plan=True)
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
    total, _ = document_indexer.replace_index(
        paths, config.COLLECTION_SCHEDULE, strict_extraction=True
    )
    write_json(schedule_files_path(), [path.name for path in paths])
    invalidate_writing_state()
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
    requirements = requirements_matrix.extract_all(documents)
    invalidate_writing_state()
    return requirements


def map_requirements(plan: list[Section]) -> requirements_matrix.CoverageReport:
    """Map saved requirements to a plan and return its coverage report."""
    requirements = requirements_matrix.load()
    if not requirements:
        raise RuntimeError("Първо извлечи изискванията.")
    requirements = requirements_matrix.map_to_plan(requirements, plan)
    invalidate_writing_state()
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
    facts = facts_registry.propose(documents)
    invalidate_writing_state()
    return facts


def reindex_archive() -> tuple[int, list[str]]:
    """Rebuild the prior-offer index from disk."""
    paths = _supported_paths(config.ARCHIVE_DIR)
    source_names = [path.relative_to(config.ARCHIVE_DIR).as_posix() for path in paths]
    n, _ = document_indexer.replace_index(
        paths, config.COLLECTION_OFFERS, source_names
    )
    invalidate_writing_state()
    return n, document_indexer.pop_warnings()


def reindex_knowledge() -> tuple[int, list[str]]:
    """Rebuild the regulations index from disk."""
    paths = _supported_paths(config.KNOWLEDGE_DIR)
    source_names = [
        path.relative_to(config.KNOWLEDGE_DIR).as_posix() for path in paths
    ]
    n, _ = document_indexer.replace_index(
        paths, config.COLLECTION_REGULATIONS, source_names
    )
    invalidate_writing_state()
    return n, document_indexer.pop_warnings()


def _supported_paths(source_dir: Path) -> list[Path]:
    """Return supported files in deterministic relative-path order."""
    if not source_dir.exists():
        return []
    return [
        path
        for path in sorted(source_dir.rglob("*"))
        if path.is_file()
        and path.suffix.lower() in document_indexer.SUPPORTED_EXTENSIONS
    ]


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
    invalidate_writing_state()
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
    requirement_results: list[requirements_matrix.RequirementResult] = field(
        default_factory=list
    )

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
    section_reqs = requirements_matrix.requirements_for_section(section.index)
    req_contexts = [
        requirements_matrix.requirement_context(requirement)
        for requirement in section_reqs
    ]
    retrieved = rag_retriever.retrieve_for_section(
        section.title,
        section.brief,
        section.required_sources,
        requirement_contexts=req_contexts,
    )
    # Approved canonical facts are injected as the highest-priority source.
    facts_chunk = facts_registry.approved_facts_chunk()
    if facts_chunk is not None:
        retrieved = {"facts": [facts_chunk], **retrieved}

    written = write_section(
        section, retrieved, requirements=req_contexts or None
    )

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
                feedback=feedback, requirements=req_contexts or None,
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
            sources_used=sorted({
                match.group(1).strip()
                for match in proposal_writer.CITATION_RE.finditer(clean_text)
            }),
            placeholder_count=clean_text.count(config.CITATION_PLACEHOLDER),
            response_metadata=written.response_metadata,
        )

    return SectionReport(
        written=written,
        issues=issues,
        revisions=revisions,
        sanitized_citations=sanitized,
        warnings=citation_checker.applicability_warnings(written.text, retrieved),
        evidence=_serialize_evidence(retrieved),
        requirement_results=requirements_matrix.assess_section_requirements(
            written.text, section_reqs
        ),
    )


# ---------------------------------------------------------------------------
# Checkpoints: persist every completed section to disk.
# ---------------------------------------------------------------------------


def _persisted_json(name: str, default):
    """Load one workflow input without relying on another module's private path."""
    return read_json(config.PROCESSED_DIR / name, default)


def _index_identity(collection_name: str) -> dict:
    """Return only content-defining, restart-stable index metadata."""
    manifest = workflow_state.load_index_manifest(collection_name)
    if manifest is None:
        return {
            "status": "legacy",
            "collection": collection_name,
            "chunk_count": document_indexer.collection_count(collection_name),
        }
    return {
        key: manifest.get(key)
        for key in (
            "schema_version",
            "collection",
            "revision",
            "status",
            "sources",
            "configuration",
            "expected_chunk_count",
            "chunk_count",
        )
    }


def _execution_identity() -> dict:
    """Describe every configured model, prompt, and retrieval behavior."""
    provider = (
        "simulation"
        if config.SIMULATION_MODE
        else "openrouter"
        if config.OPENROUTER_API_KEY
        else "anthropic"
    )
    return {
        "models": {
            "provider": provider,
            "simulation": config.SIMULATION_MODE,
            "anthropic": config.ANTHROPIC_MODEL,
            "anthropic_reviewer": config.REVIEWER_MODEL,
            "openrouter": config.OPENROUTER_MODEL,
            "openrouter_reviewer": config.OPENROUTER_REVIEWER_MODEL,
            "writer_max_tokens": config.WRITER_MAX_TOKENS,
            "reviewer_max_tokens": config.REVIEWER_MAX_TOKENS,
            "max_revision_rounds": config.MAX_REVISION_ROUNDS,
        },
        "prompts_sha256": workflow_state.stable_hash({
            "writer": proposal_writer.WRITER_SYSTEM_PROMPT,
            "patch": proposal_writer.PATCH_SYSTEM_PROMPT,
            "reviewer": citation_checker.REVIEWER_SYSTEM_PROMPT,
        }),
        "retrieval": {
            "minimum_score": config.MIN_RETRIEVAL_SCORE,
            "embedding_model": config.EMBEDDING_MODEL,
            "chunk_size_chars": config.CHUNK_SIZE_CHARS,
            "chunk_overlap_chars": config.CHUNK_OVERLAP_CHARS,
            "collections": rag_retriever._COLLECTION_MAP,
            "schema_version": 1,
        },
    }


def workflow_snapshot(plan: list[Section]) -> dict:
    """Return all data that can change generated section contents."""
    collections = (
        config.COLLECTION_TENDER,
        config.COLLECTION_SCHEDULE,
        config.COLLECTION_OFFERS,
        config.COLLECTION_REGULATIONS,
    )
    return {
        "schema_version": workflow_state.STATE_SCHEMA_VERSION,
        "indexes": {name: _index_identity(name) for name in collections},
        "plan": [asdict(section) for section in plan],
        "requirements": _persisted_json("_requirements.json", []),
        "facts": _persisted_json("_facts.json", []),
        "execution": _execution_identity(),
    }


def workflow_fingerprint(plan: list[Section]) -> str:
    """Fingerprint the complete writing workflow for restart compatibility."""
    return workflow_state.stable_hash(workflow_snapshot(plan))


def section_fingerprint(section: Section, workflow_digest: str) -> str:
    """Fingerprint one complete section definition within a workflow."""
    return workflow_state.stable_hash({
        "workflow_fingerprint": workflow_digest,
        "section": asdict(section),
    })


def _assert_required_indexes_ready(plan: list[Section]) -> None:
    """Reject writing against a collection left partial by a failed build."""
    names = {config.COLLECTION_TENDER}
    requested = {
        source
        for section in plan
        for source in section.required_sources
    }
    if any(not section.required_sources for section in plan):
        names.update(value[0] for value in rag_retriever._COLLECTION_MAP.values())
    else:
        names.update(
            rag_retriever._COLLECTION_MAP[source][0]
            for source in requested
            if source in rag_retriever._COLLECTION_MAP
        )
    for name in names:
        manifest = workflow_state.load_index_manifest(name)
        if manifest is not None and manifest.get("status") != "ready":
            raise RuntimeError(
                f"Index {name!r} is incomplete after a failed build. "
                "Re-index its source documents before writing."
            )


def invalidate_writing_state(clear_plan: bool = False) -> None:
    """Discard generated sections after any content-defining input changes."""
    clear_checkpoints()
    workflow_state.clear_run_state()
    if clear_plan:
        delete_if_exists(_plan_path())
        delete_if_exists(config.PROCESSED_DIR / "_plan_raw.txt")


def _checkpoint_path(index: int) -> Path:
    return config.CHECKPOINT_DIR / f"section_{index:03d}.json"


def save_checkpoint(
    report: SectionReport,
    plan: list[Section] | None = None,
    workflow_digest: str | None = None,
) -> None:
    config.CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    active_plan = plan or load_plan() or [report.written.section]
    workflow_digest = workflow_digest or workflow_fingerprint(active_plan)
    data = {
        "schema_version": workflow_state.STATE_SCHEMA_VERSION,
        "workflow_fingerprint": workflow_digest,
        "section_fingerprint": section_fingerprint(
            report.written.section, workflow_digest
        ),
        "section": vars(report.written.section),
        "text": report.written.text,
        "sources_used": report.written.sources_used,
        "placeholder_count": report.written.placeholder_count,
        "issues": [vars(i) for i in report.issues],
        "revisions": report.revisions,
        "sanitized_citations": report.sanitized_citations,
        "warnings": report.warnings,
        "evidence": report.evidence,
        "response_metadata": report.written.response_metadata,
        "requirement_results": [
            asdict(result) for result in report.requirement_results
        ],
    }
    write_json(_checkpoint_path(report.written.section.index), data)


def load_checkpoints(plan: list[Section]) -> dict[int, SectionReport]:
    """Load only checkpoints matching every content-defining workflow input."""
    by_index = {s.index: s for s in plan}
    workflow_digest = workflow_fingerprint(plan)
    reports: dict[int, SectionReport] = {}
    if not config.CHECKPOINT_DIR.exists():
        return reports
    for path in sorted(config.CHECKPOINT_DIR.glob("section_*.json")):
        try:
            data = read_json(path, None)
            section = Section(**data["section"])
            current = by_index.get(section.index)
            if current is None:
                continue
            expected = section_fingerprint(current, workflow_digest)
            if (
                data.get("schema_version") != workflow_state.STATE_SCHEMA_VERSION
                or data.get("workflow_fingerprint") != workflow_digest
                or data.get("section_fingerprint") != expected
            ):
                continue
            written = WrittenSection(
                section=section,
                text=data["text"],
                sources_used=data.get("sources_used", []),
                placeholder_count=data.get("placeholder_count", 0),
                response_metadata=data.get("response_metadata", {}),
            )
            reports[section.index] = SectionReport(
                written=written,
                issues=[CitationIssue(**i) for i in data.get("issues", [])],
                revisions=data.get("revisions", 0),
                sanitized_citations=data.get("sanitized_citations", 0),
                warnings=data.get("warnings", []),
                evidence=data.get("evidence", {}),
                requirement_results=[
                    requirements_matrix.RequirementResult(**result)
                    for result in data.get("requirement_results", [])
                ],
            )
        except (InvalidStateError, KeyError, TypeError, ValueError) as exc:
            log.warning("Skipping invalid checkpoint %s: %s", path.name, exc)
    return reports


def clear_checkpoints() -> None:
    if config.CHECKPOINT_DIR.exists():
        for path in config.CHECKPOINT_DIR.glob("section_*.json"):
            delete_if_exists(path)


def _new_run(plan: list[Section], workflow_digest: str) -> dict:
    manifest = workflow_snapshot(plan)
    state = workflow_state.new_run_state(
        workflow_digest,
        [
            {
                "index": section.index,
                "title": section.title,
                "fingerprint": section_fingerprint(section, workflow_digest),
            }
            for section in plan
        ],
        workflow_manifest=manifest,
    )
    workflow_state.save_run_state(state)
    _log_run_event(
        logging.INFO, "run_created", state["run_id"], section_count=len(plan)
    )
    return state


def _ensure_run(
    plan: list[Section], workflow_digest: str, resume: bool
) -> dict:
    """Return a compatible run or atomically initialize a fresh one."""
    if not resume:
        clear_checkpoints()
        workflow_state.clear_run_state()
        return _new_run(plan, workflow_digest)

    try:
        state = workflow_state.load_run_state()
    except InvalidStateError as exc:
        log.warning("Discarding invalid run state: %s", exc)
        state = None
    expected_keys = {str(section.index) for section in plan}
    compatible = (
        isinstance(state, dict)
        and state.get("schema_version") == workflow_state.STATE_SCHEMA_VERSION
        and state.get("workflow_fingerprint") == workflow_digest
        and isinstance(state.get("run_id"), str)
        and isinstance(state.get("sections"), dict)
        and set(state["sections"]) == expected_keys
        and all(
            state["sections"].get(str(section.index), {}).get("fingerprint")
            == section_fingerprint(section, workflow_digest)
            for section in plan
        )
    )
    if not compatible:
        clear_checkpoints()
        return _new_run(plan, workflow_digest)

    changed = False
    for section_state in state["sections"].values():
        if section_state.get("status") == "running":
            section_state["status"] = "failed"
            section_state["last_error"] = (
                "The previous process stopped before checkpoint completion."
            )
            changed = True
    if changed:
        state["status"] = "failed"
        workflow_state.save_run_state(state)
    _log_run_event(logging.INFO, "run_resumed", state["run_id"])
    return state


def _save_section_status(
    state: dict,
    section: Section,
    status: str,
    error: str | None = None,
    increment_attempt: bool = False,
) -> None:
    """Persist one section transition before continuing orchestration."""
    section_state = state["sections"][str(section.index)]
    if increment_attempt:
        section_state["attempts"] = int(section_state.get("attempts", 0)) + 1
    section_state["status"] = status
    section_state["last_error"] = error[:2000] if error else None
    state["status"] = "running" if status == "running" else state["status"]
    workflow_state.save_run_state(state)


def write_full_proposal(
    plan: list[Section],
    progress_cb: Callable[[int, int, str], None] | None = None,
    resume: bool = True,
) -> tuple[list[SectionReport], str | None]:
    """Write planned sections, optionally resuming from matching checkpoints."""
    _assert_required_indexes_ready(plan)
    workflow_digest = workflow_fingerprint(plan)
    state = _ensure_run(plan, workflow_digest, resume)
    run_id = state["run_id"]
    done = load_checkpoints(plan) if resume else {}
    reconciled = False
    for section in plan:
        if section.index in done:
            section_state = state["sections"][str(section.index)]
            if section_state.get("status") != "completed":
                section_state["status"] = "completed"
                section_state["last_error"] = None
                reconciled = True
    if reconciled:
        workflow_state.save_run_state(state)
    reports: list[SectionReport] = []
    todo = [s for s in plan if s.index not in done]
    stop_message: str | None = None

    for i, section in enumerate(todo):
        if progress_cb:
            progress_cb(i, len(todo), section.title)
        _save_section_status(
            state, section, "running", increment_attempt=True
        )
        _log_run_event(
            logging.INFO,
            "section_started",
            run_id,
            section=section.index,
            attempt=state["sections"][str(section.index)]["attempts"],
        )
        try:
            report = write_one_section(section)
        except BudgetExceededError as exc:
            stop_message = str(exc)
            _save_section_status(state, section, "failed", stop_message)
            state["status"] = "failed"
            workflow_state.save_run_state(state)
            _log_run_event(
                logging.WARNING,
                "section_failed",
                run_id,
                section=section.index,
                error=stop_message,
            )
            break
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            _save_section_status(state, section, "failed", message)
            state["status"] = "failed"
            workflow_state.save_run_state(state)
            _log_run_event(
                logging.ERROR,
                "section_failed",
                run_id,
                section=section.index,
                error=message,
            )
            raise
        # The checkpoint becomes durable before completion is recorded. If the
        # process stops between these writes, restart reconciliation accepts the
        # fingerprinted checkpoint and repairs the status without another call.
        save_checkpoint(report, plan, workflow_digest)
        _save_section_status(state, section, "completed")
        done[section.index] = report
        _log_run_event(
            logging.INFO, "section_completed", run_id, section=section.index
        )

    if progress_cb and stop_message is None:
        progress_cb(len(todo), len(todo), "Готово")

    reports = [done[s.index] for s in plan if s.index in done]
    if len(reports) == len(plan):
        state["status"] = "completed"
        workflow_state.save_run_state(state)
        _log_run_event(
            logging.INFO, "run_completed", run_id, section_count=len(plan)
        )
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

        blocking_results = [
            result
            for report in reports
            for result in requirements_matrix.blocking_requirement_results(
                report.requirement_results
            )
        ]
        if blocking_results and not approved_despite_issues:
            ids = ", ".join(result.req_id for result in blocking_results[:10])
            raise export_docx.UnverifiedExportError(
                "Clean export is blocked because mandatory or scored "
                f"requirements are not fulfilled with evidence: {ids}."
            )

    out_path = export_docx.proposal_output_path(config.OUTPUT_DIR, mode)
    return export_docx.export_proposal(
        [r.written for r in reports],
        out_path,
        title=title,
        metadata=metadata,
        mode=mode,
        reports=reports,
    )
