"""Proposal writer — пише раздели един по един със strict citation prompt."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from . import anthropic_client, config
from .section_planner import Section
from .rag_retriever import RetrievedChunk

log = logging.getLogger(__name__)

# Името на файла може да съдържа запетаи (реални имена от ЦАИС) — lazy match
# до опционалното ", стр. N" в края. Споделя се с citation_checker.
CITATION_RE = re.compile(
    r"\[източник:\s*([^\]]+?)\s*(?:,\s*стр\.\s*(\d+))?\s*\]"
)

# Правилата, които важат при попълване на слот в образеца. Влизат в
# КЕШИРАНИЯ префикс заедно с текста на образеца — затова не съдържат нищо,
# което се мени от слот на слот.
TEMPLATE_RULES = """
РАБОТА С ОБРАЗЕЦА:
10. По-долу е ПЪЛНИЯТ текст на техническото предложение. Той е стабилна част,
    написана и одобрена от човек — приемай я за вярна и НЕ я преразказвай
11. Твоята задача е ЕДИН слот, отбелязан като [[SLOT: ключ]]. Пиши само него
12. НЕ повтаряй онова, което образецът вече казва — читателят го е прочел
    няколко реда по-горе. Ако темата е покрита в образеца, добави само
    конкретното за тази поръчка
13. НЕ противоречи на образеца. При различие между твоя източник и образеца
    напиши какво е различното и защо, вместо да го подминеш
14. Не преповтаряй и съседните слотове — всеки слот покрива своето
"""


WRITER_SYSTEM_PROMPT = f"""Ти си експерт писар на технически предложения за строителни поръчки в България.

