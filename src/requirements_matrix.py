"""Extract, map, persist, and report tender compliance requirements."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import anthropic_client, config
from .storage import delete_if_exists, read_json, write_json

log = logging.getLogger(__name__)

REQUIREMENT_TYPES = ("mandatory", "scored", "informational")

REQUIREMENT_TAG_RE = re.compile(
    r"\[изискване:\s*(R-\d+)\s*\]", re.IGNORECASE
)
_CITATION_TAG_RE = re.compile(
    r"\[източник:\s*([^\]]+?)\s*(?:,\s*стр\.\s*(\d+))?\s*\]",
    re.IGNORECASE,
)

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

# Documents larger than this are extracted in chunks.
EXTRACT_CHUNK_CHARS = 30_000
# Overlap ensures a requirement at a boundary appears whole at least once.
EXTRACT_OVERLAP_CHARS = 3_000
# Maximum requirements in one mapping request; larger tenders use batches.
MAP_BATCH_SIZE = 80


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
        """Return whether the plan assigns at least one section."""
        return bool(self.sections)


@dataclass
class RequirementResult:
    """Trace one planned requirement to generated text and evidence."""

    req_id: str
    rtype: str
    addressed: bool
    evidence: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def fulfilled(self) -> bool:
        """Return whether this requirement is sufficient for clean export."""
        if not self.addressed:
            return False
        return self.rtype == "informational" or bool(self.evidence)


def requirement_context(requirement: Requirement) -> str:
    """Return exact, provenance-rich context for retrieval and writing."""
    provenance = ", ".join(
        value
        for value in (requirement.source_document, requirement.location)
        if value
    )
    suffix = f" (source: {provenance})" if provenance else ""
    return (
        f"{requirement.req_id} [{requirement.rtype}] "
        f"{requirement.text}{suffix}"
    )


def assess_section_requirements(
    text: str,
    requirements: list[Requirement],
) -> list[RequirementResult]:
    """Assess explicit requirement markers in sanitized section text.

    The writer is instructed to put a marker in the paragraph that answers a
    requirement. Mandatory and scored requirements also need at least one
    citation in that paragraph. Call this after invalid citations have been
    sanitized so every retained evidence tag has already passed provenance
    validation.
    """
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    results: list[RequirementResult] = []
    for requirement in requirements:
        matching = [
            block
            for block in blocks
            if requirement.req_id.upper()
            in {match.upper() for match in REQUIREMENT_TAG_RE.findall(block)}
        ]
        evidence = list(
            dict.fromkeys(
                match.group(0)
                for block in matching
                for match in _CITATION_TAG_RE.finditer(block)
            )
        )
        substantive = False
        for block in matching:
            prose = REQUIREMENT_TAG_RE.sub("", block)
            prose = _CITATION_TAG_RE.sub("", prose)
            prose = re.sub(r"^[#*\-\s]+", "", prose).strip()
            if len(prose) >= 20:
                substantive = True
                break

        if not matching:
            reason = "Липсва маркер за изискването в текста на раздела."
        elif not substantive:
            reason = "Маркерът не е придружен от съдържателен отговор."
        elif requirement.rtype in {"mandatory", "scored"} and not evidence:
            reason = "Отговорът няма проверим цитат в същия абзац."
        else:
            reason = ""
        results.append(
            RequirementResult(
                req_id=requirement.req_id,
                rtype=requirement.rtype,
                addressed=substantive,
                evidence=evidence,
                reason=reason,
            )
        )
    return results


def blocking_requirement_results(
    results: list[RequirementResult],
) -> list[RequirementResult]:
    """Return mandatory or scored results that are not fulfilled."""
    return [
        result
        for result in results
        if result.rtype in {"mandatory", "scored"} and not result.fulfilled
    ]


def _path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_requirements.json"


def save(requirements: list[Requirement]) -> None:
    write_json(_path(), [asdict(requirement) for requirement in requirements])


def load() -> list[Requirement]:
    return [Requirement(**item) for item in read_json(_path(), [])]


def clear() -> None:
    delete_if_exists(_path())


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def parse_extracted(raw: str, doc_name: str, start_index: int) -> list[Requirement]:
    """Parse extracted requirements as a deterministic offline boundary."""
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


def _normalize_req_text(text: str) -> str:
    return " ".join(text.lower().split())


def dedupe(requirements: list[Requirement]) -> list[Requirement]:
    """Remove overlap duplicates using normalized requirement text."""
    seen: set[str] = set()
    unique: list[Requirement] = []
    for req in requirements:
        key = _normalize_req_text(req.text)
        if key in seen:
            continue
        seen.add(key)
        unique.append(req)
    return unique


# A truncated response below this size is an error, not a reason to split again.
MIN_CHUNK_CHARS = 4_000


def _extract_piece(doc_name: str, piece: str, offset: int,
                   start_index: int) -> list[Requirement]:
    """Extract one piece, recursively splitting truncated responses."""
    raw = anthropic_client.complete(
        system=EXTRACT_SYSTEM_PROMPT,
        messages=[{
            "role": "user",
            "content": f"ДОКУМЕНТ: {doc_name}"
                       f" (част от символ {offset})\n\n{piece}",
        }],
        max_tokens=12000,
        temperature=0.1,
        role="planner",
    )
    if anthropic_client.last_meta.get("truncated"):
        if len(piece) <= MIN_CHUNK_CHARS:
            raise ValueError(
                f"Извличането от „{doc_name}“ (част от символ {offset}) "
                "прелива дори при минимален размер на частта — провери "
                "документа."
            )
        mid = len(piece) // 2
        log.info("Част от „%s“ прелива — деля я на две (%d символа)",
                 doc_name, len(piece))
        left = _extract_piece(doc_name, piece[: mid + 1_000], offset,
                              start_index)
        right = _extract_piece(doc_name, piece[mid - 1_000 :], offset + mid,
                               start_index + len(left))
        return left + right
    return parse_extracted(raw, doc_name, start_index)


def extract_from_document(doc_name: str, doc_text: str,
                          start_index: int) -> list[Requirement]:
    """Extract requirements from overlapping windows of one document."""
    requirements: list[Requirement] = []
    step = EXTRACT_CHUNK_CHARS - EXTRACT_OVERLAP_CHARS
    for offset in range(0, len(doc_text), step):
        part = doc_text[offset : offset + EXTRACT_CHUNK_CHARS]
        requirements += _extract_piece(
            doc_name, part, offset, start_index + len(requirements)
        )
        if offset + EXTRACT_CHUNK_CHARS >= len(doc_text):
            break
    return dedupe(requirements)


def extract_all(documents: list[tuple[str, str]]) -> list[Requirement]:
    """Extract requirements document by document and persist them."""
    requirements: list[Requirement] = []
    for name, text in documents:
        found = extract_from_document(name, text, start_index=len(requirements))
        log.info("Изисквания от %s: %d", name, len(found))
        requirements += found
    save(requirements)
    return requirements


# ---------------------------------------------------------------------------
# Plan mapping
# ---------------------------------------------------------------------------


def parse_mapping(raw: str) -> dict[str, list[int]]:
    """Parse requirement-to-section mappings."""
    items = anthropic_client.extract_json_array(raw)
    return {
        str(item["req_id"]): [int(s) for s in item.get("sections", [])]
        for item in items
        if item.get("req_id")
    }


def check_mapping_complete(
    requested_ids: list[str], mapping: dict[str, list[int]]
) -> None:
    """Require the mapping response to contain every requested ID."""
    missing = [rid for rid in requested_ids if rid not in mapping]
    if missing:
        raise ValueError(
            f"Свързването е непълно: {len(missing)} изисквания без отговор "
            f"от модела (напр. {', '.join(missing[:5])}). Пусни свързването "
            "отново."
        )


def map_to_plan(requirements: list[Requirement], plan) -> list[Requirement]:
    """Map requirements to plan sections in fail-closed batches."""
    plan_lines = "\n".join(f"{s.index}. {s.title} — {s.brief}" for s in plan)
    valid_indices = {s.index for s in plan}

    for start in range(0, len(requirements), MAP_BATCH_SIZE):
        batch = requirements[start : start + MAP_BATCH_SIZE]
        req_lines = "\n".join(
            f"{r.req_id} [{r.rtype}] {r.text}" for r in batch
        )
        raw = anthropic_client.complete(
            system=MAP_SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": f"ИЗИСКВАНИЯ:\n{req_lines}\n\nРАЗДЕЛИ:\n{plan_lines}",
            }],
            max_tokens=8000,
            temperature=0.1,
            role="planner",
        )
        if anthropic_client.last_meta.get("truncated"):
            raise ValueError(
                "Свързването е отрязано по max_tokens — резултатът би бил "
                "непълен. Пусни свързването отново."
            )
        mapping = parse_mapping(raw)
        check_mapping_complete([r.req_id for r in batch], mapping)
        for req in batch:
            req.sections = [
                i for i in mapping.get(req.req_id, []) if i in valid_indices
            ]

    save(requirements)
    return requirements


# ---------------------------------------------------------------------------
# Coverage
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
        """Return whether missing mandatory or scored items block clean export."""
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
    """Return saved requirements assigned to one section."""
    return [r for r in load() if section_index in r.sections]
