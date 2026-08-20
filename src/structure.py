"""Структурата на предложението — изведена от Методиката и Указанията.

Защо не е фиксирана: в подадените оферти се срещат поне три различни схеми
(виж IMPROVEMENTS.md §0). Структурата не е стилово решение на участника — тя
идва от документите, по които комисията проверява офертата: Методиката за
оценка определя показателите, а Документацията/Указанията — какво трябва да
съдържа техническото предложение. Затова се извежда за всяка поръчка.

Резервен вариант: схема от подадена оферта (`templates/schemes/*.yaml`), когато
подадените документи не описват структура.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import anthropic_client, config

log = logging.getLogger(__name__)


@dataclass
class RequiredSection:
    """Един раздел, който предложението ТРЯБВА да съдържа."""

    number: str            # "1", "1.1", "1.1.3"
    title: str
    brief: str             # какво трябва да съдържа
    target_pages: float
    scored: bool = False   # оценява ли се по методиката
    criterion: str = ""    # кой показател
    topics: list[str] = field(default_factory=list)  # за подбор на блокове
    per_activity: bool = False  # разгръща ли се по дейности от графика/КСС
    source: str = ""       # откъде идва изискването

    @property
    def key(self) -> str:
        """Ключ на слота — стабилен, по номера на раздела."""
        return "s" + self.number.replace(".", "_")

    @property
    def level(self) -> int:
        return self.number.count(".") + 1


STRUCTURE_SYSTEM_PROMPT = """Ти си експерт по строителни обществени поръчки в България.

Задачата ти е да определиш СТРУКТУРАТА на техническото предложение за тази
поръчка — какви раздели трябва да съдържа то и какво трябва да пише във всеки.

ОТКЪДЕ ИДВА СТРУКТУРАТА (по приоритет):
1. Документацията/Указанията към участниците — там е изброено какво трябва да
   съдържа техническото предложение. Ако има такъв списък, той Е структурата.
2. Методиката за оценка — всеки оценяван показател ТРЯБВА да има раздел, който
   му отговаря, и то с неговото име и терминология. Там се печелят точки.
3. Техническата спецификация — определя обхвата на дейностите, тоест колко
   голям е разделът за технология и какви подраздели има.

ПРАВИЛА:
1. Не измисляй раздели, които не следват от подадените документи.
2. Не пропускай оценяван показател. Ако показател не се вписва в раздел от
   Указанията, добави отделен раздел за него и го отбележи scored=true.
3. Номерирай йерархично: "1", "1.1", "1.1.2". Заглавията са с главни букви на
   първо ниво, както е прието в тези документи.
4. За разделите, които се разгръщат ПО ДЕЙНОСТИ (технологична последователност,
   технология на изпълнение по видове СМР), сложи per_activity=true — те се
   попълват дейност по дейност от линейния график и КСС, а не като общ текст.
5. Обемът е реалистичен: тези предложения са 150-250 страници. Раздел за
   технология по видове СМР е десетки страници, не две.
6. topics: една или повече от organizaciya, tehnologiya, kachestvo, bezopasnost,
   okolna_sreda, riskove, grafik, resursi, komunikaciya, priemane — служат за
   подбор на готови текстови блокове.

Отговори САМО с JSON обект:
{"sections": [{"number": "1", "title": "...", "brief": "...",
               "target_pages": <float>, "scored": <bool>, "criterion": "...",
               "topics": ["..."], "per_activity": <bool>, "source": "..."}],
 "notes": ["<забележка за нещо неясно или противоречиво в документите>"]}
