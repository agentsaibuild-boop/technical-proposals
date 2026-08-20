"""Симулационен режим — локален заместител на AI отговорите (без API, $0).

Активира се със SIMULATION_MODE=1 в средата/.env. Целта е РЕПЕТИЦИЯ на целия
процес: реално индексиране, реален retrieval, реална валидация на цитати,
checkpoint-и, гейтове, експорт — но текстът се сглобява детерминирано от
реално извлечените откъси, вместо да се пише от модел.

⚠️ Симулираният текст НЕ подлежи на оценка за качество. Симулацията доказва,
че машината работи, не че пише добре — виж benchmark/PROTOCOL.md.
"""

from __future__ import annotations

import json
import re

from . import config

_SOURCE_BLOCK_RE = re.compile(
    r"(\[източник:[^\]]+\])\n(.+?)(?=\n\[източник:|\n===|\Z)", re.DOTALL
)
_FILE_RE = re.compile(r"=== ФАЙЛ: (.+?) ===")
_REQ_ID_RE = re.compile(r"\bR-\d{3}\b")
_PLAN_SECTION_RE = re.compile(r"^(\d+)\. ", re.MULTILINE)
_VALUE_RE = re.compile(
    r"\b(\d[\d\s.,]{0,8})\s*(дни|ден|месеца|м|м2|м²|м3|м³|бр\.?|мм|km|км|MPa|МПа)\b"
)

SIM_NOTE = "(симулация — текстът е сглобен от реални откъси, не е писан от AI)"


def simulate(system: str, messages: list[dict], max_tokens: int) -> str:
    """Диспечер по типа на заявката (разпознава се по системния промпт)."""
    user = str(messages[-1].get("content", "")) if messages else ""
    if "определиш СТРУКТУРАТА" in system:
        return _structure(user)
    if "Извлечи ВСИЧКИ дейности" in system:
        return _activities(user)
    if "Структурата на техническото предложение е ВЕЧЕ определена" in system:
        return _slot_plan(user)
    if "генерирай детайлен план" in system:
        return _plan()
    if "експерт редактор" in system:
        return "[]"  # без кръпки → извикващият пада към пълно пренаписване
    if "експерт писар" in system:
        return _section(user)
    if "независим reviewer" in system:
        return "[]"
    if "КЛАСИФИЦИРАЙ" in system:
        return _intake(user)
    if "Извлечи ВСИЧКИ изисквания" in system:
        return _requirements(user)
    if "списък ИЗИСКВАНИЯ и списък РАЗДЕЛИ" in system:
        return _mapping(user)
    if "КАНОНИЧНИТЕ ФАКТИ" in system:
        return _facts(user)
    return "OK (симулация)"


def _plan() -> str:
    titles = [
        ("Увод и подход към изпълнение на поръчката", 2.0),
        ("Организация на инвестиционното проектиране", 2.5),
        ("Проектна част „Водоснабдяване“", 3.0),
        ("Проектна част „Канализация“", 3.0),
        ("Съгласуване и разрешение за строеж", 2.0),
        ("Организация на строителната площадка", 2.5),
        ("Изкопни работи и укрепване", 2.5),
        ("Монтаж на водопроводни тръби", 2.5),
        ("Монтаж на канализационни тръбопроводи и шахти", 3.0),
        ("Изпитвания и въвеждане в експлоатация", 2.0),
        ("Безопасност и здраве, ВОБД", 2.0),
        ("Контрол на качеството и гаранционна отговорност", 2.5),
    ]
    items = [
        {
            "index": i + 1,
            "title": title,
            "brief": f"Симулиран brief за раздела ({SIM_NOTE}).",
            "target_pages": pages,
            "required_sources": ["tender", "schedule", "offers"],
        }
        for i, (title, pages) in enumerate(titles)
    ]
    return json.dumps(items, ensure_ascii=False)


