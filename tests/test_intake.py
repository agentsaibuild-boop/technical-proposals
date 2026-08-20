"""Offline tests for the Tier 2 intake interview."""

import json

from src import config, intake
from src.anthropic_client import extract_json_object
from src.section_planner import build_planner_input

MOCK_RESPONSE = """Ето анализа:
```json
{
 "classifications": [
  {"file": "ТС.docx", "class": "tehnicheska_specifikacia", "reason": "Описва предмет и обхват"},
  {"file": "Образец.docx", "class": "obrazec_tp", "reason": "Форма за попълване"}
 ],
 "questions": [
  {"id": 1, "question": "Кои документи са последните версии?", "why": "Няма разяснения"},
  {"id": 6, "question": "Каква техника може да бъде ангажирана?", "why": "Няма фирмен профил"}
 ],
 "skipped": [
  {"question": "Има ли задължителен образец?", "answer": "Да — Образец.docx"}
 ]
}
```"""


def test_extract_json_object_with_fence_and_bulgarian_quotes():
    raw = '{"a": "фаза „Идеен проект" тук", "b": 2}'
    data = extract_json_object(raw)
    assert data["b"] == 2


def test_parse_analysis():
    result = intake.parse_analysis(MOCK_RESPONSE)
    assert len(result.classifications) == 2
    assert len(result.questions) == 2
    assert len(result.skipped) == 1


def test_missing_structure_classes():
    result = intake.parse_analysis(MOCK_RESPONSE)
    missing = result.missing_structure_classes()
    # The template is present, while instructions and methodology are missing.
    assert intake.INTAKE_CLASSES["obrazec_tp"] not in missing
    assert intake.INTAKE_CLASSES["dokumentacia_ukazania"] in missing
    assert intake.INTAKE_CLASSES["metodika"] in missing


def test_answers_roundtrip_and_planner_context(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    result = intake.parse_analysis(MOCK_RESPONSE)
    intake.save_result(result)
    intake.save_answers({
        "Каква техника може да бъде ангажирана?": "2 багера, 1 асфалтополагач",
        "Празен въпрос": "   ",  # Empty answers are omitted.
    })

    context = intake.build_planner_context()
    assert "2 багера" in context
    assert "Празен въпрос" not in context
    assert "tehnicheska_specifikacia" not in context  # Human labels, not codes.
    assert intake.INTAKE_CLASSES["tehnicheska_specifikacia"] in context
    assert "ЛИПСВАЩИ" in context
    assert "Образец.docx" in context  # Included from skipped questions.


def test_planner_input_includes_intake_context():
    msg = build_planner_input("тръжен текст", intake_context="=== ИНТЕРВЮ ===")
    assert msg.index("=== ИНТЕРВЮ ===") < msg.index("тръжен текст")


def test_clear_removes_both_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    intake.save_result(intake.parse_analysis(MOCK_RESPONSE))
    intake.save_answers({"в": "о"})
    intake.clear()
    assert intake.load_result() is None
    assert intake.load_answers() == {}


def test_completeness_prefers_intake_classification(tmp_path, monkeypatch):
    from src import chat_handler

    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    # Content classification takes priority over a misleading filename.
    intake.save_result(intake.IntakeResult(
        classifications=[
            {"file": "произволно1.docx", "class": "dokumentacia_ukazania"},
            {"file": "произволно2.docx", "class": "obrazec_tp"},
            {"file": "произволно3.docx", "class": "metodika"},
        ],
    ))
    assert chat_handler.check_tender_completeness() == []
