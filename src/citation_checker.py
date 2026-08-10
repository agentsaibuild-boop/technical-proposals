"""Citation checker — детерминирана валидация на цитати + AI reviewer.

Два слоя проверка на всеки раздел:
1. validate_citations() — детерминирана: всеки цитат [източник: X, стр. N]
   трябва да сочи РЕАЛНО подаден на писаря чанк (файл + страница). Измислен
   източник или страница = проблем. Не струва API заявка.
2. review_section() — AI reviewer, който вижда текста И източниците, и маркира
   твърдения без цитат или неподкрепени от посочения източник.
   Fail-closed: ако проверката се провали (непарсваем отговор), разделът се
   маркира като НЕВЕРИФИЦИРАН, а не като чист.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from . import anthropic_client, config
from .proposal_writer import WrittenSection
from .rag_retriever import RetrievedChunk

log = logging.getLogger(__name__)

# [източник: файл] или [източник: файл, стр. N] — споделен с proposal_writer;
# имената на файлове могат да съдържат запетаи (реални имена от ЦАИС)
from .proposal_writer import CITATION_RE  # noqa: E402  (след другите импорти)

REVIEWER_SYSTEM_PROMPT = """Ти си независим reviewer на технически предложения.
Получаваш ТЕКСТ и списък ИЗТОЧНИЦИ (точните откъси, подадени на писаря).
Маркирай всяко твърдение, което:
а) съдържа специфична информация (число, срок, машина, материал, стандарт, конкретен метод) БЕЗ цитат [източник: ...], ИЛИ
б) има цитат, но посоченият откъс НЕ подкрепя твърдението (казва друго или изобщо не споменава фактa).

ПРАВИЛА:
1. НЕ оценявай качеството на писане — само фактите и цитатите
2. Не маркирай общи изречения от типа "Ще се използват добри практики"
3. Плейсхолдерът [ИЗИСКВА ПРОВЕРКА] е допустим — НЕ го маркирай като проблем
4. Отговори САМО с JSON масив (може и празен []), без друг текст.
   Всеки елемент: {"quote": "<точният проблемен цитат от текста>", "reason": "<защо е проблем>"}
