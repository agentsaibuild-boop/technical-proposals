"""Offline proof of fingerprinted checkpoints and durable restart behavior."""

from __future__ import annotations

import json
import logging
from dataclasses import replace

import pytest

from src import (
    chat_handler,
    config,
    document_indexer,
    facts_registry,
    requirements_matrix,
    workflow_state,
)
from src.proposal_writer import WrittenSection
from src.section_planner import Section


def _configure_state(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path / "processed")
    monkeypatch.setattr(config, "CHECKPOINT_DIR", tmp_path / "processed" / "sections")
    monkeypatch.setattr(document_indexer, "collection_count", lambda _name: 0)


def _plan() -> list[Section]:
    return [
        Section(index=i, title=f"Section {i}", brief=f"Brief {i}", target_pages=1)
        for i in range(1, 4)
    ]


def _report(section: Section) -> chat_handler.SectionReport:
    return chat_handler.SectionReport(
        written=WrittenSection(
            section=section,
            text=f"Completed {section.title}",
            sources_used=[],
            placeholder_count=0,
        )
    )


def test_checkpoint_requires_complete_workflow_fingerprint(tmp_path, monkeypatch):
    _configure_state(tmp_path, monkeypatch)
    plan = _plan()
    chat_handler.save_checkpoint(_report(plan[0]), plan)

    assert list(chat_handler.load_checkpoints(plan)) == [1]
    changed = plan.copy()
    changed[0] = replace(plan[0], brief="Changed brief")
    assert chat_handler.load_checkpoints(changed) == {}

    facts_registry.save([
        facts_registry.Fact(
            category="other", name="Duration", value="10 days", source="test",
            approved=True,
        )
    ])
    assert chat_handler.load_checkpoints(plan) == {}


def test_checkpoint_persists_provider_and_requirement_audit_data(
    tmp_path, monkeypatch
):
    _configure_state(tmp_path, monkeypatch)
    plan = _plan()
    report = _report(plan[0])
    report.written.response_metadata = {
        "writer": {
            "request_id": "req-1",
            "stop_reason": "end_turn",
            "truncated": False,
            "model": "writer-model",
            "input_tokens": 120,
            "output_tokens": 80,
        }
    }
    report.requirement_results = [
        requirements_matrix.RequirementResult(
            req_id="R-001",
            rtype="mandatory",
            addressed=True,
            evidence=["[източник: spec.pdf, стр. 2]"],
        )
    ]

    chat_handler.save_checkpoint(report, plan)
    restored = chat_handler.load_checkpoints(plan)[1]

    assert restored.written.response_metadata == report.written.response_metadata
    assert restored.requirement_results == report.requirement_results


def test_restart_reuses_completed_section_and_retries_failed_one(
    tmp_path, monkeypatch, caplog
):
    _configure_state(tmp_path, monkeypatch)
    caplog.set_level(logging.INFO, logger="src.chat_handler")
    plan = _plan()
    calls: list[int] = []

    def fail_second(section):
        calls.append(section.index)
        if section.index == 2:
            raise RuntimeError("simulated process failure")
        return _report(section)

    monkeypatch.setattr(chat_handler, "write_one_section", fail_second)
    with pytest.raises(RuntimeError, match="simulated process failure"):
        chat_handler.write_full_proposal(plan)

    first_state = workflow_state.load_run_state()
    run_id = first_state["run_id"]
    assert calls == [1, 2]
    assert first_state["sections"]["1"]["status"] == "completed"
    assert first_state["sections"]["2"]["status"] == "failed"
    assert first_state["sections"]["2"]["attempts"] == 1
    assert "RuntimeError" in first_state["sections"]["2"]["last_error"]

    calls.clear()

    def succeed(section):
        calls.append(section.index)
        return _report(section)

    monkeypatch.setattr(chat_handler, "write_one_section", succeed)
    reports, stop = chat_handler.write_full_proposal(plan)
    final_state = workflow_state.load_run_state()

    assert stop is None
    assert calls == [2, 3]
    assert [report.written.section.index for report in reports] == [1, 2, 3]
    assert final_state["run_id"] == run_id
    assert final_state["status"] == "completed"
    assert final_state["sections"]["1"]["attempts"] == 1
    assert final_state["sections"]["2"]["attempts"] == 2
    assert final_state["sections"]["3"]["attempts"] == 1
    assert final_state["created_at"]
    assert final_state["updated_at"]
    events = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "src.chat_handler" and record.message.startswith("{")
    ]
    assert {event["run_id"] for event in events} == {run_id}
    assert "section_failed" in {event["event"] for event in events}
    assert "run_completed" in {event["event"] for event in events}
    assert final_state["workflow_manifest"]["plan"][0]["brief"] == "Brief 1"
    assert "execution" in final_state["workflow_manifest"]


