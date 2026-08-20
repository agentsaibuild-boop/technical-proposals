"""Build a structured proposal plan from tender documents."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

from . import anthropic_client, config

log = logging.getLogger(__name__)

VALID_REQUIRED_SOURCES = {"offers", "regulations", "tender", "schedule"}


@dataclass
class Section:
    index: int
    title: str
    brief: str
    target_pages: float
    required_sources: list[str] = field(default_factory=list)


PLANNER_SYSTEM_PROMPT = """Ти си експерт по строителни тръжни процедури в България.
Прочети тръжната документация и генерирай детайлен план за техническо предложение.

КЛЮЧОВО — откъде идва структурата на плана (по приоритет):
1. Изискванията към СЪДЪРЖАНИЕТО на Техническото предложение — най-често са в
   Документацията/Указанията към участниците или в описан Образец, НЕ в
   Техническата спецификация. Ако такъв документ е подаден, следвай неговата
   структура точно — това е, което комисията проверява.
2. Методиката за оценка на офертите — ако е подадена, всеки оценяван
   елемент/показател ТРЯБВА да има раздел, който му отговаря. Тя определя
   къде се печелят точки.
3. Техническата спецификация — определя обхвата на дейностите и технологиите,
   които разделите описват съдържателно.

ПРАВИЛА:
1. Ако липсват изисквания за структура, ползвай стандартите на ЦАИС (организация на работа, технология, контрол на качеството, безопасност, екология, ВиК, гаранция, и т.н.)
2. За всеки раздел посочи: заглавие, кратък brief (2-3 изречения), целеви брой страници, какви източници са нужни
3. Общо ~80 страници. Раздели колкото са нужни (обикновено 25-40)
4. НЕ измисляй раздели, които не са изискани от тръжната документация
5. Отговори САМО с JSON масив, без друг текст. Всеки елемент е обект с точно тези ключове:
   {"index": <int, от 1>, "title": "<заглавие>", "brief": "<2-3 изречения>",
    "target_pages": <float>, "required_sources": ["offers"|"regulations"|"tender"|"schedule", ...]}
"""


def build_planner_input(
    tender_summary: str,
    feedback: str | None = None,
    intake_context: str = "",
) -> str:
    """Build the planner user message as a deterministic offline step."""
    if len(tender_summary) > config.PLANNER_CONTEXT_CHARS:
        log.warning(
            "Тръжната документация е %d символа — подавам първите %d",
            len(tender_summary),
            config.PLANNER_CONTEXT_CHARS,
        )
        tender_summary = tender_summary[: config.PLANNER_CONTEXT_CHARS]

    user_parts: list[str] = []
    if intake_context:
        user_parts.append(intake_context + "\n\n")
    user_parts += [
        "ТРЪЖНА ДОКУМЕНТАЦИЯ:\n\n",
        tender_summary,
        "\n\nГенерирай плана като JSON масив.",
    ]
    if feedback:
        user_parts.append(
            f"\n\nОБРАТНА ВРЪЗКА ОТ ПОТРЕБИТЕЛЯ (задължително я отрази):\n{feedback}"
        )
    return "".join(user_parts)


def parse_plan_items(items: list[dict]) -> list[Section]:
    """Normalize a model response into a safe, sequential section plan."""
    sections: list[Section] = []
    for index, item in enumerate(items, start=1):
        raw_pages = item.get("target_pages", 2)
        try:
            target_pages = float(raw_pages)
        except (TypeError, ValueError):
            target_pages = 2.0
        if not math.isfinite(target_pages) or target_pages <= 0:
            target_pages = 2.0
        raw_sources = item.get("required_sources", [])
        sources = raw_sources if isinstance(raw_sources, list) else []
        sections.append(
            Section(
                index=index,
                title=str(item.get("title") or f"Раздел {index}").strip(),
                brief=str(item.get("brief") or "").strip(),
                target_pages=target_pages,
                required_sources=list(dict.fromkeys(
                    source for source in sources
                    if isinstance(source, str) and source in VALID_REQUIRED_SOURCES
                )),
            )
        )
    return sections


def plan_proposal(
    tender_summary: str,
    feedback: str | None = None,
    intake_context: str = "",
) -> list[Section]:
    """Generate an ordered proposal plan from tender text and intake context."""
    user_message = build_planner_input(tender_summary, feedback, intake_context)

    raw = anthropic_client.complete(
        system=PLANNER_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
        max_tokens=config.PLANNER_MAX_TOKENS,
        temperature=0.2,
        role="planner",
    )

    # Persist the raw response so parse failures can be debugged without another API call.
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (config.PROCESSED_DIR / "_plan_raw.txt").write_text(raw, encoding="utf-8")

    items, method = anthropic_client.extract_json_array_ex(raw)

    # Do not silently accept a truncated or suspiciously short plan.
    if method == "truncated" or anthropic_client.last_meta.get("truncated"):
        raise ValueError(
            f"Планът е отрязан по max_tokens ({len(items)} раздела се парснаха). "
            "Не се приема непълен план — увеличи PLANNER_MAX_TOKENS в config.py "
            "и опитай отново."
        )
    if len(items) < config.MIN_PLAN_SECTIONS:
        raise ValueError(
            f"Планът има само {len(items)} раздела (минимум "
            f"{config.MIN_PLAN_SECTIONS}) — вероятно е непълен. Суровият отговор "
            "е в processed/_plan_raw.txt."
        )

    sections = parse_plan_items(items)
    log.info("План: %d раздела, общо %.0f страници",
             len(sections), sum(s.target_pages for s in sections))
    return sections
