"""Export DOCX — сглобява всички раздели в един финален документ.

Два режима:
- "draft"  → РАБОТНА ЧЕРНОВА: воден знак на всяка страница, цитатите остават,
             приложение с неразрешените проблеми. Винаги позволен.
- "clean"  → ЧИСТА ВЕРСИЯ: работните цитати [източник: ...] са премахнати.
             Блокиран, докато има неверифицирани раздели (освен при изрично
             одобрение от потребителя — предава се от UI).
Плейсхолдерът [ИЗИСКВА ПРОВЕРКА] остава и в двата режима — той е видимата
задача за човека и не се маскира.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .proposal_writer import CITATION_RE, WrittenSection

log = logging.getLogger(__name__)

DRAFT_WATERMARK = "РАБОТНА ЧЕРНОВА — НЕ Е ЗА ПОДАВАНЕ"


class UnverifiedExportError(RuntimeError):
    """Чист експорт е поискан при неверифицирани раздели без изрично одобрение."""


def strip_citations(text: str) -> str:
    """Премахва работните цитати [източник: ...] и подрежда празните места."""
    text = CITATION_RE.sub("", text)
    text = re.sub(r"[ \t]+([.,;:!?])", r"\1", text)  # " ." → "."
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
    return text


def _setup_styles(document) -> None:
    """Официален стил с кирилица — Times New Roman, 12pt, justify."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    normal.paragraph_format.space_after = Pt(6)

    for level, size in (("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 12)):
        style = document.styles[level]
        style.font.name = "Times New Roman"
        style.font.size = Pt(size)


def _add_watermark_header(document) -> None:
    """Воден знак в колонтитула на всяка страница (draft режим)."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    for section in document.sections:
        para = section.header.paragraphs[0]
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = para.add_run(DRAFT_WATERMARK)
        run.bold = True
        run.font.size = Pt(11)
        run.font.color.rgb = RGBColor(0xB0, 0x30, 0x20)


def _add_title_page(document, title: str, metadata: dict | None, draft: bool) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    if draft:
        notice = document.add_paragraph()
        notice.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = notice.add_run(DRAFT_WATERMARK)
        run.bold = True
        run.font.size = Pt(14)
        run.font.color.rgb = RGBColor(0xB0, 0x30, 0x20)

    para = document.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = para.add_run(title)
    run.bold = True
    run.font.size = Pt(20)

    meta = dict(metadata or {})
    meta.setdefault("Дата", date.today().strftime("%d.%m.%Y"))
    for key, value in meta.items():
        p = document.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run(f"{key}: {value}")

    document.add_page_break()


@dataclass
class Block:
    """Единица съдържание от писаря, готова за поставяне в документа."""

    kind: str  # "heading" | "para" | "bullet" | "table"
    text: str = ""
    level: int = 2
    rows: list[list[str]] = field(default_factory=list)


_TABLE_ROW_RE = re.compile(r"^\|(.+)\|$")
_TABLE_SEP_RE = re.compile(r"^[\s|:-]+$")


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def iter_blocks(text: str):
    """Леко-markdown от писаря → типизирани блокове.

    Освен заглавия, абзаци и списъци разпознава и таблици с тръби:

        | Елемент | Обезпечаване |
        | --- | --- |
        | Срок | 4 календарни дни |

    Таблиците не са украса — в подадените оферти по една такава карта
    придружава ВСЯКА дейност (виж IMPROVEMENTS.md §0), затова писарят трябва
    да може да ги произвежда.
    """
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        if _TABLE_ROW_RE.match(stripped):
            rows: list[list[str]] = []
            while i < len(lines) and _TABLE_ROW_RE.match(lines[i].strip()):
                row = lines[i].strip()
                if not _TABLE_SEP_RE.match(row):  # разделителят на markdown
                    rows.append(_split_row(row))
                i += 1
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                yield Block(kind="table", rows=rows)
            continue

        if stripped.startswith("### "):
            yield Block(kind="heading", text=stripped[4:].strip(), level=3)
        elif stripped.startswith("## "):
            yield Block(kind="heading", text=stripped[3:].strip(), level=2)
        elif stripped.startswith("# "):
            yield Block(kind="heading", text=stripped[2:].strip(), level=1)
        elif stripped.startswith(("- ", "* ")):
            yield Block(kind="bullet", text=stripped[2:].strip())
        else:
            yield Block(kind="para", text=stripped)
        i += 1


def iter_markdown_blocks(text: str):
    """Съвместимост: (текст, име на стил) за пътищата, които не ползват таблици."""
    for block in iter_blocks(text):
        if block.kind == "table":
            for row in block.rows:
                yield " | ".join(row), "Normal"
        elif block.kind == "heading":
            yield block.text, "Normal"
        elif block.kind == "bullet":
            yield block.text, "List Bullet"
        else:
            yield block.text, "Normal"


def _style_heading(paragraph, level: int) -> None:
    """Заглавие в домашния стил: получер `Normal`, не стил „Heading".

    В нито един от подадените документи няма стил Heading — номерацията е
    ръчна („1.", „1.1.", „1.1.3."), а стилът е Normal. Комисията чете точно
    такъв документ и отклонението от него е излишен риск.
    """
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(10 if level <= 2 else 6)
    fmt.space_after = Pt(4)
    for run in paragraph.runs:
        run.bold = True
        if level == 1:
            run.font.size = Pt(13)


def _fill_table(table, rows: list[list[str]]) -> None:
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            cell = table.cell(r, c)
            cell.text = value
            if r == 0:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.bold = True


def render_blocks(document, text: str, insert_before=None) -> None:
    """Рендерира текста на писаря в документа — в края или на дадено място.

    `insert_before` е абзац (обикновено слот): всичко се вмъква пред него, с
    което се запазва обкръжението на образеца.
    """
    for block in iter_blocks(text):
        if block.kind == "table":
            if not block.rows:
                continue
            table = document.add_table(rows=len(block.rows),
                                       cols=len(block.rows[0]))
            _fill_table(table, block.rows)
            if insert_before is not None:
                insert_before._p.addprevious(table._tbl)
            # празен абзац след таблица — иначе две съседни таблици се сливат
            spacer = (insert_before.insert_paragraph_before("")
                      if insert_before is not None else document.add_paragraph(""))
            del spacer
            continue

        style = "List Bullet" if block.kind == "bullet" else None
        if insert_before is not None:
            paragraph = insert_before.insert_paragraph_before(block.text,
                                                              style=style)
        else:
            paragraph = document.add_paragraph(block.text, style=style)
        if block.kind == "heading":
            _style_heading(paragraph, block.level)


def _add_markdown_ish(document, text: str) -> None:
    """Рендерира леко-markdown текст от писаря в края на документа."""
    render_blocks(document, text)


def _add_issues_annex(document, reports) -> None:
    """Приложение в draft режима: какво не е верифицирано и защо."""
    problem_reports = [r for r in reports if not r.verified]
    if not problem_reports:
        return
    document.add_page_break()
    document.add_heading("ПРИЛОЖЕНИЕ: неразрешени проблеми (за преглед)", level=1)
    for report in problem_reports:
        document.add_heading(
            f"Раздел {report.written.section.index}: "
            f"{report.written.section.title}",
            level=2,
        )
        if report.sanitized_citations:
            document.add_paragraph(
                f"Отхвърлени невалидни цитата: {report.sanitized_citations} "
                "(заменени с [ИЗИСКВА ПРОВЕРКА])",
                style="List Bullet",
            )
        for issue in report.issues:
            document.add_paragraph(
                f"„{issue.quote}“ — {issue.reason}", style="List Bullet"
            )


def export_from_template(
    filled: dict[str, str],
    template_path: Path,
    output_path: Path,
    mode: str = "draft",
    reports=None,
) -> tuple[Path, list[str]]:
    """Попълва образеца и записва резултата.

    За разлика от `export_proposal`, тук документът НЕ се строи наново —
    отваря се образецът и в него се вмъква само генерираното. Стиловете,
    таблиците, номерацията и колонтитулите на образеца остават каквито са:
    отклонение от задължителна форма е риск от отхвърляне, който качеството
    на текста не компенсира.

    Args:
        filled: {ключ на слот: генериран текст}
        mode: "draft" (воден знак + цитати + приложение) или "clean"

    Returns:
        (път до файла, предупреждения — напр. непопълнени слотове)
    """
    from . import template as template_mod

    draft = mode != "clean"
    document = template_mod.load(template_path)

    problems = template_mod.validate(document)

    prepared = {
        key: (text if draft else strip_citations(text))
        for key, text in filled.items()
    }
    document, warnings = template_mod.fill(document, prepared)

    if draft:
        _add_watermark_header(document)
        if reports:
            _add_issues_annex(document, reports)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(output_path))
    log.info("Експортиран DOCX от образец (%s): %s (%d слота)",
             mode, output_path, len(prepared))
    return output_path, problems + warnings


def export_proposal(
    sections: list[WrittenSection],
    output_path: Path,
    title: str = "Техническо предложение",
    metadata: dict | None = None,
    mode: str = "draft",
    reports=None,
) -> Path:
    """Експортира разделите в DOCX.

    Args:
        mode: "draft" (воден знак + цитати + приложение с проблеми) или
              "clean" (цитатите премахнати; извиква се само след проверка
              на верификацията — виж chat_handler.export)
        reports: SectionReport списък (за приложението с проблеми в draft)
    """
    import docx

    draft = mode != "clean"
    document = docx.Document()
    _setup_styles(document)
    if draft:
        _add_watermark_header(document)
    _add_title_page(document, title, metadata, draft)

    all_sources: set[str] = set()
    for written in sections:
        document.add_heading(
            f"{written.section.index}. {written.section.title}", level=1
        )
        text = written.text if draft else strip_citations(written.text)
        _add_markdown_ish(document, text)
        all_sources.update(written.sources_used)

    if draft and all_sources:
        document.add_page_break()
        document.add_heading("Използвани източници", level=1)
        for source in sorted(all_sources):
            document.add_paragraph(source, style="List Bullet")

    if draft and reports:
        _add_issues_annex(document, reports)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(output_path))
    log.info("Експортиран DOCX (%s): %s (%d раздела)",
             mode, output_path, len(sections))
    return output_path
