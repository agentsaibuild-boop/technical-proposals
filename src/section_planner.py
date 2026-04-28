"""Section planner — чете тръжната документация и генерира план от раздели."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config


@dataclass
class Section:
    index: int
    title: str
    brief: str
    target_pages: float
    required_sources: list[str] = field(default_factory=list)


PLANNER_SYSTEM_PROMPT = """Ти си експерт по строителни тръжни процедури в България.
Прочети тръжната документация и генерирай детайлен план за техническо предложение.

ПРАВИЛА:
1. Раздели по стандартите на ЦАИС (организация на работа, технология, контрол на качеството, безопасност, екология, ВиК, гаранция, и т.н.)
2. За всеки раздел посочи: заглавие, кратък brief (2-3 изречения), целеви брой страници, какви източници са нужни
3. Общо ~80 страници. Раздели колкото са нужни (обикновено 25-40)
4. НЕ измисляй раздели, които не са изискани от тръжната документация
5. Резултат: JSON масив от Section обекти
"""


def plan_proposal(tender_summary: str) -> list[Section]:
    """Генерира план за предложение въз основа на тръжна документация.

    Args:
        tender_summary: Кратко резюме на тръжната документация (от RAG)

    Returns:
        Списък от Section обекти, в реда на писане
    """
    raise NotImplementedError("TODO: Anthropic call + JSON parsing")
