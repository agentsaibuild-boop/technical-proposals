"""Maintain approved canonical facts as a single source of project truth."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from . import anthropic_client, config
from .rag_retriever import RetrievedChunk
from .storage import delete_if_exists, read_json, write_json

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
    write_json(_path(), [asdict(f) for f in facts])


def load() -> list[Fact]:
    return [Fact(**item) for item in read_json(_path(), [])]


def clear() -> None:
    delete_if_exists(_path())


def parse_proposed(raw: str) -> list[Fact]:
    """Parse proposed facts as a deterministic offline boundary."""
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
    """Propose facts from documents for subsequent human approval."""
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
    """Return approved facts as a synthetic retrieval source."""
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
