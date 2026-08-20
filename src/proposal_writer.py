"""Write proposal sections with strict citation requirements."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from . import anthropic_client, config
from .rag_retriever import RetrievedChunk
from .section_planner import Section

log = logging.getLogger(__name__)

# A generated section must contain enough prose to be reviewable.  The
# proportional check catches obviously cut-off responses without requiring a
# model to hit the approximate page target exactly.
MIN_SECTION_CHARS = 120
MIN_TARGET_FRACTION = 0.05
MAX_MINIMUM_SECTION_CHARS = 800


class IncompleteGenerationError(RuntimeError):
    """Raised when model output is empty, truncated, or implausibly short."""


def _reset_response_meta() -> None:
    """Prevent stale metadata when a test/provider wrapper omits metadata."""
    anthropic_client.last_meta.update(
        {
            "stop_reason": None,
            "request_id": None,
            "truncated": False,
            "model": None,
            "input_tokens": None,
            "output_tokens": None,
        }
    )


def _response_meta() -> dict:
    """Return a detached, persistable snapshot of provider response metadata."""
    return {
        "stop_reason": anthropic_client.last_meta.get("stop_reason"),
        "request_id": anthropic_client.last_meta.get("request_id"),
        "truncated": bool(anthropic_client.last_meta.get("truncated")),
        "model": anthropic_client.last_meta.get("model"),
        "input_tokens": anthropic_client.last_meta.get("input_tokens"),
        "output_tokens": anthropic_client.last_meta.get("output_tokens"),
    }


def _validate_section_text(text: str, target_chars: int) -> None:
    """Reject output that cannot safely be treated as a completed section."""
    if anthropic_client.last_meta.get("truncated"):
        raise IncompleteGenerationError(
            "Writer response reached max_tokens; the section was not saved."
        )
    minimum = max(
        MIN_SECTION_CHARS,
        min(MAX_MINIMUM_SECTION_CHARS, int(target_chars * MIN_TARGET_FRACTION)),
    )
    if len(text.strip()) < minimum:
        raise IncompleteGenerationError(
            f"Writer returned only {len(text.strip())} characters; at least "
            f"{minimum} are required before this section can be completed."
        )

# Source names may contain commas, so match lazily up to the optional page
# suffix. Shared with citation_checker.
CITATION_RE = re.compile(
    r"\[източник:\s*([^\]]+?)\s*(?:,\s*стр\.\s*(\d+))?\s*\]"
)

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

СТРУКТУРА НА РАЗДЕЛА:
- Започни с кратко въведение (какво ще се описва)
- Развий темата с подточки, ако е нужно (## за подзаглавия, - за списъци)
- Завърши с кратък извод
- Целеви обем: {{target_pages}} страници (~{{target_chars}} символа)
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
    """Summary of deterministic patch application."""
    applied: int
    failed_quotes: list[str]


def apply_patches(text: str, patches: list[dict]) -> tuple[str, PatchResult]:
    """Apply each exact-substring patch once and report missing quotes."""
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
    """Revise with patches, returning ``None`` when a full rewrite is required."""
    user_content = (
        f"ТЕКСТ НА РАЗДЕЛ {written.section.index} „{written.section.title}“:\n\n"
        f"{written.text}\n\n"
        f"ИЗТОЧНИЦИ:\n\n{_format_sources(retrieved)}\n\n"
        f"ЗАБЕЛЕЖКИ ОТ REVIEWER:\n{feedback}"
    )
    try:
        _reset_response_meta()
        raw = anthropic_client.complete(
            system=PATCH_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_content}],
            max_tokens=4000,
            temperature=0.1,
            role="writer",
        )
        if anthropic_client.last_meta.get("truncated"):
            log.warning("Patch response was truncated; using a full rewrite")
            return None
        patches = anthropic_client.extract_json_array(raw)
    except anthropic_client.BudgetExceededError:
        raise
    except Exception as exc:
        log.warning("Кръпковата ревизия се провали (%s) — пълно пренаписване", exc)
        return None

    if not patches:
        # Reviewer feedback without patches must not silently accept old text.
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
        response_metadata={
            **written.response_metadata,
            "last_patch": _response_meta(),
        },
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
    response_metadata: dict = field(default_factory=dict)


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


def write_section(
    section: Section,
    retrieved: dict[str, list[RetrievedChunk]],
    previous_text: str | None = None,
    feedback: str | None = None,
    requirements: list[str] | None = None,
) -> WrittenSection:
    """Write or fully revise one proposal section from supplied evidence."""
    target_chars = int(section.target_pages * config.CHARS_PER_PAGE)
    system = WRITER_SYSTEM_PROMPT.format(
        target_pages=section.target_pages, target_chars=target_chars
    )

    user_parts = [
        f"РАЗДЕЛ {section.index}: {section.title}\n",
        f"BRIEF: {section.brief}\n\n",
    ]
    if requirements:
        user_parts.append(
            "ИЗИСКВАНИЯ ОТ ВЪЗЛОЖИТЕЛЯ, на които този раздел ТРЯБВА да "
            "отговори (всяко от тях трябва да е адресирано в текста). "
            "След абзаца, който адресира изискване, добави неговия маркер "
            "във формат [изискване: R-001]. Маркерът не е доказателство; "
            "задължителните и оценяваните изисквания трябва да имат и цитат "
            "към подаден източник в същия абзац:\n"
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

    _reset_response_meta()
    text = anthropic_client.complete(
        system=system,
        messages=[{"role": "user", "content": "".join(user_parts)}],
        max_tokens=config.WRITER_MAX_TOKENS,
        temperature=0.3,
        role="writer",
    ).strip()
    metadata = _response_meta()
    _validate_section_text(text, target_chars)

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
        response_metadata={"writer": metadata},
    )
