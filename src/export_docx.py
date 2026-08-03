"""Export DOCX — сглобява всички раздели в един финален документ."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from .proposal_writer import WrittenSection

log = logging.getLogger(__name__)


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


def _add_title_page(document, title: str, metadata: dict | None) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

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


def _add_markdown_ish(document, text: str) -> None:
    """Рендерира леко-markdown текст от писаря: ##/### заглавия, - списъци."""
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        if stripped.startswith("### "):
            document.add_heading(stripped[4:].strip(), level=3)
        elif stripped.startswith("## "):
            document.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("# "):
            document.add_heading(stripped[2:].strip(), level=2)
        elif stripped.startswith(("- ", "* ")):
            document.add_paragraph(stripped[2:].strip(), style="List Bullet")
        else:
            document.add_paragraph(stripped)


def export_proposal(
    sections: list[WrittenSection],
    output_path: Path,
    title: str = "Техническо предложение",
    metadata: dict | None = None,
) -> Path:
    """Експортира готовите раздели в DOCX.

    Args:
        sections: Готовите раздели в реда на писане
        output_path: Път до изходния .docx файл
        title: Заглавие на документа
        metadata: Допълнителни метаданни (възложител, поръчка №, дата)

    Returns:
        Път до създадения файл
    """
    import docx

    document = docx.Document()
    _setup_styles(document)
    _add_title_page(document, title, metadata)

    all_sources: set[str] = set()
    for written in sections:
        document.add_heading(
            f"{written.section.index}. {written.section.title}", level=1
        )
        _add_markdown_ish(document, written.text)
        all_sources.update(written.sources_used)

    if all_sources:
        document.add_page_break()
        document.add_heading("Използвани източници", level=1)
        for source in sorted(all_sources):
            document.add_paragraph(source, style="List Bullet")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(output_path))
    log.info("Експортиран DOCX: %s (%d раздела)", output_path, len(sections))
    return output_path
