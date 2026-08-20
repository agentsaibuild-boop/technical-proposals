"""Образецът — стабилният документ, в който AI попълва само променливото.

Модел на документа: DOCX, в който повечето текст е ЧОВЕШКИ и не се пипа
(„boilerplate“), а местата, които се различават от поръчка до поръчка, са
маркирани като слотове. Писарят получава пълния документ като контекст и
попълва един слот наведнъж.

Как се маркира слот: абзац със стил ``Slot`` и текст

    SLOT: <ключ> | <целеви страници> | <кратко указание към писаря>

Стил, а не ``{{ТОКЕН}}``: експертът редактира образеца в Word, а стилът се
чете машинно (``paragraph.style.name``). Ако някой изчисти стила по
невнимание, валидаторът съобщава ГЛАСНО при следващото пускане, вместо
слотът да стане обикновен текст и мълчаливо да изчезне от документа.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

SLOT_STYLE = "Slot"
SLOT_PREFIX = "SLOT:"

# SLOT: ключ | 2.5 | указание
_SLOT_RE = re.compile(
    r"^\s*SLOT:\s*(?P<key>[a-z0-9_]+)\s*(?:\|\s*(?P<pages>[0-9]+(?:[.,][0-9]+)?)\s*)?"
    r"(?:\|\s*(?P<brief>.*?)\s*)?$",
    re.IGNORECASE | re.DOTALL,
)

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class TemplateError(RuntimeError):
    """Образецът е неизползваем (липсва, счупен е, слотовете не се четат)."""


@dataclass
class Slot:
    key: str
    target_pages: float
    brief: str
    position: int  # индекс на абзаца в документа — за подредба и за попълване

    @property
    def target_chars(self) -> int:
        from . import config

        return int(self.target_pages * config.CHARS_PER_PAGE)


# ---------------------------------------------------------------------------
# Зареждане
# ---------------------------------------------------------------------------


def load(path: Path):
    """Отваря образеца. Хвърля TemplateError с обяснимо съобщение."""
    if not path.exists():
        raise TemplateError(
            f"Няма образец на {path}. Създай го със "
            "`python scripts/seed_template.py` или го постави ръчно."
        )
    import docx

    try:
        return docx.Document(str(path))
    except Exception as exc:
        raise TemplateError(f"Образецът {path.name} не се отваря: {exc}") from exc


def parse_slot_line(text: str) -> tuple[str, float, str] | None:
    """`SLOT: ключ | страници | указание` → (ключ, страници, указание)."""
    match = _SLOT_RE.match(text.strip())
    if not match:
        return None
    key = (match.group("key") or "").lower()
    if not _KEY_RE.match(key):
        return None
    raw_pages = (match.group("pages") or "1").replace(",", ".")
    try:
        pages = float(raw_pages)
    except ValueError:
        pages = 1.0
    return key, pages, (match.group("brief") or "").strip()


def discover_slots(document) -> list[Slot]:
    """Всички слотове в образеца, в реда на документа."""
    slots: list[Slot] = []
    for position, paragraph in enumerate(document.paragraphs):
        if _style_name(paragraph) != SLOT_STYLE:
            continue
        parsed = parse_slot_line(paragraph.text)
        if parsed is None:
            continue  # валидаторът ще го съобщи
        key, pages, brief = parsed
        slots.append(Slot(key=key, target_pages=pages, brief=brief,
                          position=position))
    return slots


def _style_name(paragraph) -> str:
    try:
        return paragraph.style.name or ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Валидация — гласният отказ вместо тихото изчезване
# ---------------------------------------------------------------------------


def validate(document, expected_keys: list[str] | None = None) -> list[str]:
    """Проблеми в образеца. Празен списък = образецът е годен."""
    problems: list[str] = []
    seen: dict[str, int] = {}

    for position, paragraph in enumerate(document.paragraphs, start=1):
        text = paragraph.text.strip()
        styled = _style_name(paragraph) == SLOT_STYLE

        if styled:
            parsed = parse_slot_line(text)
            if parsed is None:
                problems.append(
                    f"Абзац {position}: стил „{SLOT_STYLE}“, но редът не се чете "
                    f"като слот — очаква се „SLOT: ключ | страници | указание“, "
                    f"а е „{text[:60]}“."
                )
                continue
            key = parsed[0]
            if key in seen:
                problems.append(
                    f"Абзац {position}: слот „{key}“ се повтаря (вече е в "
                    f"абзац {seen[key]}). Ключовете трябва да са уникални — "
                    "иначе единият текст презаписва другия."
                )
            else:
                seen[key] = position
        elif text.upper().startswith(SLOT_PREFIX):
            # точно случаят, за който съществува валидаторът
            problems.append(
                f"Абзац {position}: изглежда като слот, но стилът е "
                f"„{_style_name(paragraph) or '—'}“, не „{SLOT_STYLE}“. "
                "Текстът ще влезе в документа дословно и слотът няма да се "
                "попълни. Приложи стил „Slot“ в Word."
            )

    if expected_keys is not None:
        missing = [k for k in expected_keys if k not in seen]
        unknown = [k for k in seen if k not in expected_keys]
        if missing:
            problems.append(
                "Слотове от манифеста, които липсват в образеца: "
                + ", ".join(sorted(missing))
            )
        if unknown:
            problems.append(
                "Слотове в образеца, които ги няма в манифеста: "
                + ", ".join(sorted(unknown))
            )

    return problems


# ---------------------------------------------------------------------------
# Контекст за писаря
# ---------------------------------------------------------------------------


def boilerplate_text(document) -> str:
    """Целият образец като текст, със слотовете като `[[SLOT: ключ]]`.

    Това е префиксът, който се кешира и се подава на писаря при ВСЕКИ слот —
    затова трябва да е байт-стабилен между извикванията (никакви дати,
    броячи или подредби, зависещи от речник).
    """
    lines: list[str] = []
    for paragraph in document.paragraphs:
        style = _style_name(paragraph)
        text = paragraph.text.strip()
        if style == SLOT_STYLE:
            parsed = parse_slot_line(text)
            if parsed is not None:
                lines.append(f"[[SLOT: {parsed[0]}]]")
                continue
        if not text:
            continue
        if style.startswith("Heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            lines.append("#" * int(level) + " " + text)
        elif style == "List Bullet":
            lines.append("- " + text)
        else:
            lines.append(text)
    return "\n\n".join(lines)


def to_markdown(document) -> str:
    """Огледалото за git — същото като boilerplate_text, но със заглавен ред.

    DOCX е двоичен за git: `git diff` не показва нищо. Огледалото се
    презаписва при всяко пускане и се комитва до образеца, за да има история
    на ТЕКСТА (кога и на какво се е сменила формулировка, която комисия е
    отхвърлила).
    """
    return (
        "<!-- Генерирано от scripts/mirror_template.py — не редактирай тук.\n"
        "     Източникът на истината е templates/obrazec_tp.docx. -->\n\n"
        + boilerplate_text(document)
        + "\n"
    )


# ---------------------------------------------------------------------------
# Попълване
# ---------------------------------------------------------------------------


def fill(document, filled: dict[str, str]) -> tuple[object, list[str]]:
    """Замества слотовете с генерирания текст ВЪТРЕ в образеца.

    Абзаците се вмъкват на мястото на слота (`insert_paragraph_before`) и
    слотът се премахва — така стиловете, таблиците, номерацията и
    колонтитулите наоколо остават непокътнати.

    Returns:
        (документът, предупреждения за непопълнени слотове)
    """
    from .export_docx import iter_markdown_blocks

    warnings: list[str] = []
    # обхожда се копие: списъкът с абзаци се променя при вмъкване
    for paragraph in list(document.paragraphs):
        if _style_name(paragraph) != SLOT_STYLE:
            continue
        parsed = parse_slot_line(paragraph.text)
        if parsed is None:
            continue
        key = parsed[0]
        text = filled.get(key)

        if not text:
            warnings.append(
                f"Слот „{key}“ е останал непопълнен — в документа влиза "
                "указанието към писаря вместо съдържание."
            )
            continue

        for content, style in iter_markdown_blocks(text):
            paragraph.insert_paragraph_before(content, style=style)
        _remove(paragraph)

    return document, warnings


def _remove(paragraph) -> None:
    element = paragraph._p
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def ensure_slot_style(document):
    """Създава стил ``Slot``, ако го няма (за новосъздадени образци)."""
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import Pt, RGBColor

    styles = document.styles
    try:
        return styles[SLOT_STYLE]
    except KeyError:
        pass

    style = styles.add_style(SLOT_STYLE, WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = styles["Normal"]
    font = style.font
    font.size = Pt(10)
    font.italic = True
    font.color.rgb = RGBColor(0x99, 0x66, 0x00)  # видимо различен от текста
    return style
