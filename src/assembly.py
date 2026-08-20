"""Сглобява работния образец за КОНКРЕТНАТА поръчка.

Влизат три неща:
1. Структурата, изведена от Методиката и Указанията (`src/structure.py`) —
   тя определя кои раздели съществуват и в какъв ред.
2. Библиотеката от блокове, извлечена от подадени оферти
   (`templates/blocks/`) — стабилният текст, който вече е минал комисии.
3. Дейностите от графика и КСС (`src/activities.py`) — редовете, по които се
   разгръщат разделите за технология и последователност.

Излиза един DOCX със слотове — същият формат, който `src/template.py` вече
знае да валидира и попълва. Тоест механиката не се променя; сменя се само
откъде идва образецът: вместо един файл за всички поръчки — по един за всяка.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from . import config
from .activities import Activity
from .structure import RequiredSection
from .template import SLOT_STYLE, ensure_slot_style

log = logging.getLogger(__name__)

# Колко блока най-много се вграждат в един раздел — образецът е стабилна част,
# но не бива да залива раздела и да не остави какво да се напише за поръчката
MAX_BLOCKS_PER_SECTION = 6

_BLOCK_HEADING_RE = re.compile(r"^##\s+([a-z_]+-\d+)\s*$")
_COMMENT_RE = re.compile(r"^<!--.*-->$")


# ---------------------------------------------------------------------------
# Библиотеката от блокове
# ---------------------------------------------------------------------------


def blocks_dir() -> Path:
    return config.ROOT / "templates" / "blocks"


def load_blocks() -> dict[str, list[str]]:
    """{тема: [текст на блок]} от templates/blocks/*.md."""
    directory = blocks_dir()
    if not directory.exists():
        return {}

    library: dict[str, list[str]] = {}
    for path in sorted(directory.glob("*.md")):
        topic = path.stem
        texts: list[str] = []
        current: list[str] = []
        for line in path.read_text(encoding="utf-8").split("\n"):
            stripped = line.strip()
            if _BLOCK_HEADING_RE.match(stripped):
                if current:
                    texts.append(" ".join(current).strip())
                    current = []
                continue
            if not stripped or stripped.startswith("#") or _COMMENT_RE.match(stripped):
                continue
            current.append(stripped)
        if current:
            texts.append(" ".join(current).strip())
        if texts:
            library[topic] = texts
    return library


def select_blocks(section: RequiredSection, library: dict[str, list[str]],
                  used: set[str]) -> list[str]:
    """Блоковете за този раздел — по тема, без повторение между разделите."""
    chosen: list[str] = []
    for topic in (section.topics or ["obshto"]):
        for text in library.get(topic, []):
            if text in used:
                continue
            chosen.append(text)
            used.add(text)
            if len(chosen) >= MAX_BLOCKS_PER_SECTION:
                return chosen
    return chosen


# ---------------------------------------------------------------------------
# Сглобяване
# ---------------------------------------------------------------------------


def _heading(document, text: str, level: int):
    from docx.shared import Pt

    paragraph = document.add_paragraph(text)
    for run in paragraph.runs:
        run.bold = True
        if level == 1:
            run.font.size = Pt(13)
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(12 if level == 1 else 8)
    fmt.space_after = Pt(4)
    return paragraph


def _slot(document, key: str, pages: float, brief: str):
    return document.add_paragraph(
        f"SLOT: {key} | {round(pages, 2)} | {' '.join(brief.split())}",
        style=SLOT_STYLE,
    )


def _activity_brief(activity: Activity, section: RequiredSection) -> str:
    parts = [
        f"Опиши дейността „{activity.name}“ за тази поръчка: какво обхваща, "
        "как се изпълнява технологично, в каква последователност и как се "
        "приема."
    ]
    if activity.duration_days or activity.day_range:
        parts.append(
            f"Срокът по графика е {activity.duration_days} {activity.day_range}".strip()
            + " — цитирай източника, не го преизчислявай."
        )
    else:
        parts.append(
            f"Графикът не дава срок за нея — остави {config.CITATION_PLACEHOLDER}."
        )
    if activity.quantity:
        parts.append(f"Количество по КСС: {activity.quantity}.")
    parts.append(
        "Завърши с таблица във формат:\n"
        "| Елемент | Обезпечаване |\n| --- | --- |\n"
        "| Срок | ... |\n| Работна сила | ... |\n| Механизация и оборудване | ... |"
    )
    if section.criterion:
        parts.append(f"Разделът се оценява по показател: {section.criterion}.")
    return " ".join(parts)


def build(sections: list[RequiredSection], activities: list[Activity],
          library: dict[str, list[str]] | None = None,
          title: str = "ТЕХНИЧЕСКО ПРЕДЛОЖЕНИЕ ЗА ИЗПЪЛНЕНИЕ НА ПОРЪЧКАТА"):
    """Сглобява работния образец. Връща (документ, брой слотове)."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    library = load_blocks() if library is None else library
    document = docx.Document()

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    normal.paragraph_format.space_after = Pt(6)
    ensure_slot_style(document)

    heading = document.add_paragraph(title)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in heading.runs:
        run.bold = True
        run.font.size = Pt(15)
    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.add_run("за обществена поръчка с предмет:").italic = True
    slot_para = _slot(document, "predmet_poruchka", 0.2,
                      "Предметът на поръчката ДОСЛОВНО, както е обявен в ЦАИС.")
    slot_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    document.add_page_break()

    used_blocks: set[str] = set()
    slots = 1

    for section in sections:
        _heading(document, f"{section.number}. {section.title}", section.level)

        for text in select_blocks(section, library, used_blocks):
            document.add_paragraph(text)

        if section.per_activity and activities:
            # разделът се разгръща по дейности: по един слот на дейност
            per_activity_pages = max(
                0.3, section.target_pages / max(1, len(activities))
            )
            for activity in activities:
                _heading(
                    document,
                    f"{section.number}.{activity.index}. {activity.name}",
                    section.level + 1,
                )
                _slot(document, f"{section.key}_{activity.key}",
                      per_activity_pages, _activity_brief(activity, section))
                slots += 1
        else:
            brief = section.brief or (
                f"Съдържанието на раздел „{section.title}“ за тази поръчка."
            )
            if section.scored and section.criterion:
                brief += (f" Разделът се оценява по показател: {section.criterion} "
                          "— следвай терминологията на методиката.")
            _slot(document, section.key, section.target_pages, brief)
            slots += 1

    log.info("Работен образец: %d раздела, %d слота, %d вградени блока",
             len(sections), slots, len(used_blocks))
    return document, slots


def working_template_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_working_template.docx"


def build_and_save(sections: list[RequiredSection],
                   activities: list[Activity]) -> tuple[Path, int]:
    document, slots = build(sections, activities)
    path = working_template_path()
    document.save(str(path))
    log.info("Записан работен образец: %s", path)
    return path, slots