"""

REVIEWER_FAILED_QUOTE = "(проверката се провали)"


@dataclass
class CitationIssue:
    quote: str
    reason: str


# ---------------------------------------------------------------------------
# Слой 1 — детерминирана валидация (без API)
# ---------------------------------------------------------------------------


def _normalize(name: str) -> str:
    return name.strip().lower()


def allowed_citations(
    retrieved: dict[str, list[RetrievedChunk]],
) -> dict[str, set[int | None]]:
    """{нормализирано име на файл: {позволени страници}} от подадените чанкове."""
    allowed: dict[str, set[int | None]] = {}
    for chunks in retrieved.values():
        for chunk in chunks:
            allowed.setdefault(_normalize(chunk.source), set()).add(chunk.page)
    return allowed


def validate_citations(
    text: str,
    retrieved: dict[str, list[RetrievedChunk]],
) -> list[CitationIssue]:
    """Проверява, че всеки цитат сочи реално подаден източник и страница."""
    allowed = allowed_citations(retrieved)
    issues: list[CitationIssue] = []
    for match in CITATION_RE.finditer(text):
        source_raw, page_raw = match.group(1), match.group(2)
        key = _normalize(source_raw)
        if key not in allowed:
            issues.append(
                CitationIssue(
                    quote=match.group(0),
                    reason=(
                        f"Източникът „{source_raw}“ НЕ е сред подадените материали "
                        "— вероятно е измислен. Цитирай само от списъка с източници."
                    ),
                )
            )
            continue
        pages = allowed[key]
        has_paged_chunks = any(p is not None for p in pages)
        if page_raw is not None:
            page = int(page_raw)
            if page not in pages:
                issues.append(
                    CitationIssue(
                        quote=match.group(0),
                        reason=(
                            f"Страница {page} от „{source_raw}“ не е сред подадените "
                            f"откъси (позволени: {sorted(p for p in pages if p is not None)}). "
                            "Използвай страницата от цитата на откъса."
                        ),
                    )
                )
        elif has_paged_chunks:
            # източник със страници, цитиран без страница → непроследим цитат
            issues.append(
                CitationIssue(
                    quote=match.group(0),
                    reason=(
                        f"Цитатът към „{source_raw}“ е без страница, а откъсите от "
                        "този файл имат страници. Добави ', стр. N' с точната "
                        "страница от цитата на откъса."
                    ),
                )
            )
    return issues


def sanitize_citations(
    text: str,
    retrieved: dict[str, list[RetrievedChunk]],
) -> tuple[str, int]:
    """Заменя невалидните цитати с плейсхолдера (последна защита, fail-closed).

    Returns:
        (текст, брой заменени цитата)
    """
    allowed = allowed_citations(retrieved)
    replaced = 0

    def _sub(match: re.Match) -> str:
        nonlocal replaced
        key = _normalize(match.group(1))
        page_raw = match.group(2)
        if key in allowed:
            pages = allowed[key]
            has_paged_chunks = any(p is not None for p in pages)
            if page_raw is not None:
                if int(page_raw) in pages:
                    return match.group(0)
            elif not has_paged_chunks:
                # източник без страници (DOCX/XLSX) — цитат без страница е ОК
                return match.group(0)
        replaced += 1
        return config.CITATION_PLACEHOLDER

    return CITATION_RE.sub(_sub, text), replaced


# ---------------------------------------------------------------------------
# Слой 2 — AI reviewer (fresh context + източниците)
# ---------------------------------------------------------------------------


def _format_sources_for_review(
    retrieved: dict[str, list[RetrievedChunk]],
) -> str:
    parts: list[str] = []
    for chunks in retrieved.values():
        for chunk in chunks:
            parts.append(f"{chunk.citation()}\n{chunk.text}\n")
    return "\n".join(parts) if parts else "(няма източници)"


def review_section(
    written: WrittenSection,
    retrieved: dict[str, list[RetrievedChunk]],
) -> list[CitationIssue]:
    """AI проверка на раздел: нецитирани или неподкрепени твърдения.

    Fail-closed: непарсваем отговор → връща проблем "(проверката се провали)",
    т.е. разделът НЕ се счита за верифициран.
    """
    try:
        raw = anthropic_client.complete(
            system=REVIEWER_SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"ИЗТОЧНИЦИ:\n\n{_format_sources_for_review(retrieved)}\n\n"
                        f"ТЕКСТ ЗА ПРОВЕРКА (раздел „{written.section.title}“):\n\n"
                        f"{written.text}"
                    ),
                }
            ],
            max_tokens=config.REVIEWER_MAX_TOKENS,
            temperature=0.0,
            role="reviewer",
        )
    except anthropic_client.BudgetExceededError:
        raise
    except Exception as exc:
        log.error("Reviewer API грешка: %s", exc)
        return [
            CitationIssue(
                quote=REVIEWER_FAILED_QUOTE,
                reason=f"Reviewer заявката се провали ({exc}) — разделът не е верифициран",
            )
        ]

    try:
        items = anthropic_client.extract_json_array(raw)
    except ValueError:
        log.warning("Reviewer върна непарсваем отговор — разделът НЕ е верифициран")
        return [
            CitationIssue(
                quote=REVIEWER_FAILED_QUOTE,
                reason="Отговорът на reviewer-а не можа да се парсне — разделът не е верифициран",
            )
        ]

    issues = [
        CitationIssue(quote=str(i.get("quote", "")), reason=str(i.get("reason", "")))
        for i in items
        if i.get("quote")
    ]
    log.info("Раздел %d: %d проблема от reviewer", written.section.index, len(issues))
    return issues


_NUMBER_RE = re.compile(r"\d")


def applicability_warnings(
    text: str,
    retrieved: dict[str, list[RetrievedChunk]],
) -> list[str]:
    """Предупреждения за конкретни стойности, цитирани към МИНАЛИ оферти.

    По ревюто: стойност от друга оферта (производителност, срок, количество)
    може да е невалидна за текущия обект. Не блокира — маркира за човешка
    проверка на приложимостта.
    """
    offer_sources = {
        _normalize(c.source) for c in retrieved.get("offers", [])
    }
    if not offer_sources:
        return []
    warnings: list[str] = []
    for match in CITATION_RE.finditer(text):
        if _normalize(match.group(1)) not in offer_sources:
            continue
        context = text[max(0, match.start() - 180) : match.start()]
        if _NUMBER_RE.search(context):
            snippet = context.strip()[-90:].replace("\n", " ")
            warnings.append(
                f"Стойност от минала оферта — провери приложимостта за "
                f"текущия обект: „…{snippet}“"
            )
    return warnings


def is_section_clean(issues: list[CitationIssue]) -> bool:
    """True ако няма нецитирани/неподкрепени твърдения."""
    return len(issues) == 0


def format_feedback(issues: list[CitationIssue]) -> str:
    """Форматира проблемите като feedback за ревизия от писаря."""
    return "\n".join(f"- „{i.quote}“ — {i.reason}" for i in issues)
