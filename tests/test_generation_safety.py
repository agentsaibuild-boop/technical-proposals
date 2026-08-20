# -*- coding: utf-8 -*-
"""Offline checks for fail-closed generation and requirement traceability."""

import pytest

from src import anthropic_client, chat_handler, requirements_matrix
from src.citation_checker import REVIEWER_FAILED_QUOTE, review_section
from src.export_docx import strip_citations
from src.proposal_writer import (
    IncompleteGenerationError,
    WrittenSection,
    revise_with_patches,
    write_section,
)
from src.rag_retriever import build_section_query
from src.section_planner import Section


def _section() -> Section:
    return Section(index=1, title="Организация", brief="Методи", target_pages=1)


def _written(text: str = "Съдържателен текст за проверка.") -> WrittenSection:
    return WrittenSection(
        section=_section(), text=text, sources_used=[], placeholder_count=0
    )


def test_writer_rejects_truncated_output(monkeypatch):
    def fake_complete(**_kwargs):
        anthropic_client.last_meta.update(
            stop_reason="max_tokens", request_id="req-cut", truncated=True
        )
        return "Достатъчно дълъг, но отрязан текст. " * 20

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    with pytest.raises(IncompleteGenerationError, match="max_tokens"):
        write_section(_section(), {})


@pytest.mark.parametrize("output", ["", "Твърде кратко."])
def test_writer_rejects_empty_or_suspiciously_short_output(monkeypatch, output):
    monkeypatch.setattr(anthropic_client, "complete", lambda **_kwargs: output)
    with pytest.raises(IncompleteGenerationError, match="characters"):
        write_section(_section(), {})


def test_writer_captures_response_metadata(monkeypatch):
    def fake_complete(**_kwargs):
        anthropic_client.last_meta.update(
            stop_reason="end_turn",
            request_id="req-ok",
            truncated=False,
            model="writer-model",
            input_tokens=120,
            output_tokens=80,
        )
        return "Пълен и съдържателен раздел. " * 10

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    written = write_section(_section(), {})
    assert written.response_metadata["writer"] == {
        "stop_reason": "end_turn",
        "request_id": "req-ok",
        "truncated": False,
        "model": "writer-model",
        "input_tokens": 120,
        "output_tokens": 80,
    }


def test_truncated_patch_is_never_applied(monkeypatch):
    def fake_complete(**_kwargs):
        anthropic_client.last_meta.update(
            stop_reason="max_tokens", request_id="patch-cut", truncated=True
        )
        return '[{"quote": "Съдържателен", "replacement": "Променен"}]'

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    assert revise_with_patches(_written(), {}, "поправи") is None


def test_truncated_reviewer_fails_closed(monkeypatch):
    def fake_complete(**_kwargs):
        anthropic_client.last_meta.update(
            stop_reason="max_tokens",
            request_id="review-cut",
            truncated=True,
            model="reviewer-model",
            input_tokens=50,
            output_tokens=20,
        )
        return "[]"

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    written = _written()
    issues = review_section(written, {})
    assert issues and issues[0].quote == REVIEWER_FAILED_QUOTE
    assert "max_tokens" in issues[0].reason
    assert written.response_metadata["reviews"][-1] == {
        "stop_reason": "max_tokens",
        "request_id": "review-cut",
        "truncated": True,
        "model": "reviewer-model",
        "input_tokens": 50,
        "output_tokens": 20,
    }


def test_requirement_context_is_included_in_retrieval_query():
    query = build_section_query(
        "Организация",
        "Методи",
        ["R-007 [mandatory] 180 дни (source: spec.pdf, стр. 4)"],
    )
    assert "Организация. Методи" in query
    assert "R-007" in query
    assert "spec.pdf" in query
    assert "стр. 4" in query


