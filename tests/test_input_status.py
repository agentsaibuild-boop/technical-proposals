"""Тестове за статуса на входа — липсите стават видими предупреждения."""

from src import chat_handler, config, document_indexer, intake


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
    _counts(monkeypatch, tender=0)
    warnings = chat_handler.input_status()
    assert len(warnings) == 1
    assert "тръжна документация" in warnings[0]


def test_all_gaps_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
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

    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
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

    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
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
