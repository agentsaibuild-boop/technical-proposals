"""Пълен път по образец, без API и без chromadb.

Симулационният режим заменя AI отговорите; retrieval-ът е подменен с двойник,
за да не е нужен векторен индекс. Проверява се, че веригата план по слотове →
писане с контекст от образеца → проверка на цитати → експорт В образеца →
метрики работи от край до край и че генерираният текст влиза точно на местата
на слотовете.
"""

from __future__ import annotations

import sys
from pathlib import Path

import docx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config  # noqa: E402
from src import template as template_mod  # noqa: E402
from src.rag_retriever import RetrievedChunk  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT / "templates" / "obrazec_tp.docx"

pytestmark = pytest.mark.skipif(
    not TEMPLATE_PATH.exists(), reason="образецът още не е създаден"
)


TENDER_TEXT = """=== ФАЙЛ: Техническа спецификация.pdf ===
Предмет: реконструкция на съществуваща сграда. Изпълнителят трябва да опише
организацията на работа и технологията на изпълнение. Задължително е
представянето на мерки за безопасност.
"""


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", True)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", False)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path / "processed")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "CHECKPOINT_DIR", tmp_path / "processed" / "sections")

    from src import chat_handler, rag_retriever

    def fake_retrieve(title, brief, sources=None):
        return {
            "tender": [
                RetrievedChunk(
                    text="Изпълнителят организира работата на етапи.",
                    source="Техническа спецификация.pdf",
                    page=4,
                    score=0.8,
                    chunk_id="Техническа спецификация.pdf:4:abc123",
                    start=100,
                    end=145,
                )
            ]
        }

    monkeypatch.setattr(rag_retriever, "retrieve_for_section", fake_retrieve)
    # интервюто и матрицата не са правени в този тест
    monkeypatch.setattr(chat_handler.intake, "build_planner_context", lambda: "")
    monkeypatch.setattr(chat_handler.requirements_matrix, "load", lambda: [])
    monkeypatch.setattr(
        chat_handler.requirements_matrix, "requirements_for_section", lambda i: []
    )
    monkeypatch.setattr(chat_handler.facts_registry, "approved_facts_chunk",
                        lambda: None)
    return chat_handler


def test_full_run_fills_the_template_in_place(sandbox):
    chat_handler = sandbox

    plan = chat_handler.generate_plan(TENDER_TEXT)
    slots = template_mod.discover_slots(template_mod.load(TEMPLATE_PATH))
    assert len(plan) == len(slots), "един слот — един раздел"
    assert all(s.slot_key for s in plan), "всеки раздел знае своя слот"
    assert [s.slot_key for s in plan] == [s.key for s in slots], "редът е на образеца"

    reports, stop_message = chat_handler.write_full_proposal(plan)
    assert stop_message is None
    assert len(reports) == len(plan)

    path, warnings = chat_handler.export(reports, mode="draft")
    assert path.exists()
    assert warnings == [], warnings

    document = docx.Document(str(path))
    texts = [p.text for p in document.paragraphs]
    body = "\n".join(texts)

    # 1. нито един слот не е останал непопълнен
    assert not [p for p in document.paragraphs
                if p.style.name == template_mod.SLOT_STYLE]
    assert "SLOT:" not in body

    # 2. стабилният текст е оцелял дословно
    assert "Приоритет на безопасността" in body
    assert "ГАРАНЦИОННИ СРОКОВЕ И ГАРАНЦИОННО ОБСЛУЖВАНЕ" in body.upper()

    # 3. генерираното е вътре, с реални цитати
    assert "симулационен режим" in body
    assert "[източник: Техническа спецификация.pdf, стр. 4]" in body


def test_full_run_records_metrics(sandbox):
    chat_handler = sandbox

    plan = chat_handler.generate_plan(TENDER_TEXT)
    reports, _ = chat_handler.write_full_proposal(plan)
    result = chat_handler.record_metrics(reports, wall_clock_seconds=12.0)

    assert result.simulation is True
    assert result.slots_total == len(plan)
    assert result.slots_filled == len(plan)
    assert result.boilerplate_chars > 0
    assert result.generated_chars > 0
    assert 0 < result.boilerplate_share < 1
    assert result.sections_total == len(plan)
    # файлът е записан, за да могат два ръна да се сравнят
    assert list((config.PROCESSED_DIR).glob("metrics_*.json"))


def test_clean_export_strips_citations_but_keeps_boilerplate(sandbox):
    chat_handler = sandbox

    plan = chat_handler.generate_plan(TENDER_TEXT)
    reports, _ = chat_handler.write_full_proposal(plan)
    path, _ = chat_handler.export(reports, mode="clean")

    body = "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    assert "[източник:" not in body
    assert config.CITATION_PLACEHOLDER in body
    assert "Приоритет на безопасността" in body, "образецът не се пипа при clean"


def test_writer_receives_the_whole_document_as_cached_prefix(sandbox, monkeypatch):
    """Поправката за разделите, писани на сляпо: писарят вижда целия документ."""
    chat_handler = sandbox
    seen = {}

    from src import anthropic_client, proposal_writer

    real_complete = anthropic_client.complete

    def spy(system, messages, max_tokens=4000, temperature=0.3, role="general",
            cache_prefix=None, stream=False):
        if role == "writer":
            seen.setdefault("prefixes", []).append(cache_prefix)
        return real_complete(system, messages, max_tokens, temperature, role,
                             cache_prefix, stream)

    monkeypatch.setattr(proposal_writer.anthropic_client, "complete", spy)

    plan = chat_handler.generate_plan(TENDER_TEXT)
    chat_handler.write_full_proposal(plan[:3])

    prefixes = seen.get("prefixes") or []
    assert len(prefixes) >= 2
    assert all(p for p in prefixes), "всеки слот се пише с контекст от образеца"
    # ключът за кеша: префиксът е БАЙТ-идентичен между слотовете
    assert len(set(prefixes)) == 1, "префиксът се мени → кешът никога не хваща"
    assert "Приоритет на безопасността" in prefixes[0]
    assert "[[SLOT:" in prefixes[0], "слотовете са обозначени в контекста"
