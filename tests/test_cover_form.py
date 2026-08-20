"""Придружаващият образец — попълване на местата и сверяване със срока.

Формата е на възложителя: работи се върху неговия файл, а не се пресъздава.
"""

from __future__ import annotations

import sys
from pathlib import Path

import docx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, cover_form  # noqa: E402
from src.facts_registry import Fact  # noqa: E402


def _form(tmp_path: Path) -> Path:
    """Образец като реалните: Normal стилове, без таблици, точки за попълване."""
    document = docx.Document()
    document.add_paragraph("Образец № 1")
    document.add_paragraph("ТЕХНИЧЕСКО ПРЕДЛОЖЕНИЕ ЗА ИЗПЪЛНЕНИЕ НА ПОРЪЧКАТА")
    document.add_paragraph("от ............................................")
    document.add_paragraph("(наименование на участника)")
    document.add_paragraph(
        "Срок за изготвяне на технически проект – ............ календарни дни;"
    )
    document.add_paragraph(
        "Срок за извършване на предвидените СМР – 180 (сто и осемдесет) "
        "календарни дни;"
    )
    path = tmp_path / "Образец № 1.docx"
    document.save(str(path))
    return path


def test_find_fields_locates_placeholders(tmp_path):
    document = docx.Document(str(_form(tmp_path)))
    fields = cover_form.find_fields(document)
    assert len(fields) == 2
    assert "наименование" not in fields[0].label  # етикетът е ПРЕДИ мястото
    assert "от" in fields[0].label
    assert "технически проект" in fields[1].label


def test_fill_replaces_only_the_placeholder(tmp_path):
    path = _form(tmp_path)
    document = docx.Document(str(path))
    document, warnings = cover_form.fill(document, {2: "„РАЙКОМЕРС“ ЕАД"})
    assert warnings == []
    assert document.paragraphs[2].text == "от „РАЙКОМЕРС“ ЕАД"
    assert "(наименование на участника)" == document.paragraphs[3].text


def test_declared_durations_are_found(tmp_path):
    document = docx.Document(str(_form(tmp_path)))
    durations = cover_form.declared_durations(document)
    assert ("180", "календарни дни") in [(n, u) for _, n, u in durations]


def test_cross_check_catches_a_form_that_contradicts_the_proposal(tmp_path):
    """Разминаване между образеца и приложението е противоречие в самата оферта."""
    document = docx.Document(str(_form(tmp_path)))

    agreeing = "Срокът за СМР е 180 календарни дни съгласно графика."
    assert cover_form.cross_check(document, agreeing) == []

    disagreeing = "Срокът за СМР е 240 календарни дни съгласно графика."
    problems = cover_form.cross_check(document, disagreeing)
    assert problems and "180" in problems[0]


def test_suggest_values_uses_only_approved_facts(tmp_path):
    document = docx.Document(str(_form(tmp_path)))
    fields = cover_form.find_fields(document)
    facts = [Fact(category="срок", name="технически проект",
                  value="40 календарни дни", source="Договор.pdf", approved=True)]
    values = cover_form.suggest_values(fields, facts)
    assert values, "срокът от регистъра се предлага за съответното място"
    assert "40" in next(iter(values.values()))


def test_export_writes_a_copy_and_reports_remaining_blanks(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    source = _form(tmp_path)
    path, warnings = cover_form.export(
        source, {2: "„РАЙКОМЕРС“ ЕАД"},
        proposal_text="Срокът за СМР е 180 календарни дни.",
    )
    assert path.exists() and path != source
    assert docx.Document(str(source)).paragraphs[2].text.endswith("..."), \
        "оригиналът на възложителя не се пипа"
    assert any("непопълнени места" in w for w in warnings), \
        "оставащите празни места се съобщават, а не се маскират"


def test_export_without_source_explains_what_to_do(tmp_path):
    with pytest.raises(FileNotFoundError, match="Качи го"):
        cover_form.export(tmp_path / "няма.docx", {})
