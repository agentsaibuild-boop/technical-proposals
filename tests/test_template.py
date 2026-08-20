"""Тестове за образеца (Stage 2) — откриване, валидация и попълване на слотове."""

from __future__ import annotations

import sys
from pathlib import Path

import docx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import template as template_mod  # noqa: E402
from src.export_docx import iter_markdown_blocks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT / "templates" / "obrazec_tp.docx"


def _doc():
    document = docx.Document()
    template_mod.ensure_slot_style(document)
    return document


def _slot(document, text):
    return document.add_paragraph(text, style=template_mod.SLOT_STYLE)


# ---------------------------------------------------------------------------
# Разбор на реда на слота
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line,expected",
    [
        ("SLOT: org | 2.5 | Опиши организацията", ("org", 2.5, "Опиши организацията")),
        ("SLOT: org|2,5|Опиши", ("org", 2.5, "Опиши")),
        ("SLOT: org", ("org", 1.0, "")),
        ("  SLOT:   org_2   ", ("org_2", 1.0, "")),
    ],
)
def test_parse_slot_line(line, expected):
    assert template_mod.parse_slot_line(line) == expected


@pytest.mark.parametrize("line", ["обикновен текст", "SLOT: 2Bad | 1 | x", "SLOT:"])
def test_parse_slot_line_rejects_malformed(line):
    assert template_mod.parse_slot_line(line) is None


# ---------------------------------------------------------------------------
# Откриване и валидация
# ---------------------------------------------------------------------------


def test_discover_slots_in_document_order():
    document = _doc()
    document.add_paragraph("Boilerplate текст.")
    _slot(document, "SLOT: first | 1 | Първи")
    document.add_paragraph("Още boilerplate.")
    _slot(document, "SLOT: second | 2.5 | Втори")

    slots = template_mod.discover_slots(document)
    assert [s.key for s in slots] == ["first", "second"]
    assert slots[1].target_pages == 2.5
    assert slots[1].target_chars == 7500  # 2.5 * CHARS_PER_PAGE


def test_validate_catches_cleared_style():
    """Точната авария, заради която слотовете са със стил, а не с {{ТОКЕН}}."""
    document = _doc()
    document.add_paragraph("SLOT: org | 2 | Експертът е изчистил стила")

    problems = template_mod.validate(document)
    assert len(problems) == 1
    assert "изглежда като слот" in problems[0]
    assert "Slot" in problems[0]


def test_validate_catches_duplicate_keys():
    document = _doc()
    _slot(document, "SLOT: org | 1 | Първи")
    _slot(document, "SLOT: org | 1 | Дубликат")

    problems = template_mod.validate(document)
    assert any("се повтаря" in p for p in problems)


def test_validate_catches_malformed_slot_line():
    document = _doc()
    _slot(document, "тук трябваше да има SLOT ред")

    problems = template_mod.validate(document)
    assert any("не се чете" in p for p in problems)


def test_validate_reports_manifest_mismatch():
    document = _doc()
    _slot(document, "SLOT: present | 1 | Има го")

    problems = template_mod.validate(document, expected_keys=["present", "absent"])
    assert any("липсват в образеца" in p and "absent" in p for p in problems)

    problems = template_mod.validate(document, expected_keys=[])
    assert any("ги няма в манифеста" in p and "present" in p for p in problems)


def test_validate_clean_document_has_no_problems():
    document = _doc()
    document.add_heading("Раздел", level=1)
    document.add_paragraph("Boilerplate.")
    _slot(document, "SLOT: org | 1 | Указание")
    assert template_mod.validate(document, expected_keys=["org"]) == []


# ---------------------------------------------------------------------------
# Контекст за писаря
# ---------------------------------------------------------------------------


def test_boilerplate_text_marks_slots_and_is_stable():
    document = _doc()
    document.add_heading("Организация", level=2)
    document.add_paragraph("Boilerplate абзац.")
    document.add_paragraph("Точка", style="List Bullet")
    _slot(document, "SLOT: org | 1 | Указанието НЕ трябва да изтича в контекста")

    text = template_mod.boilerplate_text(document)
    assert "## Организация" in text
    assert "- Точка" in text
    assert "[[SLOT: org]]" in text
    assert "Указанието" not in text, "указанието към писаря не е част от документа"
    # байт-стабилност: кешираният префикс не бива да се мени между извиквания
    assert text == template_mod.boilerplate_text(document)


# ---------------------------------------------------------------------------
# Попълване
# ---------------------------------------------------------------------------


