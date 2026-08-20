"""Chat handler — оркестрация на пълния workflow за Streamlit UI.

Индексиране → план → писане (validate + review loop, checkpoint на диск,
бюджетен лимит) → експорт.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import (
    activities as activities_mod,
    assembly,
    citation_checker,
    config,
    cover_form,
    document_indexer,
    export_docx,
    facts_registry,
    intake,
    metrics,
    rag_retriever,
    requirements_matrix,
    structure,
    template,
)
from .anthropic_client import BudgetExceededError
from .citation_checker import CitationIssue
from .proposal_writer import WrittenSection, revise_with_patches, write_section
from .section_planner import Section, plan_proposal, plan_within_slots

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Качване и индексиране
# ---------------------------------------------------------------------------


def save_uploads(uploaded_files, subdir: str) -> list[Path]:
    """Записва Streamlit UploadedFile обекти в uploads/<subdir>/.

    Ако файлът е заключен (отворен в Word/преглед), но на диска вече лежи
    копие със същото съдържание — ползва се то, вместо да гърми.
    """
    target = config.UPLOADS_DIR / subdir
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for uf in uploaded_files or []:
        path = target / uf.name
        data = bytes(uf.getbuffer())
        try:
            path.write_bytes(data)
        except PermissionError:
            if path.exists() and path.read_bytes() == data:
                log.info("Файлът е заключен, но идентичен — ползвам го: %s",
                         path.name)
            else:
                raise PermissionError(
                    f"„{uf.name}“ е отворен в друга програма (Word/преглед). "
                    "Затвори я и опитай отново."
                )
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
    # нова поръчка → интервюто, матрицата, фактите, структурата, дейностите и
    # работният образец от старата не важат
    intake.clear()
    requirements_matrix.clear()
    facts_registry.clear()
    structure.clear()
    activities_mod.clear()
    working = assembly.working_template_path()
    if working.exists():
        working.unlink()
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
    "Документация/Указания към участниците": ("документац", "указани",
                                              "изисквания"),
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
# Статус на входа — какво липсва, преди да се харчи за план/писане
# ---------------------------------------------------------------------------


def input_status() -> list[str]:
    """Предупреждения за липсващи входни данни (по ревюто на професионалиста).

    Не блокира (блокадите са отделно: гейтът за структурни документи преди
    план и експортните гейтове) — прави липсите ВИДИМИ, преди да се харчи.
    """
    warnings: list[str] = []

    sections, _structure_notes = structure.load()
    if not sections:
        warnings.append(
            "Структурата не е извеждана за тази поръчка. Тя идва от Методиката "
            "и Указанията и се различава от поръчка до поръчка — без нея се "
            "ползва общият образец, който може да не отговаря на изискванията."
        )
    elif not assembly.working_template_path().exists():
        warnings.append(
            "Структурата е изведена, но работният образец не е сглобен — "
            "натисни „Сглоби образеца“."
        )

    if any(s.per_activity for s in sections) and not activities_mod.load():
        warnings.append(
            "Има раздели, които се разгръщат по дейности, но дейностите от "
            "графика/КСС не са извличани — тези раздели ще излязат като един "
            "общ текст вместо карта на всяка дейност."
        )

    if not template_available():
        warnings.append(
            "Няма образец — документът ще се генерира изцяло от AI вместо да "
            "се попълва стабилен образец."
        )
    else:
        for problem in template_problems():
            warnings.append("Образецът: " + problem)

    stale = document_indexer.stale_collections()
    if stale:
        warnings.append(
            "Индекс от по-стара схема на вграждане: "
            + ", ".join(stale)
            + ". Векторите са несравними с новите — търсенето връща по-слаби "
            "резултати БЕЗ да съобщава грешка. Преиндексирай (🔄 и 📥)."
        )

    if document_indexer.collection_count(config.COLLECTION_TENDER) == 0:
        warnings.append(
            "Няма индексирана тръжна документация — качи документите на "
            "поръчката в слот 1 и натисни 📥."
        )
        return warnings  # без поръчка останалите проверки нямат смисъл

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
# Входно интервю
# ---------------------------------------------------------------------------


def run_intake() -> intake.IntakeResult:
    """Класифицира качените тръжни документи и генерира въпросите (1 API call)."""
    documents = _load_documents(tender_files_path())
    if not documents:
        raise RuntimeError("Няма индексирана тръжна документация.")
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
    schedule_files_path().write_text(
        json.dumps([p.name for p in paths], ensure_ascii=False), encoding="utf-8"
    )
    return total, document_indexer.pop_warnings()


def schedule_files_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_schedule_files.json"


def _load_documents(files_json: Path) -> list[tuple[str, str]]:
    """[(име, текст), ...] за записаните файлове от processed/ md версиите."""
    if not files_json.exists():
        return []
    documents: list[tuple[str, str]] = []
    for name in json.loads(files_json.read_text(encoding="utf-8")):
        md_path = config.PROCESSED_DIR / f"{Path(name).stem}.md"
        if md_path.exists():
            documents.append((name, md_path.read_text(encoding="utf-8")))
    return documents


# ---------------------------------------------------------------------------
# Матрица на изискванията + Регистър на фактите (Tier 3)
# ---------------------------------------------------------------------------


def run_requirements_extraction() -> list[requirements_matrix.Requirement]:
    """Извлича изискванията от тръжните документи (API; ~$0.50–2 според обема)."""
    documents = _load_documents(tender_files_path())
    if not documents:
        raise RuntimeError("Няма индексирана тръжна документация.")
    return requirements_matrix.extract_all(documents)


def map_requirements(plan: list[Section]) -> requirements_matrix.CoverageReport:
    """Свързва изискванията с плана и връща отчет за покритието (1 API call)."""
    requirements = requirements_matrix.load()
    if not requirements:
        raise RuntimeError("Първо извлечи изискванията.")
    requirements = requirements_matrix.map_to_plan(requirements, plan)
    return requirements_matrix.coverage_report(requirements)


def propose_facts() -> list[facts_registry.Fact]:
    """AI предлага канонични факти от поръчката + графика (1 API call, ~$0.30)."""
    documents = _load_documents(tender_files_path()) + _load_documents(
        schedule_files_path()
    )
    if not documents:
        raise RuntimeError("Няма индексирани документи.")
    return facts_registry.propose(documents)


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


def _plan_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_plan.json"


# ---------------------------------------------------------------------------
# Образец
# ---------------------------------------------------------------------------


def template_path() -> Path:
    """Кой образец се ползва: работният за тази поръчка, иначе общият.

    Работният се сглобява от структурата, изведена за конкретната поръчка
    (Методика + Указания), от библиотеката блокове и от дейностите по графика.
    Общият `templates/obrazec_tp.docx` остава като резервен вариант, когато
    структура още не е извеждана.
    """
    working = assembly.working_template_path()
    return working if working.exists() else config.TEMPLATE_PATH


def template_available() -> bool:
    return template_path().exists()


def load_template():
    """Отваря образеца. Не се кешира — експертът може да го е сменил в Word."""
    return template.load(template_path())


# ---------------------------------------------------------------------------
# Структура и дейности за конкретната поръчка
# ---------------------------------------------------------------------------


def derive_structure(tender_text: str, feedback: str | None = None):
    """Извежда структурата от Методиката и Указанията и я записва."""
    sections, notes = structure.derive(
        tender_text,
        intake_context=intake.build_planner_context(),
        feedback=feedback,
    )
    structure.save(sections, notes)
    return sections, notes


def use_scheme(path: Path):
    """Резервен вариант: структура по схема от подадена оферта."""
    sections = structure.load_scheme(path)
    structure.save(sections, [f"Структурата е взета от {path.stem}, "
                              "не е изведена от документите на тази поръчка."])
    return sections


def extract_activities() -> list[activities_mod.Activity]:
    """Извлича дейностите от индексирания график/КСС и ги записва."""
    documents = _load_documents(schedule_files_path())
    found = activities_mod.extract(documents)
    activities_mod.save(found)
    return found


def build_working_template() -> tuple[Path, int, list[str]]:
    """Сглобява работния образец за тази поръчка.

    Returns:
        (път, брой слотове, предупреждения)
    """
    sections, _notes = structure.load()
    if not sections:
        raise ValueError(
            "Няма изведена структура. Първо натисни „Изведи структурата“ — "
            "тя идва от Методиката и Указанията на тази поръчка."
        )
    found = activities_mod.load()
    warnings = list(activities_mod.gaps(found))
    if any(s.per_activity for s in sections) and not found:
        warnings.append(
            "Има раздели, които се разгръщат по дейности, но дейности не са "
            "извличани — тези раздели ще получат по един общ слот вместо карта "
            "на дейност. Извлечи дейностите от графика/КСС."
        )
    path, slots = assembly.build_and_save(sections, found)
    problems = template.validate(template.load(path))
    return path, slots, warnings + problems


def template_problems() -> list[str]:
    """Проблеми в образеца — показват се, преди да се харчат пари."""
    if not template_available():
        return []
    try:
        return template.validate(load_template())
    except template.TemplateError as exc:
        return [str(exc)]


def template_context() -> str | None:
    """Пълният текст на образеца за писаря (кешираният префикс)."""
    if not template_available():
        return None
    try:
        return template.boilerplate_text(load_template())
    except template.TemplateError as exc:
        log.warning("Образецът не се чете (%s) — пише се без контекст", exc)
        return None


def cover_form_source() -> Path | None:
    """Файлът на възложителя, класифициран като образец на ТП.

    Входното интервю вече го разпознава (клас `obrazec_tp`) — тук само се
    намира на диска.
    """
    result = intake.load_result()
    names: list[str] = []
    if result is not None:
        names = [c.get("file", "") for c in result.classifications
                 if c.get("class") == "obrazec_tp"]
    if not names:
        path = tender_files_path()
        if path.exists():
            try:
                names = [n for n in json.loads(path.read_text(encoding="utf-8"))
                         if "образец" in n.lower()]
            except Exception:
                names = []
    for name in names:
        candidate = config.UPLOADS_DIR / "tender" / name
        if candidate.exists() and candidate.suffix.lower() == ".docx":
            return candidate
    return None


def export_cover_form(reports=None, mode: str = "draft") -> tuple[Path, list[str]]:
    """Попълва придружаващия образец и го сверява с предложението."""
    source = cover_form_source()
    if source is None:
        raise FileNotFoundError(
            "Не намирам образеца на възложителя (.docx) сред качените файлове. "
            "Качи го в слот 1 и пусни входното интервю."
        )
    import docx

    fields = cover_form.find_fields(docx.Document(str(source)))
    # само ОДОБРЕНИ факти — образецът носи ангажименти
    approved = [f for f in facts_registry.load() if f.approved]
    values = cover_form.suggest_values(fields, approved)
    proposal_text = "\n".join(r.written.text for r in (reports or []))
    return cover_form.export(source, values, proposal_text=proposal_text, mode=mode)


def _uncovered_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_plan_uncovered.json"


def load_uncovered() -> list[str]:
    """Показатели от методиката, за които планьорът не намери слот."""
    path = _uncovered_path()
    if not path.exists():
        return []
    try:
        return list(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        return []


def generate_plan(tender_text: str, feedback: str | None = None) -> list[Section]:
    uncovered: list[str] = []
    if template_available():
        # Структурата идва от образеца; планьорът решава само какво влиза в
        # всеки слот. Така планът не зависи от реда, в който са прочетени
        # документите — старата причина за нестабилни планове.
        slots = template.discover_slots(load_template())
        plan, uncovered = plan_within_slots(
            slots,
            tender_text,
            intake_context=intake.build_planner_context(),
            feedback=feedback,
        )
    else:
        plan = plan_proposal(
            tender_text,
            feedback=feedback,
            intake_context=intake.build_planner_context(),
        )
    _uncovered_path().write_text(
        json.dumps(uncovered, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    clear_checkpoints()  # нов план → старите checkpoint-и не важат
    _plan_path().write_text(
        json.dumps([vars(s) for s in plan], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    return plan


def load_plan() -> list[Section] | None:
    """Възстановява плана след рестарт на приложението (ако има)."""
    path = _plan_path()
    if not path.exists():
        return None
    try:
        return [Section(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Писане: validate + review loop
# ---------------------------------------------------------------------------


@dataclass
class SectionReport:
    written: WrittenSection
    issues: list[CitationIssue] = field(default_factory=list)
    revisions: int = 0
    sanitized_citations: int = 0
    warnings: list[str] = field(default_factory=list)  # приложимост и др.
    evidence: dict = field(default_factory=dict)  # {група: [{source,page,text}]}

    @property
    def verified(self) -> bool:
        """True само ако няма проблеми и никой цитат не е бил отхвърлен.

        warnings (приложимост на минали оферти) не блокират — те са за
        човешка преценка.
        """
        return not self.issues and self.sanitized_citations == 0


def _check(written: WrittenSection, retrieved) -> list[CitationIssue]:
    """Пълна проверка: детерминирана валидация на цитатите + AI reviewer."""
    issues = citation_checker.validate_citations(written.text, retrieved)
    issues += citation_checker.review_section(written, retrieved)
    return issues


def _serialize_evidence(retrieved) -> dict:
    return {
        group: [
            {"source": c.source, "page": c.page, "text": c.text,
             "score": round(c.score, 3),
             # непроменлив адрес на доказателството — преживява преименуване
             # на файла и разместване на страниците
             "chunk_id": getattr(c, "chunk_id", ""),
             "start": getattr(c, "start", None),
             "end": getattr(c, "end", None)}
            for c in chunks
        ]
        for group, chunks in retrieved.items()
    }


def write_one_section(section: Section) -> SectionReport:
    """Retrieve (+факти) → write (с изисквания) → (validate + review) →
    (revise)* → sanitize → предупреждения за приложимост."""
    retrieved = rag_retriever.retrieve_for_section(
        section.title, section.brief, section.required_sources
    )
    # одобрените канонични факти влизат като приоритетен източник
    facts_chunk = facts_registry.approved_facts_chunk()
    if facts_chunk is not None:
        retrieved = {"facts": [facts_chunk], **retrieved}

    # изискванията от матрицата, които този раздел трябва да покрие
    section_reqs = requirements_matrix.requirements_for_section(section.index)
    req_texts = [f"[{r.rtype}] {r.text}" for r in section_reqs] or None

    # целият образец като контекст — писарят вижда какво вече е казано в
    # документа, вместо да пише раздела на сляпо. Кешира се, затова не се
    # плаща наново за всеки слот.
    document_context = template_context() if section.slot_key else None

    written = write_section(section, retrieved, requirements=req_texts,
                            document_context=document_context)

    revisions = 0
    issues = _check(written, retrieved)
    while issues and revisions < config.MAX_REVISION_ROUNDS:
        feedback = citation_checker.format_feedback(issues)
        # първо кръпки (плаща се само поправеното), при провал — пълен rewrite
        patched = revise_with_patches(written, retrieved, feedback)
        if patched is not None:
            written = patched
        else:
            written = write_section(
                section, retrieved, previous_text=written.text,
                feedback=feedback, requirements=req_texts,
                document_context=document_context,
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
        warnings=citation_checker.applicability_warnings(written.text, retrieved),
        evidence=_serialize_evidence(retrieved),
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
        "warnings": report.warnings,
        "evidence": report.evidence,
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
            warnings=data.get("warnings", []),
            evidence=data.get("evidence", {}),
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
    started = time.monotonic()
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
    try:
        record_metrics(reports, wall_clock_seconds=time.monotonic() - started)
    except Exception as exc:  # метриките никога не бива да провалят рън
        log.warning("Метриките не се записаха: %s", exc)
    return reports, stop_message


def record_metrics(reports, wall_clock_seconds: float = 0.0):
    """Сглобява и записва метриките за рън; връща обекта за показване в UI."""
    boilerplate = None
    slots_total = 0
    if template_available():
        document = load_template()
        slots = template.discover_slots(document)
        slots_total = len(slots)
        # само стабилната част — редовете със слотове не се броят
        boilerplate = "\n".join(
            line
            for line in template.boilerplate_text(document).split("\n")
            if not line.startswith("[[SLOT:")
        )
    result = metrics.collect(
        reports,
        boilerplate_text=boilerplate,
        slots_total=slots_total,
        wall_clock_seconds=wall_clock_seconds,
    )
    metrics.save(result)
    return result


# ---------------------------------------------------------------------------
# Експорт
# ---------------------------------------------------------------------------


def export(
    reports: list[SectionReport],
    title: str = "Техническо предложение",
    metadata: dict | None = None,
    mode: str = "draft",
    approved_despite_issues: bool = False,
) -> tuple[Path, list[str]]:
    """Експортира DOCX.

    mode="draft": воден знак, цитати, приложение с проблеми.
    mode="clean": цитатите се премахват.

    Гейтовете НЕ блокират по подразбиране — неверифицираните раздели и
    непокритите изисквания се връщат като предупреждения и решението е на
    човека. С config.STRICT_EXPORT_GATE=1 се връща старото поведение
    (UnverifiedExportError), за да може гейтът да се включи per клиент.

    Returns:
        (път до файла, предупреждения за показване)
    """
    warnings: list[str] = []

    if mode == "clean" and not approved_despite_issues:
        unverified = [r for r in reports if not r.verified]
        if unverified:
            titles = ", ".join(
                f"{r.written.section.index}. {r.written.section.title}"
                for r in unverified[:5]
            )
            message = (
                f"{len(unverified)} неверифицирани раздела ({titles}...). "
                "Прегледай ги в работната версия."
            )
            if config.STRICT_EXPORT_GATE:
                raise export_docx.UnverifiedExportError(
                    "Чист експорт е блокиран: " + message
                )
            warnings.append(message)

        # покритие по матрицата на изискванията (ако е правена)
        requirements = requirements_matrix.load()
        if requirements:
            coverage = requirements_matrix.coverage_report(requirements)
            if coverage.blocks_clean_export:
                message = (
                    f"Изисквания БЕЗ назначен раздел в плана — "
                    f"{len(coverage.missing_mandatory)} задължителни, "
                    f"{len(coverage.missing_scored)} оценявани. Виж матрицата "
                    "на изискванията."
                )
                if config.STRICT_EXPORT_GATE:
                    raise export_docx.UnverifiedExportError(
                        "Чист експорт е блокиран: " + message
                    )
                warnings.append(message)

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    suffix = "chista" if mode == "clean" else "rabotna"
    out_path = config.OUTPUT_DIR / f"tehnichesko_predlozhenie_{suffix}_{stamp}.docx"

    # По образец, ако разделите са слотове и образецът е налице
    by_slot = {
        r.written.section.slot_key: r.written.text
        for r in reports
        if r.written.section.slot_key
    }
    if by_slot and template_available():
        path, template_warnings = export_docx.export_from_template(
            by_slot,
            template_path(),
            out_path,
            mode=mode,
            reports=reports,
        )
        return path, warnings + template_warnings

    path = export_docx.export_proposal(
        [r.written for r in reports],
        out_path,
        title=title,
        metadata=metadata,
        mode=mode,
        reports=reports,
    )
    return path, warnings
