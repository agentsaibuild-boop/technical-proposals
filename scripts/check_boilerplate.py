"""Проверява, че boilerplate текстът няма ангажименти и данни за конкретен обект.

Правилото: текст влиза в образеца САМО ако не съдържа ангажимент и не съдържа
факт за конкретна поръчка — никакви срокове, бройки, количества, цени, дати,
имена на обекти. Тези неща са слотове, винаги.

Причината е конкретна: гейтовете вече не блокират експорта. Ако в стабилния
текст попадне число от минала оферта, то ще влиза във ВСЯКА следваща оферта,
мълчаливо и без нищо да го хване. Този скрипт е това нещо.

Употреба (от корена на проекта):
    .venv\\Scripts\\python scripts/check_boilerplate.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = ROOT / "templates" / "seed"

# Ред със слот — целият ред е указание към писаря, не е boilerplate
SLOT_LINE_RE = re.compile(r"^\s*<!--\s*SLOT:", re.IGNORECASE)
HEADING_RE = re.compile(r"^\s*#{1,6}\s")

# Мерни единици и стойности, които са ангажимент
UNIT_RE = re.compile(
    r"\b\d[\d\s.,]*\s*"
    r"(?:дни|ден|дена|седмиц\w*|месец\w*|години|година|часа|час|"
    r"м2|м²|м3|м³|кв\.?\s*м|куб\.?\s*м|мм|см|м|км|"
    r"бр\.?|броя|тона|тон|кг|л\b|"
    r"лв\.?|лева|евро|%|MPa|МПа|kW|кВт)\b",
    re.IGNORECASE,
)

# Пари и проценти, изписани другояче
MONEY_RE = re.compile(r"\b\d[\d\s.,]*\s*(?:лв|лева|евро|EUR|BGN)\b", re.IGNORECASE)

# Конкретни нормативни препратки — забранени, докато нормативите ги няма в
# knowledge/ (normative_mode: generic в манифеста)
ARTICLE_RE = re.compile(r"\bчл\.\s*\d+", re.IGNORECASE)

# Дати
DATE_RE = re.compile(
    r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|"
    r"\b(?:януари|февруари|март|април|май|юни|юли|август|септември|октомври|"
    r"ноември|декември)\b",
    re.IGNORECASE,
)

# Числа с думи, които почти винаги значат ангажимент
COMMITMENT_RE = re.compile(
    r"\b(?:не\s+по-късно\s+от|в\s+срок\s+от|най-малко|минимум|максимум|"
    r"не\s+повече\s+от|не\s+по-малко\s+от)\b[^.]{0,40}\d",
    re.IGNORECASE,
)

CHECKS = [
    (UNIT_RE, "число с мерна единица — това е ангажимент, мястото му е в слот"),
    (MONEY_RE, "парична сума"),
    (DATE_RE, "дата или месец"),
    (COMMITMENT_RE, "количествен ангажимент („в срок от N“, „минимум N“)"),
    (ARTICLE_RE, "конкретна нормативна препратка (чл. N) при normative_mode: "
                 "generic — нормативите още не са в knowledge/, затова "
                 "номерът не може да бъде проверен"),
]


def check_line(line: str) -> list[str]:
    if SLOT_LINE_RE.match(line) or HEADING_RE.match(line):
        return []  # указанието към писаря и номерацията на заглавията не са текст
    problems = []
    for pattern, reason in CHECKS:
        match = pattern.search(line)
        if match:
            problems.append(f"{reason}: „{match.group(0).strip()}“")
    return problems


def main() -> int:
    manifest = yaml.safe_load((SEED_DIR / "manifest.yaml").read_text(encoding="utf-8"))
    generic = manifest.get("normative_mode") == "generic"

    findings: list[str] = []
    checked = 0
    for entry in manifest["sections"]:
        path = SEED_DIR / entry["file"]
        if not path.exists():
            findings.append(f"{entry['file']}: липсва")
            continue
        for number, line in enumerate(
            path.read_text(encoding="utf-8").split("\n"), start=1
        ):
            checked += 1
            for problem in check_line(line):
                if not generic and problem.startswith("конкретна нормативна"):
                    continue
                findings.append(f"{entry['file']}:{number}: {problem}")

    if findings:
        print(f"{len(findings)} нарушения на правилото за boilerplate:\n")
        for finding in findings:
            print(" ", finding)
        print(
            "\nВсяко от тях трябва или да се махне от стабилния текст, или да "
            "се премести в слот. Стабилен текст с числа влиза във ВСЯКА "
            "следваща оферта."
        )
        return 1

    print(f"Проверени {checked} реда — няма ангажименти в стабилния текст.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