def test_changed_input_starts_new_run_and_rejects_all_old_sections(
    tmp_path, monkeypatch
):
    _configure_state(tmp_path, monkeypatch)
    plan = _plan()
    monkeypatch.setattr(chat_handler, "write_one_section", _report)
    chat_handler.write_full_proposal(plan)
    original_id = workflow_state.load_run_state()["run_id"]

    facts_registry.save([
        facts_registry.Fact(
            category="other", name="Crew", value="4", source="schedule",
            approved=True,
        )
    ])
    assert chat_handler.load_checkpoints(plan) == {}

    calls: list[int] = []

    def record(section):
        calls.append(section.index)
        return _report(section)

    monkeypatch.setattr(chat_handler, "write_one_section", record)
    chat_handler.write_full_proposal(plan)
    assert calls == [1, 2, 3]
    assert workflow_state.load_run_state()["run_id"] != original_id


def test_failed_replacement_stays_non_ready_until_deterministic_rebuild(
    tmp_path, monkeypatch
):
    _configure_state(tmp_path, monkeypatch)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"same source")
    chunk = document_indexer.DocChunk("content", "source.pdf", 1)
    markdown = tmp_path / "source.md"
    monkeypatch.setattr(
        document_indexer,
        "_prepare_paths",
        lambda paths, names, **_kwargs: (
            [markdown], [chunk], names or [source.name]
        ),
    )
    monkeypatch.setattr(document_indexer, "_reset_collection_data", lambda _name: None)

    class Collection:
        count_value = 0

        def count(self):
            return self.count_value

    collection = Collection()

    class Client:
        def get_collection(self, _name):
            return collection

    monkeypatch.setattr(document_indexer, "_chroma_client", lambda: Client())
    monkeypatch.setattr(
        document_indexer,
        "_index_chunks",
        lambda _chunks, _name: (_ for _ in ()).throw(RuntimeError("disk full")),
    )

    with pytest.raises(RuntimeError, match="disk full"):
        document_indexer.replace_index([source], "test")
    failed = workflow_state.load_index_manifest("test")
    assert failed["status"] == "building"
    assert failed["last_error"] == "RuntimeError: disk full"

    def index_success(chunks, _name):
        collection.count_value = len(chunks)
        return len(chunks)

    monkeypatch.setattr(document_indexer, "_index_chunks", index_success)
    count, _ = document_indexer.replace_index([source], "test")
    ready = workflow_state.load_index_manifest("test")
    assert count == 1
    assert ready["status"] == "ready"
    assert ready["revision"] == failed["revision"]
    assert ready["chunk_count"] == 1


def test_checkpoint_repairs_interrupted_status_without_regeneration(
    tmp_path, monkeypatch
):
    _configure_state(tmp_path, monkeypatch)
    plan = _plan()[:1]
    digest = chat_handler.workflow_fingerprint(plan)
    state = chat_handler._new_run(plan, digest)
    chat_handler._save_section_status(
        state, plan[0], "running", increment_attempt=True
    )
    chat_handler.save_checkpoint(_report(plan[0]), plan, digest)

    monkeypatch.setattr(
        chat_handler,
        "write_one_section",
        lambda _section: pytest.fail("durable checkpoint should be reused"),
    )
    reports, stop = chat_handler.write_full_proposal(plan)
    repaired = workflow_state.load_run_state()
    assert stop is None
    assert len(reports) == 1
    assert repaired["sections"]["1"]["status"] == "completed"
    assert repaired["sections"]["1"]["attempts"] == 1


def test_source_content_changes_index_revision(tmp_path, monkeypatch):
    _configure_state(tmp_path, monkeypatch)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"version one")
    chunk = document_indexer.DocChunk("content", "source.pdf", 1)
    markdown = tmp_path / "source.md"
    monkeypatch.setattr(
        document_indexer,
        "_prepare_paths",
        lambda paths, names, **_kwargs: (
            [markdown], [chunk], names or [source.name]
        ),
    )
    monkeypatch.setattr(document_indexer, "_reset_collection_data", lambda _name: None)

    class Collection:
        count_value = 0

        def count(self):
            return self.count_value

    collection = Collection()

    class Client:
        def get_collection(self, _name):
            return collection

    monkeypatch.setattr(document_indexer, "_chroma_client", lambda: Client())

    def index_success(chunks, _name):
        collection.count_value = len(chunks)
        return len(chunks)

    monkeypatch.setattr(document_indexer, "_index_chunks", index_success)
    document_indexer.replace_index([source], "test")
    first_revision = workflow_state.load_index_manifest("test")["revision"]
    source.write_bytes(b"version two")
    document_indexer.replace_index([source], "test")
    second_revision = workflow_state.load_index_manifest("test")["revision"]
    assert first_revision != second_revision


def test_writing_rejects_collection_left_in_building_state(tmp_path, monkeypatch):
    _configure_state(tmp_path, monkeypatch)
    workflow_state.save_index_manifest(config.COLLECTION_TENDER, {
        "schema_version": 1,
        "collection": config.COLLECTION_TENDER,
        "revision": "test",
        "status": "building",
        "sources": [],
        "configuration": {},
        "expected_chunk_count": 1,
        "chunk_count": None,
    })
    with pytest.raises(RuntimeError, match="incomplete"):
        chat_handler.write_full_proposal(_plan())
