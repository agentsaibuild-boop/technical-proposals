"""Section planner — чете тръжната документация и генерира план от раздели."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import anthropic_client, config

log = logging.getLogger(__name__)


@dataclass
class Section:
    index: int
    title: str
    brief: str
    target_pages: float
    required_sources: list[str] = field(default_factory=list)
    # Ключът на слота в образеца, когато писането е по образец. None при
    # свободния режим (без образец). Стойност по подразбиране — за да се
    # четат checkpoint-и, записани преди въвеждането на образеца.
    slot_key: str | None = None


PLANNER_SYSTEM_PROMPT = """Ти си експерт по строителни тръжни процедури в България.
Прочети тръжната документация и генерирай детайлен план за техническо предложение.

КЛЮЧОВО — откъде идва структурата на плана (по приоритет):
1. Изискванията към СЪДЪРЖАНИЕТО на Техническото предложение — най-често са в
   Документацията/Указанията към участниците или в описан Образец, НЕ в
   Техническата спецификация. Ако такъв документ е подаден, следвай неговата
   структура точно — това е, което комисията проверява.
2. Методиката за оценка на офертите — ако е подадена, всеки оценяван
   елемент/показател ТРЯБВА да има раздел, който му отговаря. Тя определя
   къде се печелят точки.
3. Техническата спецификация — определя обхвата на дейностите и технологиите,
   които разделите описват съдържателно.

ПРАВИЛА:
1. Ако липсват изисквания за структура, ползвай стандартите на ЦАИС (организация на работа, технология, контрол на качеството, безопасност, екология, ВиК, гаранция, и т.н.)
2. За всеки раздел посочи: заглавие, кратък brief (2-3 изречения), целеви брой страници, какви източници са нужни
3. Общо ~80 страници. Раздели колкото са нужни (обикновено 25-40)
4. НЕ измисляй раздели, които не са изискани от тръжната документация
5. Отговори САМО с JSON масив, без друг текст. Всеки елемент е обект с точно тези ключове:
   {"index": <int, от 1>, "title": "<заглавие>", "brief": "<2-3 изречения>",
    "target_pages": <float>, "required_sources": ["offers"|"regulations"|"tender"|"schedule", ...]}
"""


def build_planner_input(
    tender_summary: str,
    feedback: str | None = None,
    intake_context: str = "",
) -> str:
    """Сглобява user съобщението за планера (отделено за тестове без API)."""
    if len(tender_summary) > config.PLANNER_CONTEXT_CHARS:
        log.warning(
            "Тръжната документация е %d символа — подавам първите %d",
            len(tender_summary),
            config.PLANNER_CONTEXT_CHARS,
        )
        tender_summary = tender_summary[: config.PLANNER_CONTEXT_CHARS]

    user_parts: list[str] = []
    if intake_context:
        user_parts.append(intake_context + "\n\n")
    user_parts += [
        "ТРЪЖНА ДОКУМЕНТАЦИЯ:\n\n",
        tender_summary,
        "\n\nГенерирай плана като JSON масив.",
    ]
    if feedback:
        user_parts.append(
            f"\n\nОБРАТНА ВРЪЗКА ОТ ПОТРЕБИТЕЛЯ (задължително я отрази):\n{feedback}"
        )
    return "".join(user_parts)


def plan_proposal(
    tender_summary: str,
    feedback: str | None = None,
    intake_context: str = "",
) -> list[Section]:
    """Генерира план за предложение въз основа на тръжна документация.

    Args:
        tender_summary: Текст/резюме на тръжната документация
        feedback: Опционална обратна връзка от потребителя за преработка на плана
        intake_context: Резултати от входното интервю (класификация + отговори)

    Returns:
        Списък от Section обекти, в реда на писане
    """
    user_message = build_planner_input(tender_summary, feedback, intake_context)

    raw = anthropic_client.complete(
        system=PLANNER_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
        max_tokens=config.PLANNER_MAX_TOKENS,
        temperature=0.2,
        role="planner",
    )

    # суровият отговор се пази — при проблем с парсването се дебъгва без нов API call
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (config.PROCESSED_DIR / "_plan_raw.txt").write_text(raw, encoding="utf-8")

    items, method = anthropic_client.extract_json_array_ex(raw)

    # Sanity checks — отрязан или подозрително къс план НЕ се приема мълчаливо
    if method == "truncated" or anthropic_client.last_meta.get("truncated"):
        raise ValueError(
            f"Планът е отрязан по max_tokens ({len(items)} раздела се парснаха). "
            "Не се приема непълен план — увеличи PLANNER_MAX_TOKENS в config.py "
            "и опитай отново."
        )
    if len(items) < config.MIN_PLAN_SECTIONS:
        raise ValueError(
            f"Планът има само {len(items)} раздела (минимум "
            f"{config.MIN_PLAN_SECTIONS}) — вероятно е непълен. Суровият отговор "
            "е в processed/_plan_raw.txt."
        )

    sections: list[Section] = []
    for i, item in enumerate(items, start=1):
        sections.append(
            Section(
                index=i,  # преномерация — гарантирано уникални, последователни
                title=str(item.get("title", f"Раздел {i}")).strip(),
                brief=str(item.get("brief", "")).strip(),
                target_pages=float(item.get("target_pages", 2)),
                required_sources=list(item.get("required_sources", [])),
            )
        )
    log.info("План: %d раздела, общо %.0f страници",
             len(sections), sum(s.target_pages for s in sections))
    return sections


# ---------------------------------------------------------------------------
# Планиране ВЪТРЕ в слотовете на образеца
# ---------------------------------------------------------------------------

SLOT_PLANNER_SYSTEM_PROMPT = """Ти си експерт по строителни тръжни процедури в България.

