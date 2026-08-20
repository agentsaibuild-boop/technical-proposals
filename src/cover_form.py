"""Придружаващият образец (`Образец № 1 — Техническо предложение`).

Това е късият документ отпред: кой подава, декларации, ПОЕТИТЕ СРОКОВЕ и
гаранционните срокове, и списък на приложенията. В подадените оферти е 2–5 хил.
символа, 35–50 абзаца, без таблици и без стилове за заглавия.

Работи се върху ОРИГИНАЛА на възложителя: отваря се неговият файл и се заменят
само местата за попълване. Формата е негова и не се пресъздава.

Срокове: те са ангажимент и НЕ се измислят тук. Взимат се от регистъра на
фактите (одобрени от човек) и се сверяват с това, което пише в самото
предложение — разминаване между придружаващия образец и приложението към него
е дефект, който комисия забелязва.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

# Празно място за попълване: поредица от точки/подчертавки или [....]
PLACEHOLDER_RE = re.compile(r"(?:\.{4,}|_{4,}|…{2,}|\[\s*\.{2,}\s*\])")

# Ред, който описва срок — по него се сверява предложението
DURATION_RE = re.compile(
    r"(\d[\d\s]*)\s*\(?[^)]*\)?\s*(календарни\s+дни|дни|месеца|години)",
    re.IGNORECASE,
)


@dataclass
class FormField:
    """Едно място за попълване в образеца."""

    index: int          # индекс на абзаца
    label: str          # текстът около него, за да се разбере какво се иска
    placeholder: str    # какво стои там сега
    value: str = ""     # с какво се заменя
    source: str = ""    # откъде идва стойността


def find_fields(document) -> list[FormField]:
    """Местата за попълване в образеца на възложителя."""
    fields: list[FormField] = []
    for index, paragraph in enumerate(document.paragraphs):
        text = paragraph.text
        for match in PLACEHOLDER_RE.finditer(text):
            start = max(0, match.start() - 90)
            fields.append(FormField(
                index=index,
                label=" ".join(text[start:match.start()].split())[-90:],
                placeholder=match.group(0),
            ))
    return fields


def declared_durations(document) -> list[tuple[int, str, str]]:
    """Сроковете, декларирани в образеца: [(абзац, число, мярка)]."""
    found: list[tuple[int, str, str]] = []
    for index, paragraph in enumerate(document.paragraphs):
        for match in DURATION_RE.finditer(paragraph.text):
            number = " ".join(match.group(1).split())
            found.append((index, number, match.group(2).lower()))
    return found


def cross_check(document, proposal_text: str) -> list[str]:
    """Сверява сроковете от образеца с онова, което пише в предложението.

    Придружаващият образец носи ангажимента; приложението го обяснява. Ако
    двете се разминават, комисията вижда противоречие в собствената ти оферта.
    """
    problems: list[str] = []
    body = " ".join(proposal_text.split())
    for index, number, unit in declared_durations(document):
        needle = re.compile(
            rf"{re.escape(number)}\s*\(?[^)]*\)?\s*{re.escape(unit)}", re.IGNORECASE
        )
        if not needle.search(body):
            problems.append(
                f"Абзац {index + 1}: образецът декларира „{number} {unit}“, но "
                "този срок не се среща в предложението. Или образецът, или "
                "предложението е грешно — комисията ще види противоречието."
            )
    return problems


def fill(document, values: dict[int, str]) -> tuple[object, list[str]]:
    """Заменя местата за попълване. `values` е {индекс на абзац: стойност}.

    Замяната пази форматирането: пише се в съществуващия run, а не се
    пресъздава абзацът.
    """
    warnings: list[str] = []
    for index, value in sorted(values.items()):
        if index >= len(document.paragraphs):
            warnings.append(f"Няма абзац {index} в образеца — пропуснат.")
            continue
        paragraph = document.paragraphs[index]
        replaced = False
        for run in paragraph.runs:
            if PLACEHOLDER_RE.search(run.text):
                run.text = PLACEHOLDER_RE.sub(value, run.text, count=1)
                replaced = True
                break
        if not replaced:
            # мястото за попълване е разкъсано между няколко run-а — сглобява
            # се текстът на абзаца и се пише в първия run
            joined = paragraph.text
            if PLACEHOLDER_RE.search(joined):
                new_text = PLACEHOLDER_RE.sub(value, joined, count=1)
                for run in paragraph.runs[1:]:
                    run.text = ""
                if paragraph.runs:
                    paragraph.runs[0].text = new_text
                else:
                    paragraph.add_run(new_text)
                replaced = True
        if not replaced:
            warnings.append(
                f"Абзац {index + 1}: не намерих място за попълване — провери "
                "ръчно."
            )
    return document, warnings


def suggest_values(fields: list[FormField], facts: list) -> dict[int, str]:
    """Свързва местата за попълване с одобрените канонични факти.

    Само одобрени факти — образецът носи ангажименти и не се пълни с
    предположения. Каквото не се намери, остава празно и се вижда от човека.
    """
    values: dict[int, str] = {}
    for field in fields:
        label = field.label.lower()
        for fact in facts:
            name = str(getattr(fact, "name", "")).lower()
            if not name:
                continue
            keywords = [w for w in re.split(r"\W+", name) if len(w) > 4]
            if keywords and any(k in label for k in keywords):
                values[field.index] = str(getattr(fact, "value", "")).strip()
                field.value = values[field.index]
                field.source = str(getattr(fact, "source", ""))
                break
    return values


def output_path(mode: str = "draft") -> Path:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = "chist" if mode == "clean" else "raboten"
    return config.OUTPUT_DIR / f"obrazec_tp_{suffix}.docx"


def export(source: Path, values: dict[int, str], proposal_text: str = "",
           mode: str = "draft") -> tuple[Path, list[str]]:
    """Попълва образеца на възложителя и записва копие. Оригиналът не се пипа."""
    import docx

    if not source.exists():
        raise FileNotFoundError(
            f"Няма образец на възложителя: {source}. Качи го със слот 1 "
            "(входното интервю го разпознава като „Образец на техническото "
            "предложение“)."
        )
    document = docx.Document(str(source))
    document, warnings = fill(document, values)
    if proposal_text:
        warnings += cross_check(document, proposal_text)

    remaining = find_fields(document)
    if remaining:
        warnings.append(
            f"Остават {len(remaining)} непопълнени места в образеца — попълни "
            "ги в Word преди подаване."
        )

    path = output_path(mode)
    document.save(str(path))
    log.info("Попълнен образец: %s (%d стойности, %d предупреждения)",
             path.name, len(values), len(warnings))
    return path, warnings
