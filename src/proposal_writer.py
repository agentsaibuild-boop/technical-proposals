"""Proposal writer — пише раздели един по един със strict citation prompt."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from . import anthropic_client, config
from .section_planner import Section
from .rag_retriever import RetrievedChunk

log = logging.getLogger(__name__)

# Името на файла може да съдържа запетаи (реални имена от ЦАИС) — lazy match
# до опционалното ", стр. N" в края. Споделя се с citation_checker.
CITATION_RE = re.compile(
    r"\[източник:\s*([^\]]+?)\s*(?:,\s*стр\.\s*(\d+))?\s*\]"
)

WRITER_SYSTEM_PROMPT = f"""Ти си експерт писар на технически предложения за строителни поръчки в България.

КРИТИЧНИ ПРАВИЛА (anti-халюцинация):
1. Пиши САМО факти, които се намират в подадените източници
2. След всеки абзац със специфична информация (числа, срокове, машини, материали) — добави цитат: [източник: <име_на_файл>, стр. <N>]
3. Цитирай САМО източници от подадения списък, с ТОЧНОТО име на файла и страницата, както са изписани в заглавието на откъса. НИКОГА не измисляй име на файл или номер на страница — всеки цитат се проверява машинно срещу списъка и невалидните се отхвърлят
4. Ако нямаш източник за конкретен факт — пиши {config.CITATION_PLACEHOLDER} вместо да измисляш
5. Минали оферти ползвай за стил и общи технологични описания. Конкретни стойности (срокове, количества, производителности) взимай приоритетно от текущата поръчка, графика, КСС или Регистъра на фактите; ако единственият източник е минала оферта, стойността подлежи на проверка за приложимост
6. Ако е подаден Регистър на фактите — неговите стойности ВАЖАТ при всяко противоречие с друг източник
7. Не добавяй раздели или подраздели извън тези, които са поискани
8. Стилът е официален, технически, но четим (не "вода")
9. Кирилица, български език, термини от ЗУТ/Наредба №2

СТРУКТУРА НА РАЗДЕЛА:
- Започни с кратко въведение (какво ще се описва)
- Развий темата с подточки, ако е нужно (## за подзаглавия, - за списъци)
- Завърши с кратък извод
- Целеви обем: {{target_pages}} страници (~{{target_chars}} символа)
"""

_GROUP_LABELS = {
    "facts": "РЕГИСТЪР НА ФАКТИТЕ (одобрени канонични стойности — с приоритет)",
    "tender": "ТЕКУЩА ТРЪЖНА ДОКУМЕНТАЦИЯ",
    "schedule": "ЛИНЕЕН ГРАФИК (срокове, ресурси, последователност)",
    "regulations": "НОРМАТИВНИ АКТОВЕ",
    "offers": "СТАРИ ОФЕРТИ (референция за стил и технология)",
}


@dataclass
class WrittenSection:
    section: Section
    text: str
    sources_used: list[str]
    placeholder_count: int


def _format_sources(retrieved: dict[str, list[RetrievedChunk]]) -> str:
    parts: list[str] = []
    for key, label in _GROUP_LABELS.items():
        chunks = retrieved.get(key) or []
        if not chunks:
            continue
        parts.append(f"=== {label} ===")
        for chunk in chunks:
            parts.append(f"{chunk.citation()}\n{chunk.text}\n")
    if not parts:
        parts.append("(няма намерени източници — използвай "
                     f"{config.CITATION_PLACEHOLDER} за всеки конкретен факт)")
    return "\n".join(parts)


def write_section(
    section: Section,
    retrieved: dict[str, list[RetrievedChunk]],
    previous_text: str | None = None,
    feedback: str | None = None,
    requirements: list[str] | None = None,
) -> WrittenSection:
    """Пише (или преработва) един раздел от предложението.

    Args:
        section: Спецификация на раздела (от section_planner)
        retrieved: Релевантни чанкове по колекция (от rag_retriever)
        previous_text: При ревизия — предишният текст на раздела
        feedback: При ревизия — забележките от citation_checker
        requirements: Изисквания от матрицата, които разделът ТРЯБВА да покрие

    Returns:
        WrittenSection с готов текст + метаданни
    """
    target_chars = int(section.target_pages * config.CHARS_PER_PAGE)
    system = WRITER_SYSTEM_PROMPT.format(
        target_pages=section.target_pages, target_chars=target_chars
    )

    user_parts = [
        f"РАЗДЕЛ {section.index}: {section.title}\n",
        f"BRIEF: {section.brief}\n\n",
    ]
    if requirements:
        user_parts.append(
            "ИЗИСКВАНИЯ ОТ ВЪЗЛОЖИТЕЛЯ, на които този раздел ТРЯБВА да "
            "отговори (всяко от тях трябва да е адресирано в текста):\n"
            + "\n".join(f"- {r}" for r in requirements)
            + "\n\n"
        )
    user_parts += [
        "ИЗТОЧНИЦИ:\n",
        _format_sources(retrieved),
    ]
    if previous_text and feedback:
        user_parts += [
            "\n\nТова е РЕВИЗИЯ. Предишен текст на раздела:\n\n",
            previous_text,
            "\n\nЗАБЕЛЕЖКИ ОТ REVIEWER (поправи всяка — добави цитат от източниците "
            f"или замени твърдението с {config.CITATION_PLACEHOLDER}):\n",
            feedback,
            "\n\nВърни пълния поправен текст на раздела.",
        ]
    else:
        user_parts.append("\n\nНапиши пълния текст на раздела.")

    text = anthropic_client.complete(
        system=system,
        messages=[{"role": "user", "content": "".join(user_parts)}],
        max_tokens=config.WRITER_MAX_TOKENS,
        temperature=0.3,
    ).strip()

    sources_used = sorted({m.group(1).strip() for m in CITATION_RE.finditer(text)})
    placeholder_count = text.count(config.CITATION_PLACEHOLDER)
    log.info(
        "Раздел %d: %d символа, %d източника, %d плейсхолдера",
        section.index, len(text), len(sources_used), placeholder_count,
    )
    return WrittenSection(
        section=section,
        text=text,
        sources_used=sources_used,
        placeholder_count=placeholder_count,
    )
