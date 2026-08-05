"""Матрица на изискванията (compliance matrix) — централният обект на Tier 3.

Работен цикъл:
1. extract_all() — извлича атомарни изисквания от всеки тръжен документ
   поотделно (решава и проблема „планерът вижда само началото“), с източник,
   локация, тип (mandatory/scored/informational) и тежест.
2. map_to_plan() — свързва всяко изискване с раздел(и) от одобрения план.
3. coverage_report() — машинно проверим отговор на въпроса „покрихме ли
   всичко, което комисията ще оценява?“.
4. Чистият експорт се блокира при непокрито mandatory/scored изискване
   (виж chat_handler.export).

Всичко се пази в processed/_requirements.json и оцелява рестарт.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import anthropic_client, config

log = logging.getLogger(__name__)

REQUIREMENT_TYPES = ("mandatory", "scored", "informational")

EXTRACT_SYSTEM_PROMPT = """Ти си експерт по строителни обществени поръчки в България.
Извлечи ВСИЧКИ изисквания от подадения тръжен документ като атомарни единици.

ПРАВИЛА:
1. Едно изискване = едно проверимо твърдение (не групирай)
2. type: "mandatory" (задължително — „трябва“, „задължително“, отстраняване при
   неизпълнение), "scored" (носи точки по методиката) или "informational"
3. weight: точките по методиката, ако са посочени (иначе null)
4. location: страница/раздел, откъдето идва (напр. "стр. 12" или "т. 3.2")
5. text: изискването с ТОЧНИТЕ думи на възложителя (съкратено до 1-2 изречения)
6. Отговори САМО с JSON масив:
   [{"text": "...", "type": "mandatory|scored|informational",
     "weight": <число или null>, "location": "..."}]
"""

MAP_SYSTEM_PROMPT = """Ти си експерт по строителни тръжни процедури.
Получаваш списък ИЗИСКВАНИЯ и списък РАЗДЕЛИ от план на техническо предложение.
За всяко изискване посочи кои раздели го покриват (по индекс).

ПРАВИЛА:
1. Едно изискване може да се покрива от няколко раздела
2. Ако НИКОЙ раздел не го покрива — върни празен списък за него (НЕ насилвай)
3. Отговори САМО с JSON масив:
   [{"req_id": "...", "sections": [<индекси>]}]
"""

# документи над този размер се извличат на части
EXTRACT_CHUNK_CHARS = 60_000


@dataclass
class Requirement:
    req_id: str
    source_document: str
    location: str
    text: str
    rtype: str  # mandatory | scored | informational
    weight: float | None = None
    sections: list[int] = field(default_factory=list)

    @property
    def covered(self) -> bool:
        return bool(self.sections)


def _path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_requirements.json"


def save(requirements: list[Requirement]) -> None:
    _path().write_text(
        json.dumps([asdict(r) for r in requirements], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )


def load() -> list[Requirement]:
    path = _path()
    if not path.exists():
        return []
    try:
        return [Requirement(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
    except Exception:
        return []


def clear() -> None:
    if _path().exists():
        _path().unlink()


# ---------------------------------------------------------------------------
# Извличане
# ---------------------------------------------------------------------------


def parse_extracted(raw: str, doc_name: str, start_index: int) -> list[Requirement]:
    """Парсва отговор на извличането (отделено за тестове без API)."""
    items = anthropic_client.extract_json_array(raw)
    requirements: list[Requirement] = []
    for i, item in enumerate(items):
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        rtype = str(item.get("type", "informational")).strip().lower()
        if rtype not in REQUIREMENT_TYPES:
            rtype = "informational"
        weight = item.get("weight")
        requirements.append(
            Requirement(
                req_id=f"R-{start_index + len(requirements) + 1:03d}",
                source_document=doc_name,
                location=str(item.get("location", "")).strip(),
                text=text,
                rtype=rtype,
                weight=float(weight) if weight is not None else None,
            )
        )
    return requirements


def extract_from_document(doc_name: str, doc_text: str,
                          start_index: int) -> list[Requirement]:
    """Извлича изискванията от един документ (на части при голям обем)."""
    requirements: list[Requirement] = []
    for offset in range(0, len(doc_text), EXTRACT_CHUNK_CHARS):
        part = doc_text[offset : offset + EXTRACT_CHUNK_CHARS]
        raw = anthropic_client.complete(
            system=EXTRACT_SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": f"ДОКУМЕНТ: {doc_name}"
                           f" (част от символ {offset})\n\n{part}",
            }],
            max_tokens=8000,
            temperature=0.1,
        )
        requirements += parse_extracted(
            raw, doc_name, start_index + len(requirements)
        )
    return requirements


def extract_all(documents: list[tuple[str, str]]) -> list[Requirement]:
    """Извлича изискванията документ по документ и ги пази на диск.

    Args:
        documents: [(име, пълен текст), ...]
    """
    requirements: list[Requirement] = []
    for name, text in documents:
        found = extract_from_document(name, text, start_index=len(requirements))
        log.info("Изисквания от %s: %d", name, len(found))
        requirements += found
    save(requirements)
    return requirements


# ---------------------------------------------------------------------------
# Свързване с плана
# ---------------------------------------------------------------------------


def parse_mapping(raw: str) -> dict[str, list[int]]:
    """Парсва отговора на свързването (отделено за тестове)."""
    items = anthropic_client.extract_json_array(raw)
    return {
        str(item["req_id"]): [int(s) for s in item.get("sections", [])]
        for item in items
        if item.get("req_id")
    }


def map_to_plan(requirements: list[Requirement], plan) -> list[Requirement]:
    """Свързва изискванията с разделите от плана (API call) и пази резултата."""
    req_lines = "\n".join(
        f"{r.req_id} [{r.rtype}] {r.text}" for r in requirements
    )
    plan_lines = "\n".join(f"{s.index}. {s.title} — {s.brief}" for s in plan)
    raw = anthropic_client.complete(
        system=MAP_SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": f"ИЗИСКВАНИЯ:\n{req_lines}\n\nРАЗДЕЛИ:\n{plan_lines}",
        }],
        max_tokens=8000,
        temperature=0.1,
    )
    mapping = parse_mapping(raw)
    valid_indices = {s.index for s in plan}
    for req in requirements:
        req.sections = [
            i for i in mapping.get(req.req_id, []) if i in valid_indices
        ]
    save(requirements)
    return requirements


# ---------------------------------------------------------------------------
# Покритие
# ---------------------------------------------------------------------------


@dataclass
class CoverageReport:
    total: int
    covered: int
    missing_mandatory: list[Requirement]
    missing_scored: list[Requirement]
    missing_informational: list[Requirement]

    @property
    def blocks_clean_export(self) -> bool:
        """Чист експорт е позволен само при пълно покритие на mandatory+scored."""
        return bool(self.missing_mandatory or self.missing_scored)


def coverage_report(requirements: list[Requirement]) -> CoverageReport:
    missing = [r for r in requirements if not r.covered]
    return CoverageReport(
        total=len(requirements),
        covered=sum(1 for r in requirements if r.covered),
        missing_mandatory=[r for r in missing if r.rtype == "mandatory"],
        missing_scored=[r for r in missing if r.rtype == "scored"],
        missing_informational=[r for r in missing if r.rtype == "informational"],
    )


def requirements_for_section(section_index: int) -> list[Requirement]:
    """Изискванията, свързани с даден раздел (за писане)."""
    return [r for r in load() if section_index in r.sections]