Структурата на техническото предложение е ВЕЧЕ определена — тя идва от образец,
който не се променя. Твоята задача НЕ е да измисляш раздели, а да решиш какво
трябва да съдържа всеки слот за ТАЗИ конкретна поръчка.

За всеки подаден слот определи:
1. brief — какво точно да напише писарят в този слот, изведено от тръжната
   документация: кои дейности, кои изисквания на възложителя, кои показатели от
   методиката за оценка се адресират тук. Конкретно, не общо.
2. subsections — подточките вътре в слота, в реда, в който трябва да се напишат
   (това е подструктурата, която ти определяш; общата структура е дадена)
3. target_pages — обем, съобразен с тежестта на слота в тази поръчка; ползвай
   подадената стойност като отправна точка и я промени само с основание
4. required_sources — кои колекции са нужни: "tender" (тръжната документация),
   "schedule" (график/КСС), "regulations" (нормативи), "offers" (минали оферти)

ПРАВИЛА:
- Всеки оценяван показател от методиката ТРЯБВА да е адресиран в поне един слот.
  Ако показател не се вписва в нито един слот, посочи го в "uncovered".
- НЕ добавяй и НЕ премахваш слотове — работиш само с подадените ключове.
- Отговори САМО с JSON обект без друг текст:
  {"slots": [{"slot": "<ключ>", "brief": "<текст>", "subsections": ["<точка>", ...],
              "target_pages": <float>, "required_sources": ["tender", ...]}],
   "uncovered": ["<показател, който не се вписва никъде>", ...]}
"""


def build_slot_planner_input(
    slots,
    tender_summary: str,
    intake_context: str = "",
    feedback: str | None = None,
) -> str:
    """Подредбата е важна: стабилното е първо, променливото — последно."""
    parts: list[str] = []
    if intake_context:
        parts.append(intake_context + "\n\n")

    parts.append("СЛОТОВЕ В ОБРАЗЕЦА (структурата е дадена, не я променяй):\n")
    for slot in slots:
        parts.append(
            f"- {slot.key} | отправен обем {slot.target_pages} стр. | {slot.brief}\n"
        )

    parts.append("\nТРЪЖНА ДОКУМЕНТАЦИЯ:\n")
    parts.append(tender_summary[: config.PLANNER_CONTEXT_CHARS])
    if len(tender_summary) > config.PLANNER_CONTEXT_CHARS:
        parts.append(
            f"\n\n[...отрязано на {config.PLANNER_CONTEXT_CHARS} символа...]"
        )
    if feedback:
        parts.append(f"\n\nКОРЕКЦИИ ОТ ПОТРЕБИТЕЛЯ (имат приоритет):\n{feedback}")
    return "".join(parts)


def plan_within_slots(
    slots,
    tender_summary: str,
    intake_context: str = "",
    feedback: str | None = None,
) -> tuple[list[Section], list[str]]:
    """Планира съдържанието на всеки слот от образеца.

    Структурата на документа е дадена от образеца, затова планът не може да
    бъде „в грешен ред“ и не зависи от това кой документ е прочетен пръв —
    планьорът решава само подструктурата вътре в слота.

    Returns:
        (раздели в реда на образеца, непокрити показатели от методиката)
    """
    if not slots:
        return [], []

    user_message = build_slot_planner_input(
        slots, tender_summary, intake_context, feedback
    )
    raw = anthropic_client.complete(
        system=SLOT_PLANNER_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
        max_tokens=config.PLANNER_MAX_TOKENS,
        temperature=0.2,
        role="planner",
        stream=True,  # голяма заявка: без stream рискува timeout и двойно плащане
    )

    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (config.PROCESSED_DIR / "_plan_raw.txt").write_text(raw, encoding="utf-8")

    data = anthropic_client.extract_json_object(raw)
    if anthropic_client.last_meta.get("truncated"):
        raise ValueError(
            "Планът е отрязан по max_tokens. Не се приема непълен план — "
            "увеличи PLANNER_MAX_TOKENS в config.py и опитай отново."
        )

    by_key = {}
    for item in data.get("slots") or []:
        key = str(item.get("slot", "")).strip().lower()
        if key:
            by_key[key] = item

    missing = [s.key for s in slots if s.key not in by_key]
    if missing:
        log.warning("Планьорът не върна съдържание за слотове: %s",
                    ", ".join(missing))

    sections: list[Section] = []
    for index, slot in enumerate(slots, start=1):
        item = by_key.get(slot.key, {})
        brief = str(item.get("brief") or slot.brief).strip()
        subsections = [str(s).strip() for s in (item.get("subsections") or []) if s]
        if subsections:
            brief += "\n\nПодточки, в този ред:\n" + "\n".join(
                f"- {s}" for s in subsections
            )
        try:
            pages = float(item.get("target_pages") or slot.target_pages)
        except (TypeError, ValueError):
            pages = slot.target_pages
        sources = [
            s for s in (item.get("required_sources") or [])
            if s in ("tender", "schedule", "regulations", "offers")
        ]
        sections.append(
            Section(
                index=index,
                title=slot.key,
                brief=brief,
                target_pages=pages,
                required_sources=sources,
                slot_key=slot.key,
            )
        )

    uncovered = [str(u).strip() for u in (data.get("uncovered") or []) if u]
    log.info("План по образец: %d слота, общо %.1f страници, %d непокрити показателя",
             len(sections), sum(s.target_pages for s in sections), len(uncovered))
    return sections, uncovered