def _structure(user: str) -> str:
    """Структура в симулация — схемата, срещана най-често в подадените оферти."""
    scheme = [
        ("1", "ПРЕДЛОЖЕНИЕ ЗА ТЕХНОЛОГИЧНА ПОСЛЕДОВАТЕЛНОСТ И ПРОДЪЛЖИТЕЛНОСТ",
         ["tehnologiya", "grafik"], True, 40.0),
        ("2", "ПРЕДЛОЖЕНИЕ ЗА ОРГАНИЗАЦИЯ НА ДЕЙНОСТИТЕ",
         ["organizaciya", "resursi"], False, 30.0),
        ("3", "КОНТРОЛ НА КАЧЕСТВОТО", ["kachestvo"], False, 12.0),
        ("4", "БЕЗОПАСНОСТ И ЗДРАВЕ ПРИ РАБОТА", ["bezopasnost"], False, 10.0),
        ("5", "ОПАЗВАНЕ НА ОКОЛНАТА СРЕДА", ["okolna_sreda"], False, 8.0),
        ("6", "УПРАВЛЕНИЕ НА РИСКА", ["riskove"], False, 12.0),
    ]
    sections = [
        {
            "number": number,
            "title": title,
            "brief": f"Съдържание на раздела за тази поръчка {SIM_NOTE}.",
            "target_pages": pages,
            "scored": number in ("1", "6"),
            "criterion": "Показател по методиката" if number in ("1", "6") else "",
            "topics": topics,
            "per_activity": per_activity,
            "source": f"симулация {SIM_NOTE}",
        }
        for number, title, topics, per_activity, pages in scheme
    ]
    return json.dumps({"sections": sections, "notes": []}, ensure_ascii=False)


_ACTIVITY_RE = re.compile(
    r"^\s*(?:\d+[.)]\s*)?([А-ЯA-Z][^\n]{8,120})$", re.MULTILINE
)


def _activities(user: str) -> str:
    """Дейности в симулация — извеждат се от редовете на подадения текст."""
    body = user.split("===", 2)[-1]
    names: list[str] = []
    for match in _ACTIVITY_RE.finditer(body):
        name = " ".join(match.group(1).split())
        if name not in names:
            names.append(name)
        if len(names) >= 8:
            break
    if not names:
        names = [f"Симулирана дейност {i}" for i in range(1, 4)]

    day = 1
    items = []
    for i, name in enumerate(names, start=1):
        duration = 3 + (i % 4)
        items.append({
            "name": name,
            "stage": "",
            "duration_days": f"{duration} календарни дни",
            "day_range": f"от ден {day} до ден {day + duration - 1}",
            "quantity": "",
            "crew": ["Технически ръководител", "Работна група"],
            "machinery": ["Багер универсален"],
            "source": f"симулация {SIM_NOTE}",
        })
        day += duration
    return json.dumps(items, ensure_ascii=False)


_SLOT_LINE_RE = re.compile(
    r"^- ([a-z0-9_]+) \| отправен обем ([0-9.]+) стр\. \| (.*)$", re.MULTILINE
)


def _slot_plan(user: str) -> str:
    """Планиране по образец: структурата е дадена, връща се съдържание за нея."""
    items = []
    for key, pages, brief in _SLOT_LINE_RE.findall(user):
        items.append({
            "slot": key,
            "brief": f"{brief.strip()} {SIM_NOTE}",
            "subsections": [
                f"Подточка 1 за {key}",
                f"Подточка 2 за {key}",
            ],
            "target_pages": float(pages),
            "required_sources": ["tender", "schedule", "offers"],
        })
    return json.dumps({"slots": items, "uncovered": []}, ensure_ascii=False)


def _section(user: str) -> str:
    """Сглобява раздел от реалните откъси в съобщението → реални цитати."""
    pairs = _SOURCE_BLOCK_RE.findall(user)
    parts = [
        f"## Въведение\n\nНастоящият раздел е генериран в симулационен режим "
        f"{SIM_NOTE}. Съдържанието по-долу е извадка от реално индексираните "
        f"източници с реалните им цитати.",
    ]
    for citation, text in pairs[:6]:
        snippet = " ".join(text.split())[:350]
        parts.append(f"{snippet} {citation}")
    parts.append(
        f"Конкретна стойност без наличен източник: {config.CITATION_PLACEHOLDER}."
    )
    # Когато слотът иска карта на дейност, симулацията също я произвежда —
    # иначе репетицията не проверява рендерирането на таблици, а в реалните
    # документи те са по-голямата част от обема (виж IMPROVEMENTS.md §0).
    if "Елемент | Обезпечаване" in user:
        parts.append(_activity_card(user))
    parts.append("## Заключение\n\nСимулационно заключение на раздела.")
    return "\n\n".join(parts)


_DURATION_IN_BRIEF_RE = re.compile(r"Срокът по графика е ([^—\n]+?)\s*—")
_QUANTITY_IN_BRIEF_RE = re.compile(r"Количество по КСС:\s*([^.\n]+)\.")


