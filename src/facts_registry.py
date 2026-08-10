"""Регистър на каноничните факти — един източник на истина за проекта.

Фактите (срокове, персонал, машини, количества, производителности, стандарти,
гаранции), които всички раздели трябва да ползват ЕДНАКВО. Адресира проблема
„раздел 3 казва 120 дни, раздел 18 — 150 дни“.

Работен цикъл:
1. propose() — AI предлага факти от текущата поръчка + график + КСС (API call)
2. Потребителят преглежда/редактира/одобрява в UI
3. Одобрените факти влизат във всеки раздел като синтетичен източник
   „Регистър на фактите“ — цитируем и валидируем като всеки друг

Пази се в processed/_facts.json.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from . import anthropic_client, config
from .rag_retriever import RetrievedChunk

log = logging.getLogger(__name__)

FACT_CATEGORIES = (
    "срок", "персонал", "машина", "материал", "количество",
    "производителност", "стандарт", "гаранция", "подизпълнител", "друго",
)

REGISTRY_SOURCE_NAME = "Регистър на фактите"

PROPOSE_SYSTEM_PROMPT = f"""Ти си експерт по строителни обществени поръчки.
От подадените документи (тръжна документация, линеен график, КСС) извлечи
КАНОНИЧНИТЕ ФАКТИ на проекта — стойностите, които всички раздели на
техническото предложение трябва да ползват еднакво.

ПРАВИЛА:
1. category: една от {", ".join(FACT_CATEGORIES)}
2. name: кратко име (напр. "Срок за изпълнение", "Дължина водопровод")
3. value: точната стойност С мерната единица
4. source: документът и мястото, откъдето идва
5. Само факти с ясна стойност в документите — НЕ предполагай
6. Отговори САМО с JSON масив:
   [{{"category": "...", "name": "...", "value": "...", "source": "..."}}]
"""


@dataclass
class Fact:
    category: str
    name: str
    value: str
    source: str
    approved: bool = False


def _path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_facts.json"


def save(facts: list[Fact]) -> None:
    _path().write_text(
        json.dumps([asdict(f) for f in facts], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )


def load() -> list[Fact]:
    path = _path()
    if not path.exists():
        return []
    try:
        return [Fact(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
    except Exception:
        return []


def clear() -> None:
    if _path().exists():
        _path().unlink()


def parse_proposed(raw: str) -> list[Fact]:
    """Парсва предложените факти (отделено за тестове без API)."""
    items = anthropic_client.extract_json_array(raw)
    facts: list[Fact] = []
    for item in items:
        name = str(item.get("name", "")).strip()
        value = str(item.get("value", "")).strip()
        if not name or not value:
            continue
        category = str(item.get("category", "друго")).strip().lower()
        if category not in FACT_CATEGORIES:
            category = "друго"
        facts.append(
            Fact(
                category=category,
                name=name,
                value=value,
                source=str(item.get("source", "")).strip(),
                approved=False,
            )
        )
    return facts


def propose(documents: list[tuple[str, str]],
            max_chars_per_doc: int = 40_000) -> list[Fact]:
    """AI предлага факти от документите (1 API call). Изисква човешко одобрение."""
    parts = [
        f"=== {name} ===\n{text[:max_chars_per_doc]}\n"
        for name, text in documents
    ]
    raw = anthropic_client.complete(
        system=PROPOSE_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": "\n".join(parts)}],
        max_tokens=6000,
        temperature=0.1,
        role="planner",
    )
    facts = parse_proposed(raw)
    save(facts)
    log.info("Предложени факти: %d (чакат одобрение)", len(facts))
    return facts


def approved_facts_chunk() -> RetrievedChunk | None:
    """Одобрените факти като синтетичен източник за писане.

    Влиза в retrieved-контекста на всеки раздел → писарят може да цитира
    [източник: Регистър на фактите], а валидацията го приема като валиден
    източник без страници.
    """
    approved = [f for f in load() if f.approved]
    if not approved:
        return None
    lines = [
        f"- {f.name}: {f.value} ({f.category}; произход: {f.source})"
        for f in approved
    ]
    return RetrievedChunk(
        text=(
            "КАНОНИЧНИ ФАКТИ НА ПРОЕКТА (одобрени от потребителя — при "
            "противоречие с друг източник ВАЖАТ ТЕЗИ стойности):\n"
            + "\n".join(lines)
        ),
        source=REGISTRY_SOURCE_NAME,
        page=None,
        score=1.0,
    )
