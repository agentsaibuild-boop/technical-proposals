"""Section planner — чете тръжната документация и генерира план от раздели."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import anthropic_client, config

log = logging.getLogger(__name__)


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
    """Сглобява user съобщението за планера (отделено за тестове без API)."""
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


def plan_proposal(
    tender_summary: str,
    feedback: str | None = None,
    intake_context: str = "",
) -> list[Section]:
    """Генерира план за предложение въз основа на тръжна документация.

    Args:
        tender_summary: Текст/резюме на тръжната документация
        feedback: Опционална обратна връзка от потребителя за преработка на плана
        intake_context: Резултати от входното интервю (класификация + отговори)

    Returns:
        Списък от Section обекти, в реда на писане
    """
    user_message = build_planner_input(tender_summary, feedback, intake_context)

    raw = anthropic_client.complete(
        system=PLANNER_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
        max_tokens=config.PLANNER_MAX_TOKENS,
        temperature=0.2,
        role="planner",
    )

    # суровият отговор се пази — при проблем с парсването се дебъгва без нов API call
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (config.PROCESSED_DIR / "_plan_raw.txt").write_text(raw, encoding="utf-8")

    items, method = anthropic_client.extract_json_array_ex(raw)

    # Sanity checks — отрязан или подозрително къс план НЕ се приема мълчаливо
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

    sections: list[Section] = []
    for i, item in enumerate(items, start=1):
        sections.append(
            Section(
                index=i,  # преномерация — гарантирано уникални, последователни
                title=str(item.get("title", f"Раздел {i}")).strip(),
                brief=str(item.get("brief", "")).strip(),
                target_pages=float(item.get("target_pages", 2)),
                required_sources=list(item.get("required_sources", [])),
            )
        )
    log.info("План: %d раздела, общо %.0f страници",
             len(sections), sum(s.target_pages for s in sections))
    return sections
