"""Citation checker — fresh-context reviewer за нецитирани твърдения."""

from __future__ import annotations

from dataclasses import dataclass

from . import config
from .proposal_writer import WrittenSection


REVIEWER_SYSTEM_PROMPT = """Ти си независим reviewer на технически предложения.
Прочети текста и маркирай всяко твърдение, което съдържа специфична информация (число, срок, машина, материал, конкретен метод) и НЕ е придружено от цитат [източник: ...].

ПРАВИЛА:
1. НЕ оценявай качеството на писане — само проверявай за нецитирани факти
2. Не маркирай общи изречения от типа "Ще се използват добри практики"
3. Маркирай всяко конкретно число (напр. "3 м³/час", "2 дни", "30 МПа")
4. Маркирай всяко конкретно име на машина, материал, стандарт без цитат
5. Резултат: JSON масив от обекти {quote: "...", reason: "..."}
"""


@dataclass
class CitationIssue:
    quote: str
    reason: str


def review_section(written: WrittenSection) -> list[CitationIssue]:
    """Проверява раздел за нецитирани твърдения. Връща списък от проблеми."""
    raise NotImplementedError("TODO: Anthropic call (fresh context) + JSON parsing")


def is_section_clean(issues: list[CitationIssue]) -> bool:
    """True ако няма нецитирани твърдения."""
    return len(issues) == 0