def test_fill_replaces_slot_and_preserves_surroundings():
    document = _doc()
    document.add_heading("Заглавие", level=1)
    before = document.add_paragraph("Boilerplate преди.")
    _slot(document, "SLOT: org | 1 | Указание")
    document.add_paragraph("Boilerplate след.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Клетка"

    filled, warnings = template_mod.fill(
        document, {"org": "## Подзаглавие\nГенериран абзац.\n- Точка"}
    )
    assert warnings == []

    texts = [p.text for p in filled.paragraphs]
    styles = [p.style.name for p in filled.paragraphs]
    assert "Boilerplate преди." in texts and "Boilerplate след." in texts
    assert "Генериран абзац." in texts
    assert "SLOT: org | 1 | Указание" not in texts, "слотът трябва да е премахнат"
    assert "Slot" not in styles, "не бива да остава абзац със стил Slot"
    # домашен стил: заглавията са получер Normal, не стил „Heading“ — в нито
    # един подаден документ няма Heading стилове (виж IMPROVEMENTS.md §0)
    assert "Heading 2" not in styles
    assert "List Bullet" in styles
    heading = next(p for p in filled.paragraphs if p.text == "Подзаглавие")
    assert heading.style.name == "Normal"
    assert all(r.bold for r in heading.runs)
    # съседството е запазено: генерираното е между двата boilerplate абзаца
    assert texts.index("Boilerplate преди.") < texts.index("Генериран абзац.")
    assert texts.index("Генериран абзац.") < texts.index("Boilerplate след.")
    assert filled.tables[0].cell(0, 0).text == "Клетка", "таблицата е непокътната"
    assert before.text == "Boilerplate преди."


def test_fill_warns_about_unfilled_slot_instead_of_silently_dropping():
    document = _doc()
    _slot(document, "SLOT: org | 1 | Указание")

    filled, warnings = template_mod.fill(document, {})
    assert len(warnings) == 1 and "org" in warnings[0]
    # слотът остава видим в документа — по-добре видимо указание, отколкото
    # мълчаливо липсващ раздел
    assert any("SLOT: org" in p.text for p in filled.paragraphs)


def test_iter_markdown_blocks_maps_styles():
    blocks = list(iter_markdown_blocks("# Едно\n## Две\n### Три\n- точка\nобикновен"))
    assert blocks == [
        ("Едно", "Normal"),
        ("Две", "Normal"),
        ("Три", "Normal"),
        ("точка", "List Bullet"),
        ("обикновен", "Normal"),
    ]


def test_iter_blocks_recognises_pipe_tables():
    from src.export_docx import iter_blocks

    blocks = list(iter_blocks(
        "Текст.\n| Елемент | Обезпечаване |\n| --- | --- |\n"
        "| Срок | 4 календарни дни |\nСлед таблицата."
    ))
    kinds = [b.kind for b in blocks]
    assert kinds == ["para", "table", "para"]
    assert blocks[1].rows == [["Елемент", "Обезпечаване"],
                              ["Срок", "4 календарни дни"]]


def test_fill_inserts_table_at_the_slot_position():
    document = _doc()
    document.add_paragraph("Преди.")
    _slot(document, "SLOT: org | 1 | Указание")
    document.add_paragraph("След.")

    filled, warnings = template_mod.fill(document, {
        "org": "| Елемент | Обезпечаване |\n| --- | --- |\n| Срок | 4 дни |"
    })
    assert warnings == []
    assert len(filled.tables) == 1
    assert filled.tables[0].cell(1, 0).text == "Срок"
    # таблицата стои МЕЖДУ двата boilerplate абзаца, а не в края
    body = [el.tag.split("}")[-1] for el in filled.element.body]
    assert body.index("tbl") < len(body) - 2


# ---------------------------------------------------------------------------
# Истинският образец
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not TEMPLATE_PATH.exists(), reason="образецът още не е създаден")
def test_real_template_is_valid_against_manifest():
    import yaml

    manifest = yaml.safe_load(
        (ROOT / "templates" / "seed" / "manifest.yaml").read_text(encoding="utf-8")
    )
    expected = ["predmet_poruchka"]
    for entry in manifest["sections"]:
        expected.extend(entry.get("slots") or [])

    document = template_mod.load(TEMPLATE_PATH)
    assert template_mod.validate(document, expected) == []
    assert len(template_mod.discover_slots(document)) == len(expected)


@pytest.mark.skipif(not TEMPLATE_PATH.exists(), reason="образецът още не е създаден")
def test_real_template_fills_end_to_end():
    document = template_mod.load(TEMPLATE_PATH)
    slots = template_mod.discover_slots(document)
    filled, warnings = template_mod.fill(
        document, {s.key: f"Текст за {s.key}." for s in slots}
    )
    assert warnings == []
    assert not [p for p in filled.paragraphs
                if p.style.name == template_mod.SLOT_STYLE]