"""


def build_structure_input(tender_text: str, intake_context: str = "",
                          feedback: str | None = None) -> str:
    parts: list[str] = []
    if intake_context:
        parts.append(intake_context + "\n\n")
    parts.append(
        "Определи структурата на техническото предложение по документите по-долу.\n"
        "Приоритет: Документация/Указания → Методика → Техническа спецификация.\n\n"
    )
    parts.append("ТРЪЖНА ДОКУМЕНТАЦИЯ:\n")
    parts.append(tender_text[: config.PLANNER_CONTEXT_CHARS])
    if len(tender_text) > config.PLANNER_CONTEXT_CHARS:
        parts.append(f"\n\n[...отрязано на {config.PLANNER_CONTEXT_CHARS} символа...]")
    if feedback:
        parts.append(f"\n\nКОРЕКЦИИ ОТ ПОТРЕБИТЕЛЯ (имат приоритет):\n{feedback}")
    return "".join(parts)


def _coerce(item: dict, index: int) -> RequiredSection | None:
    number = str(item.get("number") or "").strip().strip(".")
    title = str(item.get("title") or "").strip()
    if not title:
        return None
    if not number:
        number = str(index)
    try:
        pages = float(item.get("target_pages") or 2)
    except (TypeError, ValueError):
        pages = 2.0
    topics = [str(t).strip() for t in (item.get("topics") or []) if str(t).strip()]
    return RequiredSection(
        number=number,
        title=title,
        brief=str(item.get("brief") or "").strip(),
        target_pages=max(0.2, pages),
        scored=bool(item.get("scored")),
        criterion=str(item.get("criterion") or "").strip(),
        topics=topics,
        per_activity=bool(item.get("per_activity")),
        source=str(item.get("source") or "").strip(),
    )


def derive(tender_text: str, intake_context: str = "",
           feedback: str | None = None) -> tuple[list[RequiredSection], list[str]]:
    """Извежда структурата с една заявка. Връща (раздели, забележки)."""
    raw = anthropic_client.complete(
        system=STRUCTURE_SYSTEM_PROMPT,
        messages=[{"role": "user",
                   "content": build_structure_input(tender_text, intake_context,
                                                    feedback)}],
        max_tokens=config.PLANNER_MAX_TOKENS,
        temperature=0.2,
        role="planner",
        stream=True,
    )
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (config.PROCESSED_DIR / "_structure_raw.txt").write_text(raw, encoding="utf-8")

    if anthropic_client.last_meta.get("truncated"):
        raise ValueError(
            "Структурата е отрязана по max_tokens — не се приема непълна. "
            "Увеличи PLANNER_MAX_TOKENS и опитай отново."
        )

    data = anthropic_client.extract_json_object(raw)
    sections: list[RequiredSection] = []
    for i, item in enumerate(data.get("sections") or [], start=1):
        section = _coerce(item, i)
        if section is not None:
            sections.append(section)

    if not sections:
        raise ValueError(
            "Не се извлякоха раздели. Суровият отговор е в "
            "processed/_structure_raw.txt."
        )

    notes = [str(n).strip() for n in (data.get("notes") or []) if str(n).strip()]
    log.info("Структура: %d раздела, %.0f страници, %d оценявани",
             len(sections), sum(s.target_pages for s in sections),
             sum(1 for s in sections if s.scored))
    return sections, notes


# ---------------------------------------------------------------------------
# Съхранение
# ---------------------------------------------------------------------------


def _path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_structure.json"


def save(sections: list[RequiredSection], notes: list[str] | None = None) -> Path:
    path = _path()
    path.write_text(
        json.dumps(
            {"sections": [asdict(s) for s in sections], "notes": notes or []},
            ensure_ascii=False, indent=1,
        ),
        encoding="utf-8",
    )
    return path


def load() -> tuple[list[RequiredSection], list[str]]:
    path = _path()
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return [], []
    sections = [RequiredSection(**s) for s in data.get("sections", [])]
    return sections, list(data.get("notes") or [])


def clear() -> None:
    path = _path()
    if path.exists():
        path.unlink()


# ---------------------------------------------------------------------------
# Резервни схеми от подадени оферти
# ---------------------------------------------------------------------------


def available_schemes() -> list[Path]:
    directory = config.ROOT / "templates" / "schemes"
    return sorted(directory.glob("*.yaml")) if directory.exists() else []


def load_scheme(path: Path) -> list[RequiredSection]:
    """Чете схема, извлечена от подадена оферта (виж scripts/extract_schemes.py)."""
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sections: list[RequiredSection] = []
    for i, item in enumerate(data.get("sections") or [], start=1):
        section = _coerce(item, i)
        if section is not None:
            section.source = f"схема от подадена оферта: {path.stem}"
            sections.append(section)
    return sections