def _activity_card(user: str) -> str:
    """Таблицата `Елемент | Обезпечаване` — от стойностите в самото указание."""
    duration = _DURATION_IN_BRIEF_RE.search(user)
    quantity = _QUANTITY_IN_BRIEF_RE.search(user)
    rows = [
        ("Срок", " ".join(duration.group(1).split()) if duration
         else config.CITATION_PLACEHOLDER),
    ]
    if quantity:
        rows.append(("Количество", " ".join(quantity.group(1).split())))
    rows += [
        ("Работна сила", "Технически ръководител; работна група"),
        ("Механизация и оборудване", "Багер универсален"),
    ]
    lines = ["| Елемент | Обезпечаване |", "| --- | --- |"]
    lines += [f"| {name} | {value} |" for name, value in rows]
    return "\n".join(lines)


def _intake(user: str) -> str:
    classifications = []
    for name in _FILE_RE.findall(user):
        low = name.lower()
        # редът има значение: „Изисквания към ТП“ съдържа и „предложение“
        if "специфика" in low:
            cls = "tehnicheska_specifikacia"
        elif "методика" in low or "съотношение" in low:
            cls = "metodika"
        elif "разясн" in low or "коридж" in low:
            cls = "raziasnenia"
        elif "договор" in low:
            cls = "dogovor"
        elif ("изисквания" in low or "документац" in low or "указани" in low
              or "параметри" in low):
            cls = "dokumentacia_ukazania"
        elif "ксс" in low or "количествен" in low:
            cls = "kss"
        elif "чертеж" in low or "ситуац" in low:
            cls = "chertezhi"
        elif "образец" in low or "предложение" in low:
            cls = "obrazec_tp"
        else:
            cls = "drugo"
        classifications.append(
            {"file": name, "class": cls, "reason": f"по съдържание {SIM_NOTE}"}
        )
    questions = [
        {"id": 1, "question": "Кои от качените документи са последните "
         "авторитетни версии, вкл. разяснения?", "why": "симулация"},
        {"id": 6, "question": "Какви персонал и техника реално могат да бъдат "
         "ангажирани?", "why": "симулация"},
        {"id": 9, "question": "Какви специфични ограничения на обекта трябва "
         "да повлияят на технологията?", "why": "симулация"},
    ]
    return json.dumps(
        {"classifications": classifications, "questions": questions,
         "skipped": []},
        ensure_ascii=False,
    )


def _requirements(user: str) -> str:
    body = user.split("\n\n", 1)[-1]
    sentences = re.split(r"(?<=[.!?])\s+", body)
    markers = ("трябва", "задължител", "изисква", "не по-", "минимум")
    found = [s for s in sentences if any(m in s.lower() for m in markers)]
    rtype_cycle = ["mandatory", "mandatory", "scored", "informational"]
    items = [
        {
            "text": " ".join(s.split())[:220],
            "type": rtype_cycle[i % len(rtype_cycle)],
            "weight": 10 if rtype_cycle[i % len(rtype_cycle)] == "scored" else None,
            "location": f"симулация, изречение {i + 1}",
        }
        for i, s in enumerate(found[:8])
    ]
    if not items:
        items = [{"text": f"Генерично изискване {SIM_NOTE}",
                  "type": "mandatory", "weight": None, "location": "симулация"}]
    return json.dumps(items, ensure_ascii=False)


def _mapping(user: str) -> str:
    req_ids = sorted(set(_REQ_ID_RE.findall(user)))
    plan_part = user.split("РАЗДЕЛИ:", 1)[-1]
    sections = [int(m) for m in _PLAN_SECTION_RE.findall(plan_part)] or [1]
    items = [
        {"req_id": rid, "sections": [sections[i % len(sections)]]}
        for i, rid in enumerate(req_ids)
    ]
    return json.dumps(items, ensure_ascii=False)


def _facts(user: str) -> str:
    seen: set[str] = set()
    items = []
    for value, unit in _VALUE_RE.findall(user):
        key = f"{value.strip()} {unit}"
        if key in seen:
            continue
        seen.add(key)
        items.append({
            "category": "срок" if "д" in unit or "месец" in unit else "количество",
            "name": f"Стойност от документите ({key})",
            "value": key,
            "source": f"симулация {SIM_NOTE}",
        })
        if len(items) >= 6:
            break
    if not items:
        items = [{"category": "друго", "name": "Симулиран факт",
                  "value": "n/a", "source": "симулация"}]
    return json.dumps(items, ensure_ascii=False)