def test_requirement_assessment_needs_marker_prose_and_evidence():
    requirements = [
        requirements_matrix.Requirement(
            req_id="R-001",
            source_document="spec.pdf",
            location="стр. 4",
            text="Срокът е 180 дни",
            rtype="mandatory",
            sections=[1],
        ),
        requirements_matrix.Requirement(
            req_id="R-002",
            source_document="method.pdf",
            location="т. 3",
            text="Опишете организацията",
            rtype="scored",
            sections=[1],
        ),
    ]
    text = (
        "Срокът за изпълнение е 180 дни [източник: spec.pdf, стр. 4] "
        "[изискване: R-001].\n\n"
        "Организацията е описана подробно [изискване: R-002]."
    )
    results = requirements_matrix.assess_section_requirements(text, requirements)
    assert results[0].fulfilled
    assert results[0].evidence == ["[източник: spec.pdf, стр. 4]"]
    assert results[1].addressed and not results[1].fulfilled
    assert requirements_matrix.blocking_requirement_results(results) == [results[1]]


def test_requirement_context_preserves_provenance():
    requirement = requirements_matrix.Requirement(
        req_id="R-009",
        source_document="method.pdf",
        location="т. 2.1",
        text="План за качество",
        rtype="scored",
    )
    context = requirements_matrix.requirement_context(requirement)
    assert context.startswith("R-009 [scored] План за качество")
    assert "method.pdf, т. 2.1" in context


def test_clean_export_text_removes_internal_requirement_markers():
    text = (
        "Срок 180 дни [източник: spec.pdf, стр. 4] "
        "[изискване: R-009]."
    )

    clean = strip_citations(text)

    assert "източник:" not in clean
    assert "изискване:" not in clean
    assert "Срок 180 дни" in clean


def test_section_workflow_retrieves_and_gates_exact_assigned_requirement(
    monkeypatch,
):
    requirement = requirements_matrix.Requirement(
        req_id="R-014",
        source_document="spec.pdf",
        location="стр. 8",
        text="Срокът е 180 дни",
        rtype="mandatory",
        sections=[1],
    )
    captured = {}
    monkeypatch.setattr(
        requirements_matrix,
        "requirements_for_section",
        lambda _index: [requirement],
    )

    def retrieve(title, brief, sources, requirement_contexts=None):
        captured["contexts"] = requirement_contexts
        return {}

    monkeypatch.setattr(chat_handler.rag_retriever, "retrieve_for_section", retrieve)
    monkeypatch.setattr(chat_handler.facts_registry, "approved_facts_chunk", lambda: None)
    monkeypatch.setattr(chat_handler, "_check", lambda *_args: [])
    monkeypatch.setattr(
        chat_handler.citation_checker,
        "sanitize_citations",
        lambda text, _retrieved: (text, 0),
    )
    monkeypatch.setattr(
        chat_handler.citation_checker,
        "applicability_warnings",
        lambda *_args: [],
    )

    def write(section, _retrieved, **kwargs):
        captured["writer_requirements"] = kwargs["requirements"]
        return WrittenSection(
            section=section,
            text=(
                "Предложеният срок за изпълнение е 180 календарни дни "
                "[източник: spec.pdf, стр. 8] "
                "[изискване: R-014]."
            ),
            sources_used=["spec.pdf"],
            placeholder_count=0,
        )

    monkeypatch.setattr(chat_handler, "write_section", write)

    report = chat_handler.write_one_section(_section())

    assert captured["contexts"] == captured["writer_requirements"]
    assert "R-014" in captured["contexts"][0]
    assert report.requirement_results[0].fulfilled


def test_clean_export_blocks_unfulfilled_mandatory_requirement(
    tmp_path, monkeypatch
):
    from src import config
    from src.export_docx import UnverifiedExportError

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path / "processed")
    report = chat_handler.SectionReport(
        written=_written("Съдържателен раздел без доказателство."),
        requirement_results=[
            requirements_matrix.RequirementResult(
                req_id="R-014",
                rtype="mandatory",
                addressed=True,
                evidence=[],
                reason="Отговорът няма проверим цитат в същия абзац.",
            )
        ],
    )

    with pytest.raises(UnverifiedExportError, match="R-014"):
        chat_handler.export([report], mode="clean")
