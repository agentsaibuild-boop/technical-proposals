"""Assemble proposal sections into draft or clean DOCX output."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .proposal_writer import CITATION_RE, WrittenSection
from .requirements_matrix import REQUIREMENT_TAG_RE

log = logging.getLogger(__name__)

DRAFT_WATERMARK = "РАБОТНА ЧЕРНОВА — НЕ Е ЗА ПОДАВАНЕ"


class UnverifiedExportError(RuntimeError):
    """Raised when clean export is requested without required approval."""


def proposal_output_path(
    output_dir: Path,
    mode: str,
    *,
    now: datetime | None = None,
    unique_token: str | None = None,
) -> Path:
    """Return a collision-resistant proposal output path.

    The optional values make naming deterministic in tests. Production callers
    receive microsecond precision plus a random suffix, so rapid retries cannot
    overwrite an earlier export.
    """
    timestamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S_%f")
    token = unique_token or uuid4().hex[:8]
    suffix = "chista" if mode == "clean" else "rabotna"
    return output_dir / f"tehnichesko_predlozhenie_{suffix}_{timestamp}_{token}.docx"


def strip_citations(text: str) -> str:
    """Remove working citation and requirement tags and normalize whitespace."""
    text = CITATION_RE.sub("", text)
    text = REQUIREMENT_TAG_RE.sub("", text)
    text = re.sub(r"[ \t]+([.,;:!?])", r"\1", text)  # " ." → "."
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
    return text


def _setup_styles(document: Any) -> None:
    """Configure the formal Times New Roman document style."""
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


def _add_watermark_header(document: Any) -> None:
    """Add a draft watermark to every page header."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    for section in document.sections:
        para = section.header.paragraphs[0]
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = para.add_run(DRAFT_WATERMARK)
        run.bold = True
        run.font.size = Pt(11)
        run.font.color.rgb = RGBColor(0xB0, 0x30, 0x20)


def _add_title_page(
    document: Any,
    title: str,
    metadata: dict[str, Any] | None,
    draft: bool,
) -> None:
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


def _add_markdown_ish(document: Any, text: str) -> None:
    """Render the writer's limited Markdown headings and lists."""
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


def _add_issues_annex(document: Any, reports: list[Any]) -> None:
    """Append unresolved verification issues to draft output."""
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


def export_proposal(
    sections: list[WrittenSection],
    output_path: Path,
    title: str = "Техническо предложение",
    metadata: dict[str, Any] | None = None,
    mode: str = "draft",
    reports: list[Any] | None = None,
) -> Path:
    """Export proposal sections to a draft or clean DOCX file."""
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
