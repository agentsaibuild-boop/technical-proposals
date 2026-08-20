"""Пресъздава templates/obrazec_tp.md от образеца (DOCX).

DOCX е двоичен за git — `git diff` не показва нищо и не може да се проследи
кога и на какво се е сменила формулировка. Огледалото е обикновен текст,
комитва се до образеца и носи историята на ТЕКСТА. Източникът на истината
остава DOCX файлът; огледалото никога не се редактира ръчно.

Употреба (от корена на проекта):
    .venv\\Scripts\\python scripts/mirror_template.py
    .venv\\Scripts\\python scripts/mirror_template.py --check   # само проверява
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import template as template_mod  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOCX_PATH = ROOT / "templates" / "obrazec_tp.docx"
MD_PATH = ROOT / "templates" / "obrazec_tp.md"


def mirror(check: bool = False) -> int:
    document = template_mod.load(DOCX_PATH)

    problems = template_mod.validate(document)
    for problem in problems:
        print("ПРОБЛЕМ:", problem)

    text = template_mod.to_markdown(document)
    current = MD_PATH.read_text(encoding="utf-8") if MD_PATH.exists() else None

    if check:
        if current != text:
            print(
                "Огледалото е остаряло спрямо образеца. Пусни "
                "`python scripts/mirror_template.py` и комитни резултата."
            )
            return 1
        print("Огледалото е актуално.")
        return 1 if problems else 0

    if current != text:
        MD_PATH.write_text(text, encoding="utf-8")
        print(f"Обновен {MD_PATH.name} ({len(text)} символа).")
    else:
        print("Огледалото вече е актуално.")

    slots = template_mod.discover_slots(document)
    boilerplate = sum(
        len(line) for line in text.split("\n") if not line.startswith("[[SLOT:")
    )
    generated = sum(s.target_chars for s in slots)
    share = 100 * boilerplate / (boilerplate + generated) if generated else 100.0
    print(
        f"{len(slots)} слота | boilerplate ~{boilerplate} символа | "
        f"целеви генериран текст ~{generated} символа | "
        f"дял boilerplate ~{share:.0f}%"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="не записва; излиза с код 1, ако огледалото е остаряло")
    raise SystemExit(mirror(check=parser.parse_args().check))
