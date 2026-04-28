"""Proposal writer — пише раздели един по един със strict citation prompt."""

from __future__ import annotations

from dataclasses import dataclass

from . import config
from .section_planner import Section
from .rag_retriever import RetrievedChunk


WRITER_SYSTEM_PROMPT = f"""Ти си експерт писар на технически предложения за строителни поръчки в България.

КРИТИЧНИ ПРАВИЛА (anti-халюцинация):
1. Пиши САМО факти, които се намират в подадените източници
2. След всеки абзац със специфична информация (числа, срокове, машини, материали) — добави цитат: [източник: <име_на_файл>, стр. <N>]
3. Ако нямаш източник за конкретен факт — пиши {config.CITATION_PLACEHOLDER} вместо да измисляш
4. Не добавяй раздели или подраздели извън тези, които са поискани
5. Стилът е официален, технически, но четим (не "вода")
6. Кирилица, български език, термини от ЗУТ/Наредба №2

СТРУКТУРА НА РАЗДЕЛА:
- Започни с кратко въведение (какво ще се описва)
- Развий темата с подточки, ако е нужно
- Завърши с кратък извод
- Целеви обем: {{target_pages}} страници (~{{target_chars}} символа)
"""


@dataclass
class WrittenSection:
    section: Section
    text: str
    sources_used: list[str]
    placeholder_count: int


def write_section(
    section: Section,
    retrieved: dict[str, list[RetrievedChunk]],
) -> WrittenSection:
    """Пише един раздел от предложението.

    Args:
        section: Спецификация на раздела (от section_planner)
        retrieved: Релевантни чанкове по колекция (от rag_retriever)

    Returns:
        WrittenSection с готов текст + метаданни
    """
    raise NotImplementedError("TODO: Anthropic call + extract sources/placeholders")
