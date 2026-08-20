"""Тестове за статуса на входа — липсите стават видими предупреждения."""

import pytest

from src import chat_handler, config, document_indexer, intake, structure


@pytest.fixture(autouse=True)
def _isolate_structure(tmp_path, monkeypatch):
    """Структурата и дейностите са per поръчка — държим ги в tmp за всеки тест."""
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path / "processed")
    yield


def _with_structure(per_activity=False):
    """Изведена структура + сглобен работен образец, за да мълчи статусът."""
    from src import activities as activities_mod
    from src import assembly

    sections = [structure.RequiredSection(
        number="1", title="ОРГАНИЗАЦИЯ", brief="", target_pages=2.0,
        topics=["organizaciya"], per_activity=per_activity)]
    structure.save(sections)
    if per_activity:
        activities_mod.save([activities_mod.Activity(index=1, name="Изкоп")])
    assembly.build_and_save(sections, activities_mod.load())
    return sections


def _counts(monkeypatch, tender=0, schedule=0, regulations=0, offers=0):
    table = {
        config.COLLECTION_TENDER: tender,
        config.COLLECTION_SCHEDULE: schedule,
        config.COLLECTION_REGULATIONS: regulations,
        config.COLLECTION_OFFERS: offers,
    }
    monkeypatch.setattr(document_indexer, "collection_count",
                        lambda name: table.get(name, 0))


def test_no_tender_is_the_only_warning(monkeypatch):
    _with_structure()
    _counts(monkeypatch, tender=0)
    warnings = chat_handler.input_status()
    assert len(warnings) == 1
    assert "тръжна документация" in warnings[0]


def test_missing_structure_is_reported(monkeypatch):
    """Структурата идва от Методиката и се различава от поръчка до поръчка."""
    _counts(monkeypatch, tender=50)
    joined = " | ".join(chat_handler.input_status())
    assert "Структурата не е извеждана" in joined


def test_per_activity_section_without_activities_is_reported(monkeypatch):
    from src import activities as activities_mod

    _with_structure(per_activity=True)
    activities_mod.clear()
    _counts(monkeypatch, tender=50)
    joined = " | ".join(chat_handler.input_status())
    assert "по дейности" in joined


def test_all_gaps_reported(tmp_path, monkeypatch):
    _with_structure()
    _counts(monkeypatch, tender=50, schedule=0, regulations=0, offers=0)
    joined = " | ".join(chat_handler.input_status())
    assert "структурата на ТП" in joined       # липсващи структурни документи
    assert "входно интервю" in joined
    assert "график" in joined
    assert "knowledge" in joined
    assert "Архивът" in joined
    assert "Матрицата" in joined


def test_full_input_no_warnings(tmp_path, monkeypatch):
    from src import requirements_matrix

    _with_structure()
    _counts(monkeypatch, tender=50, schedule=50, regulations=50, offers=50)
    # интервю с всички структурни класове + разяснения
    intake.save_result(intake.IntakeResult(classifications=[
        {"file": "а.docx", "class": "dokumentacia_ukazania"},
        {"file": "б.docx", "class": "obrazec_tp"},
        {"file": "в.docx", "class": "metodika"},
        {"file": "г.pdf", "class": "raziasnenia"},
    ]))
    requirements_matrix.save([requirements_matrix.Requirement(
        req_id="R-001", source_document="а", location="", text="т",
        rtype="mandatory")])
    assert chat_handler.input_status() == []


def test_missing_raziasnenia_reminder(tmp_path, monkeypatch):
    from src import requirements_matrix

    _with_structure()
    _counts(monkeypatch, tender=50, schedule=50, regulations=50, offers=50)
    intake.save_result(intake.IntakeResult(classifications=[
        {"file": "а.docx", "class": "dokumentacia_ukazania"},
        {"file": "б.docx", "class": "obrazec_tp"},
        {"file": "в.docx", "class": "metodika"},
    ]))
    requirements_matrix.save([requirements_matrix.Requirement(
        req_id="R-001", source_document="а", location="", text="т",
        rtype="mandatory")])
    warnings = chat_handler.input_status()
    assert len(warnings) == 1
    assert "разяснения" in warnings[0]
