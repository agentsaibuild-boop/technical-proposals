"""Пълният поток за конкретна поръчка, без API и без chromadb.

структура (от Методиката) → дейности (от графика/КСС) → работен образец →
план по слотовете → писане с контекст → експорт В образеца → метрики.

Това е потокът след IMPROVEMENTS.md §0: структурата вече не е фиксирана, а
разделите за технология се разгръщат дейност по дейност с таблица за всяка.
"""

from __future__ import annotations

import sys
from pathlib import Path

import docx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import activities as activities_mod  # noqa: E402
from src import assembly, config, structure  # noqa: E402
from src import template as template_mod  # noqa: E402
from src.rag_retriever import RetrievedChunk  # noqa: E402

TENDER_TEXT = """=== ФАЙЛ: Методика за оценка.pdf ===
Показател П1: Технологична последователност на изпълнението.
Показател П2: Управление на риска.

=== ФАЙЛ: Указания към участниците.pdf ===
Техническото предложение съдържа: технологична последователност,
организация на дейностите, контрол на качеството и управление на риска.
"""

SCHEDULE_TEXT = """=== ФАЙЛ: Линеен график.pdf ===
Разкъртване на асфалтова настилка
Изпълнение на линеен изкоп
Полагане на пясъчна възглавница
Монтаж на тръби
"""


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", True)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", False)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path / "processed")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "CHECKPOINT_DIR", tmp_path / "processed" / "sections")
    monkeypatch.setattr(config, "UPLOADS_DIR", tmp_path / "uploads")

    from src import chat_handler, rag_retriever

    def fake_retrieve(title, brief, sources=None):
        return {"tender": [RetrievedChunk(
            text="Изпълнителят организира работата на етапи.",
            source="Методика за оценка.pdf", page=4, score=0.8,
            chunk_id="m:4:abc", start=10, end=55,
        )]}

    monkeypatch.setattr(rag_retriever, "retrieve_for_section", fake_retrieve)
    monkeypatch.setattr(chat_handler.intake, "build_planner_context", lambda: "")
    monkeypatch.setattr(chat_handler.requirements_matrix, "load", lambda: [])
    monkeypatch.setattr(chat_handler.requirements_matrix,
                        "requirements_for_section", lambda i: [])
    monkeypatch.setattr(chat_handler.facts_registry, "approved_facts_chunk",
                        lambda: None)
    monkeypatch.setattr(chat_handler, "_load_documents",
                        lambda p: [("Линеен график.pdf", SCHEDULE_TEXT)])
    return chat_handler


# ---------------------------------------------------------------------------
# Структура
# ---------------------------------------------------------------------------


def test_structure_is_derived_and_persisted(sandbox):
    sections, notes = sandbox.derive_structure(TENDER_TEXT)
    assert len(sections) >= 4
    assert any(s.per_activity for s in sections), \
        "разделът за технология се разгръща по дейности"
    assert any(s.scored for s in sections), "оценяваните показатели се отбелязват"

    loaded, _ = structure.load()
    assert [s.number for s in loaded] == [s.number for s in sections]
    assert loaded[0].key.startswith("s")


def test_structure_keys_are_slot_safe():
    section = structure.RequiredSection(number="1.2.3", title="Т", brief="",
                                        target_pages=1.0)
    assert section.key == "s1_2_3"
    assert template_mod.parse_slot_line(f"SLOT: {section.key} | 1 | х") is not None
    assert section.level == 3


def test_fallback_scheme_loads_from_archive_extract(tmp_path, monkeypatch):
    import yaml

    directory = tmp_path / "schemes"
    directory.mkdir()
    path = directory / "test.yaml"
    path.write_text(yaml.safe_dump({"sections": [
        {"number": "1", "title": "ОРГАНИЗАЦИЯ", "target_pages": 12.0,
         "topics": ["organizaciya"], "per_activity": False},
    ]}, allow_unicode=True), encoding="utf-8")

    sections = structure.load_scheme(path)
    assert len(sections) == 1
    assert sections[0].title == "ОРГАНИЗАЦИЯ"
    assert "подадена оферта" in sections[0].source


# ---------------------------------------------------------------------------
# Дейности
# ---------------------------------------------------------------------------


def test_activities_are_extracted_with_sources(sandbox):
    found = sandbox.extract_activities()
    assert found, "графикът дава дейности"
    assert all(a.source for a in found), "всяка дейност носи източника си"
    assert activities_mod.load(), "записват се на диск за преглед от човек"


def test_activity_card_rows_carry_only_known_values():
    bare = activities_mod.Activity(index=1, name="Изкоп")
    rows = bare.card_rows()
    assert rows[0] == ["Елемент", "Обезпечаване"]
    assert len(rows) == 1, "без данни — без измислени редове"

    full = activities_mod.Activity(
        index=2, name="Изкоп", duration_days="4 календарни дни",
        day_range="от ден 5 до ден 8", crew=["Багерист"],
        machinery=["Багер универсален"], quantity="120 м3",
    )
    labels = [r[0] for r in full.card_rows()]
    assert labels == ["Елемент", "Срок", "Количество", "Работна сила",
                      "Механизация и оборудване"]


def test_activity_gaps_are_reported():
    problems = activities_mod.gaps([activities_mod.Activity(index=1, name="Изкоп")])
    assert any("без срок" in p for p in problems)
    assert any("хора и техника" in p for p in problems)