КРИТИЧНИ ПРАВИЛА (anti-халюцинация):
1. Пиши САМО факти, които се намират в подадените източници
2. След всеки абзац със специфична информация (числа, срокове, машини, материали) — добави цитат: [източник: <име_на_файл>, стр. <N>]
3. Цитирай САМО източници от подадения списък, с ТОЧНОТО име на файла и страницата, както са изписани в заглавието на откъса. НИКОГА не измисляй име на файл или номер на страница — всеки цитат се проверява машинно срещу списъка и невалидните се отхвърлят
4. Ако нямаш източник за конкретен факт — пиши {config.CITATION_PLACEHOLDER} вместо да измисляш
5. Минали оферти ползвай за стил и общи технологични описания. Конкретни стойности (срокове, количества, производителности) взимай приоритетно от текущата поръчка, графика, КСС или Регистъра на фактите; ако единственият източник е минала оферта, стойността подлежи на проверка за приложимост
6. Ако е подаден Регистър на фактите — неговите стойности ВАЖАТ при всяко противоречие с друг източник
7. Не добавяй раздели или подраздели извън тези, които са поискани
8. Стилът е официален, технически, но четим (не "вода")
9. Кирилица, български език, термини от ЗУТ/Наредба №2
"""

# Променливата част — различна за всеки раздел/слот. Стои СЛЕД кешираната
# част на промпта, иначе кешът се обезсилва при всяко извикване.
STRUCTURE_TMPL = """
СТРУКТУРА НА РАЗДЕЛА:
- Започни с кратко въведение (какво ще се описва)
- Развий темата с подточки, ако е нужно (## за подзаглавия, - за списъци)
- Завърши с кратък извод
- Целеви обем: {target_pages} страници (~{target_chars} символа)
"""

PATCH_SYSTEM_PROMPT = f"""Ти си експерт редактор на технически предложения за строителни поръчки в България.
Получаваш ТЕКСТ на раздел, ИЗТОЧНИЦИ и ЗАБЕЛЕЖКИ от reviewer.
Поправи САМО проблемните места — НЕ пренаписвай целия раздел.

ПРАВИЛА:
1. За всяка забележка върни една кръпка: {{"quote": "<ТОЧЕН откъс от текста — копиран дословно, символ по символ>", "replacement": "<поправеният откъс>"}}
2. quote трябва да съществува ДОСЛОВНО в текста (ще се замества машинно) — включи достатъчно контекст, за да е уникален
3. В replacement: добави цитат [източник: <име_на_файл>, стр. <N>] от подадените ИЗТОЧНИЦИ, или замени твърдението с {config.CITATION_PLACEHOLDER}, ако няма източник
4. НИКОГА не измисляй източник или страница — цитирай само от списъка, с точното име
5. Отговори САМО с JSON масив от кръпки, без друг текст
"""


@dataclass
class PatchResult:
    """Резултат от кръпкова ревизия (за логове/тестове)."""
    applied: int
    failed_quotes: list[str]


def apply_patches(text: str, patches: list[dict]) -> tuple[str, PatchResult]:
    """Прилага кръпки чрез точна замяна на подниз (всяка по веднъж).

    Кръпка, чийто quote не се намира дословно в текста, се пропуска и се
    докладва — при такъв провал се пада обратно към пълно пренаписване.
    """
    applied = 0
    failed: list[str] = []
    for patch in patches:
        quote = str(patch.get("quote", ""))
        replacement = str(patch.get("replacement", ""))
        if quote and quote in text:
            text = text.replace(quote, replacement, 1)
            applied += 1
        else:
            failed.append(quote)
    return text, PatchResult(applied=applied, failed_quotes=failed)


def revise_with_patches(
    written: WrittenSection,
    retrieved: dict[str, list[RetrievedChunk]],
    feedback: str,
) -> WrittenSection | None:
    """Кръпкова ревизия: поправя само проблемните абзаци (много по-евтино
    от пълно пренаписване — не плащаме повторно изхода на целия раздел).

    Returns:
        Нов WrittenSection, или None при провал (непарсваем JSON / ненамерен
        quote) — тогава извикващият пада обратно към пълен write_section().
    """
    user_content = (
        f"ТЕКСТ НА РАЗДЕЛ {written.section.index} „{written.section.title}“:\n\n"
        f"{written.text}\n\n"
        f"ИЗТОЧНИЦИ:\n\n{_format_sources(retrieved)}\n\n"
        f"ЗАБЕЛЕЖКИ ОТ REVIEWER:\n{feedback}"
    )
    try:
        raw = anthropic_client.complete(
            system=PATCH_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_content}],
            max_tokens=4000,
            temperature=0.1,
            role="writer",
        )
        patches = anthropic_client.extract_json_array(raw)
    except anthropic_client.BudgetExceededError:
        raise
    except Exception as exc:
        log.warning("Кръпковата ревизия се провали (%s) — пълно пренаписване", exc)
        return None

    if not patches:
        # reviewer имаше забележки, но редакторът не върна кръпки —
        # не приемаме мълчаливо стария текст за поправен
        log.warning("Редакторът не върна кръпки — пълно пренаписване")
        return None

    new_text, result = apply_patches(written.text, patches)
    if result.failed_quotes:
        log.warning(
            "%d кръпки с ненамерен quote (напр. „%.60s“) — пълно пренаписване",
            len(result.failed_quotes), result.failed_quotes[0],
        )
        return None

    log.info("Раздел %d: %d кръпки приложени", written.section.index, result.applied)
    sources_used = sorted({m.group(1).strip() for m in CITATION_RE.finditer(new_text)})
    return WrittenSection(
        section=written.section,
        text=new_text,
        sources_used=sources_used,
        placeholder_count=new_text.count(config.CITATION_PLACEHOLDER),
    )


_GROUP_LABELS = {
    "facts": "РЕГИСТЪР НА ФАКТИТЕ (одобрени канонични стойности — с приоритет)",
    "tender": "ТЕКУЩА ТРЪЖНА ДОКУМЕНТАЦИЯ",
    "schedule": "ЛИНЕЕН ГРАФИК (срокове, ресурси, последователност)",
    "regulations": "НОРМАТИВНИ АКТОВЕ",
    "offers": "СТАРИ ОФЕРТИ (референция за стил и технология)",
}


@dataclass
class WrittenSection:
    section: Section
    text: str
    sources_used: list[str]
    placeholder_count: int


def _format_sources(retrieved: dict[str, list[RetrievedChunk]]) -> str:
    parts: list[str] = []
    for key, label in _GROUP_LABELS.items():
        chunks = retrieved.get(key) or []
        if not chunks:
            continue
        parts.append(f"=== {label} ===")
        for chunk in chunks:
            parts.append(f"{chunk.citation()}\n{chunk.text}\n")
    if not parts:
        parts.append("(няма намерени източници — използвай "
                     f"{config.CITATION_PLACEHOLDER} за всеки конкретен факт)")
    return "\n".join(parts)


def build_cache_prefix(document_context: str) -> str:
    """Кешираният префикс: правилата + пълният текст на образеца.

    Байт-стабилен за целия рън и между поръчките — точно затова кешът работи.
    Всичко, което се мени от слот на слот (целеви обем, източници, brief),
    стои СЛЕД него.
    """
    return (
        WRITER_SYSTEM_PROMPT
        + TEMPLATE_RULES
        + "\n=== ПЪЛЕН ТЕКСТ НА ОБРАЗЕЦА (стабилна част, вече одобрена) ===\n"
        + document_context
        + "\n=== КРАЙ НА ОБРАЗЕЦА ===\n"
    )


def write_section(
    section: Section,
    retrieved: dict[str, list[RetrievedChunk]],
    previous_text: str | None = None,
    feedback: str | None = None,
    requirements: list[str] | None = None,
    document_context: str | None = None,
) -> WrittenSection:
    """Пише (или преработва) един раздел от предложението.

    Args:
        section: Спецификация на раздела (от section_planner)
        retrieved: Релевантни чанкове по колекция (от rag_retriever)
        previous_text: При ревизия — предишният текст на раздела
        feedback: При ревизия — забележките от citation_checker
        requirements: Изисквания от матрицата, които разделът ТРЯБВА да покрие
        document_context: Пълният текст на образеца. Когато е подаден,
            писарят вижда ЦЕЛИЯ документ, а не само своя раздел — това е
            поправката за разделите, писани „на сляпо“ един спрямо друг.
            Подава се като кеширан префикс, затова не оскъпява всеки слот.

    Returns:
        WrittenSection с готов текст + метаданни
    """
    target_chars = int(section.target_pages * config.CHARS_PER_PAGE)
    structure = STRUCTURE_TMPL.format(
        target_pages=section.target_pages, target_chars=target_chars
    )
    if document_context:
        cache_prefix = build_cache_prefix(document_context)
        system = structure
    else:
        cache_prefix = None
        system = WRITER_SYSTEM_PROMPT + structure

    slot_key = getattr(section, "slot_key", None)
    heading = (
        f"СЛОТ [[SLOT: {slot_key}]] — РАЗДЕЛ {section.index}: {section.title}\n"
        if slot_key
        else f"РАЗДЕЛ {section.index}: {section.title}\n"
    )
    user_parts = [
        heading,
        f"BRIEF: {section.brief}\n\n",
    ]
    if requirements:
        user_parts.append(
            "ИЗИСКВАНИЯ ОТ ВЪЗЛОЖИТЕЛЯ, на които този раздел ТРЯБВА да "
            "отговори (всяко от тях трябва да е адресирано в текста):\n"
            + "\n".join(f"- {r}" for r in requirements)
            + "\n\n"
        )
    user_parts += [
        "ИЗТОЧНИЦИ:\n",
        _format_sources(retrieved),
    ]
    if previous_text and feedback:
        user_parts += [
            "\n\nТова е РЕВИЗИЯ. Предишен текст на раздела:\n\n",
            previous_text,
            "\n\nЗАБЕЛЕЖКИ ОТ REVIEWER (поправи всяка — добави цитат от източниците "
            f"или замени твърдението с {config.CITATION_PLACEHOLDER}):\n",
            feedback,
            "\n\nВърни пълния поправен текст на раздела.",
        ]
    else:
        user_parts.append("\n\nНапиши пълния текст на раздела.")

    text = anthropic_client.complete(
        system=system,
        messages=[{"role": "user", "content": "".join(user_parts)}],
        max_tokens=config.WRITER_MAX_TOKENS,
        temperature=0.3,
        role="writer",
        cache_prefix=cache_prefix,
    ).strip()

    sources_used = sorted({m.group(1).strip() for m in CITATION_RE.finditer(text)})
    placeholder_count = text.count(config.CITATION_PLACEHOLDER)
    log.info(
        "Раздел %d: %d символа, %d източника, %d плейсхолдера",
        section.index, len(text), len(sources_used), placeholder_count,
    )
    return WrittenSection(
        section=section,
        text=text,
        sources_used=sources_used,
        placeholder_count=placeholder_count,
    )
