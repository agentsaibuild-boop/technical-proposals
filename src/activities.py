"""Дейностите от линейния график и КСС — редовете, по които се разгръща ТП.

Защо съществува: в подадените оферти голяма част от обема е ЕДНА И СЪЩА карта,
повторена за всяка дейност — заглавие, кратко описание и таблица
`Елемент | Обезпечаване` със срок, работна сила и механизация (виж
IMPROVEMENTS.md §0). Тази карта не е проза, а структура, попълнена с данни от
графика и КСС. Затова дейностите се извличат веднъж, проверяват се от човек и
после се използват като редове, а не се преразказват от модела.

Стойностите тук СА ангажименти. Затова всяка носи източника си и влиза в
документа с цитат.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict, field
from pathlib import Path

from . import anthropic_client, config

log = logging.getLogger(__name__)


@dataclass
class Activity:
    """Една дейност от графика/КСС."""

    index: int
    name: str
    stage: str = ""            # етап, ако графикът е разделен на етапи
    duration_days: str = ""    # както е записано: „4 календарни дни"
    day_range: str = ""        # „от ден 5 до ден 10"
    crew: list[str] = field(default_factory=list)
    machinery: list[str] = field(default_factory=list)
    quantity: str = ""         # количество по КСС, ако има
    source: str = ""           # файл (и страница), от който идва

    @property
    def key(self) -> str:
        return f"a{self.index:03d}"

    def citation(self) -> str:
        return f"[източник: {self.source}]" if self.source else ""

    def card_rows(self) -> list[list[str]]:
        """Редовете на таблицата `Елемент | Обезпечаване` за тази дейност."""
        rows = [["Елемент", "Обезпечаване"]]
        if self.duration_days or self.day_range:
            rows.append(["Срок", " ".join(x for x in (self.duration_days,
                                                      self.day_range) if x)])
        if self.quantity:
            rows.append(["Количество", self.quantity])
        if self.crew:
            rows.append(["Работна сила", "; ".join(self.crew)])
        if self.machinery:
            rows.append(["Механизация и оборудване", "; ".join(self.machinery)])
        return rows


EXTRACT_SYSTEM_PROMPT = """Ти си експерт по строителни обществени поръчки в България.

Извлечи ВСИЧКИ дейности от подадения линеен график и/или количествено-стойностна
сметка. Дейност е ред, който има име и обикновено продължителност или количество.

ЗА ВСЯКА ДЕЙНОСТ върни:
- name: наименованието ТОЧНО както е в документа (не го преформулирай)
- stage: етапът, ако документът е разделен на етапи (иначе празно)
- duration_days: продължителността ДОСЛОВНО („4 календарни дни"); празно, ако я няма
- day_range: периодът („от ден 5 до ден 10", „ден 1"); празно, ако го няма
- quantity: количество и мярка по КСС („1 250 м", „340 м2"); празно, ако го няма
- crew: списък от специалисти/работници, ако документът ги посочва
- machinery: списък от машини/оборудване, ако документът ги посочва
- source: името на файла, от който идва редът

КРИТИЧНО:
1. НЕ измисляй продължителности, количества, хора и машини. Ако документът не ги
   съдържа, остави полето празно — човек ще го попълни.
2. НЕ обединявай и НЕ разделяй дейности. Един ред в документа = една дейност.
3. Запази реда, в който дейностите се срещат в документа.

Отговори САМО с JSON масив от обекти с тези ключове, без друг текст.
"""


def extract(documents: list[tuple[str, str]],
            max_chars: int = 60_000) -> list[Activity]:
    """Извлича дейностите от подадените документи (график, КСС).

    Args:
        documents: [(име на файл, текст)] — от chat_handler._load_documents
    """
    if not documents:
        return []

    activities: list[Activity] = []
    for name, text in documents:
        # документ по документ — така отрязването на един не поврежда другите
        for part_no, start in enumerate(range(0, len(text), max_chars), start=1):
            chunk = text[start:start + max_chars]
            if len(chunk.strip()) < 50:
                continue
            raw = anthropic_client.complete(
                system=EXTRACT_SYSTEM_PROMPT,
                messages=[{"role": "user",
                           "content": f"=== ФАЙЛ: {name} (част {part_no}) ===\n{chunk}"}],
                max_tokens=config.PLANNER_MAX_TOKENS,
                temperature=0.1,
                role="extractor",
                stream=True,
            )
            try:
                items = anthropic_client.extract_json_array(raw)
            except Exception as exc:
                log.warning("Дейностите от %s (част %d) не се парснаха: %s",
                            name, part_no, exc)
                continue
            for item in items:
                activity = _coerce(item, len(activities) + 1, name)
                if activity is not None:
                    activities.append(activity)

    log.info("Извлечени %d дейности от %d документа",
             len(activities), len(documents))
    return activities


def _coerce(item: dict, index: int, default_source: str) -> Activity | None:
    name = str(item.get("name") or "").strip()
    if not name:
        return None

    def as_list(value) -> list[str]:
        if isinstance(value, str):
            return [v.strip() for v in value.split(";") if v.strip()]
        return [str(v).strip() for v in (value or []) if str(v).strip()]

    return Activity(
        index=index,
        name=name[:300],
        stage=str(item.get("stage") or "").strip()[:120],
        duration_days=str(item.get("duration_days") or "").strip()[:80],
        day_range=str(item.get("day_range") or "").strip()[:80],
        crew=as_list(item.get("crew"))[:12],
        machinery=as_list(item.get("machinery"))[:12],
        quantity=str(item.get("quantity") or "").strip()[:80],
        source=str(item.get("source") or default_source).strip()[:200],
    )


# ---------------------------------------------------------------------------
# Съхранение — човек преглежда и поправя, затова е на диск и е редактируемо
# ---------------------------------------------------------------------------


def _path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_activities.json"


def save(activities: list[Activity]) -> Path:
    path = _path()
    path.write_text(
        json.dumps([asdict(a) for a in activities], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    return path


def load() -> list[Activity]:
    path = _path()
    if not path.exists():
        return []
    try:
        return [Activity(**a) for a in json.loads(path.read_text(encoding="utf-8"))]
    except Exception:
        return []


def clear() -> None:
    path = _path()
    if path.exists():
        path.unlink()


def gaps(activities: list[Activity]) -> list[str]:
    """Какво липсва — показва се на човека, преди да се пише по тези редове."""
    problems: list[str] = []
    without_duration = [a for a in activities if not (a.duration_days or a.day_range)]
    without_resources = [a for a in activities if not (a.crew or a.machinery)]
    if without_duration:
        problems.append(
            f"{len(without_duration)} дейности без срок — картите им ще излязат "
            f"с {config.CITATION_PLACEHOLDER} на мястото на срока."
        )
    if without_resources:
        problems.append(
            f"{len(without_resources)} дейности без посочени хора и техника — "
            "допълни ги в processed/_activities.json или в UI."
        )
    return problems
