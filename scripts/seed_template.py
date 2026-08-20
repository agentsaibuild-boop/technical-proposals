"""Създава templates/obrazec_tp.docx от templates/seed/*.md.

Пуска се ЕДНОКРАТНО, за да се роди образецът. След това източникът на
истината е DOCX файлът — експертът го редактира в Word и скриптът повече не
се пуска срещу него (иначе редакциите се губят). Затова има --force.

Употреба (от корена на проекта):
    .venv\\Scripts\\python scripts/seed_template.py
    .venv\\Scripts\\python scripts/seed_template.py --force   # презаписва
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

from src import template as template_mod  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = ROOT / "templates" / "seed"
OUT_PATH = ROOT / "templates" / "obrazec_tp.docx"


def _setup_styles(document) -> None:
    from docx.shared import Pt

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    paragraph = normal.paragraph_format
    paragraph.space_after = Pt(6)
    paragraph.line_spacing = 1.15
    template_mod.ensure_slot_style(document)


def _add_title_page(document, title: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    heading = document.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = heading.add_run(title)
    run.bold = True
    run.font.size = Pt(16)

    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.add_run(
        "по обществена поръчка с предмет:"
    ).italic = True

    slot = document.add_paragraph(
        "SLOT: predmet_poruchka | 0.2 | Предметът на поръчката ДОСЛОВНО, "
        "както е обявен в ЦАИС.",
        style=template_mod.SLOT_STYLE,
    )
    slot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    document.add_page_break()


def _render_markdown(document, text: str) -> None:
    """Markdown от seed файл → абзаци. `<!-- SLOT: ... -->` става слот."""
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("<!-- SLOT:") and line.endswith("-->"):
            body = line[len("<!-- ") : -len(" -->")].strip()
            document.add_paragraph(body, style=template_mod.SLOT_STYLE)
        elif line.startswith("### "):
            document.add_heading(line[4:].strip(), level=3)
        elif line.startswith("## "):
            document.add_heading(line[3:].strip(), level=2)
        elif line.startswith("# "):
            document.add_heading(line[2:].strip(), level=1)
        elif line.startswith(("- ", "* ")):
            document.add_paragraph(line[2:].strip(), style="List Bullet")
        else:
            document.add_paragraph(line)


def build(force: bool = False) -> Path:
    import docx

    if OUT_PATH.exists() and not force:
        raise SystemExit(
            f"{OUT_PATH} вече съществува. Той е източникът на истината и се "
            "редактира в Word — презаписването губи редакциите. Ако наистина "
            "искаш да го пресъздадеш от seed файловете: --force"
        )

    manifest = yaml.safe_load((SEED_DIR / "manifest.yaml").read_text(encoding="utf-8"))

    document = docx.Document()
    _setup_styles(document)
    _add_title_page(document, manifest["title"])

    for entry in manifest["sections"]:
        path = SEED_DIR / entry["file"]
        if not path.exists():
            raise SystemExit(f"Липсва seed файл: {path}")
        _render_markdown(document, path.read_text(encoding="utf-8"))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(OUT_PATH))

    # Проверка веднага: слотовете от манифеста трябва да са в документа
    expected = ["predmet_poruchka"]
    for entry in manifest["sections"]:
        expected.extend(entry.get("slots") or [])
    problems = template_mod.validate(template_mod.load(OUT_PATH), expected)
    for problem in problems:
        print("ПРОБЛЕМ:", problem)
    if problems:
        raise SystemExit(f"Образецът е записан, но има {len(problems)} проблема.")

    slots = template_mod.discover_slots(template_mod.load(OUT_PATH))
    print(f"Записан {OUT_PATH} — {len(slots)} слота, "
          f"{sum(s.target_pages for s in slots):.1f} целеви страници генериран текст.")
    return OUT_PATH


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true",
                        help="презаписва съществуващ образец")
    build(force=parser.parse_args().force)