# ---------------------------------------------------------------------------
# Сглобяване на работния образец
# ---------------------------------------------------------------------------


def test_working_template_expands_per_activity_sections(sandbox):
    sandbox.derive_structure(TENDER_TEXT)
    sandbox.extract_activities()
    path, slots, warnings = sandbox.build_working_template()

    assert path.exists()
    document = template_mod.load(path)
    keys = [s.key for s in template_mod.discover_slots(document)]
    assert len(keys) == slots
    assert len(set(keys)) == len(keys), "ключовете са уникални"
    assert template_mod.validate(document) == []

    sections, _ = structure.load()
    per_activity = next(s for s in sections if s.per_activity)
    activity_slots = [k for k in keys if k.startswith(per_activity.key + "_a")]
    assert len(activity_slots) == len(activities_mod.load()), \
        "по един слот на дейност"

    # указанието за таблицата стига до писаря
    briefs = [s.brief for s in template_mod.discover_slots(document)]
    assert any("Елемент | Обезпечаване" in b for b in briefs)


def test_working_template_embeds_library_blocks_without_repeating(sandbox):
    library = {
        "organizaciya": ["Блок за организация едно.", "Блок за организация две."],
        "riskove": ["Блок за риска."],
    }
    sections = [
        structure.RequiredSection(number="1", title="ОРГАНИЗАЦИЯ", brief="",
                                  target_pages=3.0, topics=["organizaciya"]),
        structure.RequiredSection(number="2", title="ОРГАНИЗАЦИЯ 2", brief="",
                                  target_pages=3.0, topics=["organizaciya"]),
        structure.RequiredSection(number="3", title="РИСК", brief="",
                                  target_pages=2.0, topics=["riskove"]),
    ]
    document, slots = assembly.build(sections, [], library=library)
    body = "\n".join(p.text for p in document.paragraphs)

    assert body.count("Блок за организация едно.") == 1, "блок не се повтаря"
    assert "Блок за риска." in body
    assert slots == 4  # три раздела + предметът на поръчката


def test_working_template_without_activities_still_valid(sandbox):
    sandbox.derive_structure(TENDER_TEXT)
    activities_mod.clear()
    path, slots, warnings = sandbox.build_working_template()
    assert path.exists()
    assert any("по дейности" in w for w in warnings)
    assert template_mod.validate(template_mod.load(path)) == []


# ---------------------------------------------------------------------------
# Пълният път
# ---------------------------------------------------------------------------


def test_full_run_writes_into_the_per_tender_template(sandbox):
    sandbox.derive_structure(TENDER_TEXT)
    sandbox.extract_activities()
    sandbox.build_working_template()

    assert sandbox.template_path() == assembly.working_template_path(), \
        "ползва се образецът на ТАЗИ поръчка, не общият"

    plan = sandbox.generate_plan(TENDER_TEXT)
    slots = template_mod.discover_slots(template_mod.load(sandbox.template_path()))
    assert len(plan) == len(slots)
    assert all(s.slot_key for s in plan)

    reports, stop = sandbox.write_full_proposal(plan)
    assert stop is None and len(reports) == len(plan)

    path, warnings = sandbox.export(reports, mode="draft")
    assert path.exists()
    assert warnings == [], warnings

    document = docx.Document(str(path))
    body = "\n".join(p.text for p in document.paragraphs)
    assert not [p for p in document.paragraphs
                if p.style.name == template_mod.SLOT_STYLE]
    assert "SLOT:" not in body
    assert "[източник: Методика за оценка.pdf, стр. 4]" in body

    # по една карта `Елемент | Обезпечаване` на дейност — в подадените оферти
    # това е по-голямата част от обема (виж IMPROVEMENTS.md §0)
    assert len(document.tables) >= len(activities_mod.load())
    card = document.tables[0]
    assert [c.text for c in card.rows[0].cells] == ["Елемент", "Обезпечаване"]
    labels = [row.cells[0].text for row in card.rows]
    assert "Срок" in labels

    # домашен стил: никъде няма стил „Heading“
    assert not [p for p in document.paragraphs
                if p.style.name.startswith("Heading")]


def test_new_tender_clears_structure_activities_and_template(
    sandbox, tmp_path, monkeypatch
):
    sandbox.derive_structure(TENDER_TEXT)
    sandbox.extract_activities()
    sandbox.build_working_template()
    assert assembly.working_template_path().exists()

    # индексирането иска chromadb; тук проверяваме само нулирането
    source = tmp_path / "Техническа спецификация.docx"
    docx.Document().save(str(source))
    md = tmp_path / "spec.md"
    md.write_text("Текст на спецификацията.", encoding="utf-8")
    monkeypatch.setattr(sandbox.document_indexer, "reset_collection",
                        lambda name: None)
    monkeypatch.setattr(sandbox.document_indexer, "convert_to_markdown",
                        lambda path, output_dir=None: md)
    monkeypatch.setattr(sandbox.document_indexer, "chunk_markdown",
                        lambda path, source_name=None: [])
    monkeypatch.setattr(sandbox.document_indexer, "_index_chunks",
                        lambda chunks, collection: 0)
    monkeypatch.setattr(sandbox.document_indexer, "pop_warnings", lambda: [])
    sandbox.index_tender([source])

    assert structure.load() == ([], [])
    assert activities_mod.load() == []
    assert not assembly.working_template_path().exists(), \
        "образецът от старата поръчка не важи за новата"
