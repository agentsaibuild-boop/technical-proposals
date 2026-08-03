"""Citation checker — fresh-context reviewer за нецитирани твърдения."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from . import anthropic_client, config
from .proposal_writer import WrittenSection

log = logging.getLogger(__name__)

REVIEWER_SYSTEM_PROMPT = """Ти си независим reviewer на технически предложения.
Прочети текста и маркирай всяко твърдение, което съдържа специфична информация (число, срок, машина, материал, конкретен метод) и НЕ е придружено от цитат [източник: ...].

ПРАВИЛА:
1. НЕ оценявай качеството на писане — само проверявай за нецитирани факти
2. Не маркирай общи изречения от типа "Ще се използват добри практики"
3. Маркирай всяко конкретно число (напр. "3 м³/час", "2 дни", "30 МПа")
4. Маркирай всяко конкретно име на машина, материал, стандарт без цитат
5. Плейсхолдерът [ИЗИСКВА ПРОВЕРКА] е допустим — НЕ го маркирай като проблем
6. Отговори САМО с JSON масив (може и празен []), без друг текст.
   Всеки елемент: {"quote": "<точният проблемен цитат от текста>", "reason": "<защо е проблем>"}
"""


@dataclass
class CitationIssue:
    quote: str
    reason: str


def review_section(written: WrittenSection) -> list[CitationIssue]:
    """Проверява раздел за нецитирани твърдения (fresh context — reviewer-ът
    вижда само текста, не и източниците/контекста на писаря)."""
    raw = anthropic_client.complete(
        system=REVIEWER_SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": (
                    f"ТЕКСТ ЗА ПРОВЕРКА (раздел „{written.section.title}“):\n\n"
                    f"{written.text}"
                ),
            }
        ],
        max_tokens=config.REVIEWER_MAX_TOKENS,
        temperature=0.0,
    )

    try:
        items = anthropic_client.extract_json_array(raw)
    except ValueError:
        log.warning("Reviewer върна непарсваем отговор — приемам 0 проблема")
        return []

    issues = [
        CitationIssue(quote=str(i.get("quote", "")), reason=str(i.get("reason", "")))
        for i in items
        if i.get("quote")
    ]
    log.info("Раздел %d: %d проблема с цитати", written.section.index, len(issues))
    return issues


def is_section_clean(issues: list[CitationIssue]) -> bool:
    """True ако няма нецитирани твърдения."""
    return len(issues) == 0


def format_feedback(issues: list[CitationIssue]) -> str:
    """Форматира проблемите като feedback за ревизия от писаря."""
    return "\n".join(f"- „{i.quote}“ — {i.reason}" for i in issues)
