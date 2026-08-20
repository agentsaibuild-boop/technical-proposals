"""Offline tests for requirements, facts, and prior-offer applicability."""

import pytest

from src import config, facts_registry, requirements_matrix
from src.citation_checker import applicability_warnings
from src.rag_retriever import RetrievedChunk
from src.section_planner import Section

EXTRACT_RESPONSE = """```json
[
 {"text": "Срок за изпълнение не по-дълъг от 180 дни", "type": "mandatory",
  "weight": null, "location": "стр. 4"},
 {"text": "Организация на строителните дейности", "type": "scored",
  "weight": 12, "location": "т. 3.1"},
 {"text": "Информация за обекта", "type": "informational",
  "weight": null, "location": "стр. 1"},
 {"text": "", "type": "mandatory", "weight": null, "location": "празно"},
 {"text": "Невалиден тип", "type": "странен", "weight": null, "location": "x"}
]
```"""

MAP_RESPONSE = """[
 {"req_id": "R-001", "sections": [3, 5]},
 {"req_id": "R-002", "sections": []},
 {"req_id": "R-003", "sections": [1, 99]}
]"""


def _plan():
    return [
        Section(index=i, title=f"Раздел {i}", brief="", target_pages=2)
        for i in (1, 3, 5)
    ]


# --- Extraction --------------------------------------------------------------


def test_parse_extracted_skips_empty_and_normalizes_type():
    reqs = requirements_matrix.parse_extracted(EXTRACT_RESPONSE, "ТС.docx", 0)
    assert len(reqs) == 4  # Empty text is omitted.
    assert reqs[0].rtype == "mandatory"
    assert reqs[1].rtype == "scored" and reqs[1].weight == 12
    assert reqs[3].rtype == "informational"  # Unknown types become informational.
    assert reqs[0].req_id == "R-001"
    assert all(r.source_document == "ТС.docx" for r in reqs)


# --- Mapping and coverage ---------------------------------------------------


def test_mapping_and_coverage(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    reqs = requirements_matrix.parse_extracted(EXTRACT_RESPONSE, "ТС.docx", 0)

    mapping = requirements_matrix.parse_mapping(MAP_RESPONSE)
    valid = {s.index for s in _plan()}
    for r in reqs:
        r.sections = [i for i in mapping.get(r.req_id, []) if i in valid]

    assert reqs[0].sections == [3, 5]
    assert reqs[1].sections == []  # Uncovered scored requirement.
    assert reqs[2].sections == [1]  # Section 99 is invalid.

    report = requirements_matrix.coverage_report(reqs)
    assert report.total == 4
    assert report.covered == 2
    assert len(report.missing_scored) == 1
    assert report.blocks_clean_export  # An uncovered scored item blocks export.


def test_full_coverage_unblocks():
    reqs = requirements_matrix.parse_extracted(EXTRACT_RESPONSE, "ТС.docx", 0)
    for r in reqs:
        r.sections = [1]
    report = requirements_matrix.coverage_report(reqs)
    assert not report.blocks_clean_export


def test_clean_export_blocked_by_uncovered_mandatory(tmp_path, monkeypatch):
    from src import chat_handler
    from src.export_docx import UnverifiedExportError
    from tests.test_tier1 import _report

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    reqs = requirements_matrix.parse_extracted(EXTRACT_RESPONSE, "ТС.docx", 0)
    requirements_matrix.save(reqs)  # Mandatory and scored items are uncovered.

    with pytest.raises(UnverifiedExportError, match="БЕЗ назначен раздел"):
        chat_handler.export([_report(verified=True)], mode="clean")
    # Explicit approval unlocks the action.
    path = chat_handler.export([_report(verified=True)], mode="clean",
                               approved_despite_issues=True)
    assert path.exists()


# --- Facts registry ---------------------------------------------------------

FACTS_RESPONSE = """[
 {"category": "срок", "name": "Срок за изпълнение", "value": "180 дни",
  "source": "ТС, стр. 4"},
 {"category": "количество", "name": "Дължина водопровод", "value": "1240 м",
  "source": "КСС"},
 {"category": "измислена", "name": "Нещо", "value": "х", "source": "у"},
 {"category": "срок", "name": "", "value": "празно име", "source": "z"}
]"""


def test_parse_proposed_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    facts = facts_registry.parse_proposed(FACTS_RESPONSE)
    assert len(facts) == 3  # An empty name is omitted.
    assert facts[2].category == "друго"  # Unknown category uses the fallback.
    assert all(not f.approved for f in facts)  # All facts await approval.


def test_approved_facts_chunk(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    facts = facts_registry.parse_proposed(FACTS_RESPONSE)
    facts_registry.save(facts)
    assert facts_registry.approved_facts_chunk() is None  # Nothing is approved.

    facts[0].approved = True
    facts_registry.save(facts)
    chunk = facts_registry.approved_facts_chunk()
    assert chunk is not None
    assert chunk.source == facts_registry.REGISTRY_SOURCE_NAME
    assert "180 дни" in chunk.text
    assert "1240 м" not in chunk.text  # Unapproved facts are excluded.

    # A citation to a source without pages is valid without a page number.
    from src.citation_checker import validate_citations
    text = f"Срокът е 180 дни [източник: {facts_registry.REGISTRY_SOURCE_NAME}]."
    assert validate_citations(text, {"facts": [chunk]}) == []


# --- Prior-offer applicability ----------------------------------------------


def test_applicability_warning_for_number_from_old_offer():
    retrieved = {
        "offers": [RetrievedChunk(text="...", source="Стара оферта.pdf",
                                  page=10, score=0.8)],
        "tender": [RetrievedChunk(text="...", source="ТС.docx",
                                  page=None, score=0.9)],
    }
    text = ("Производителността е 120 м²/ден "
            "[източник: Стара оферта.pdf, стр. 10].")
    warnings = applicability_warnings(text, retrieved)
    assert len(warnings) == 1
    assert "приложимост" in warnings[0]

    # A number from the current tender is not flagged.
    text2 = "Срокът е 180 дни [източник: ТС.docx]."
    assert applicability_warnings(text2, retrieved) == []

    # A prior-offer citation with no nearby number is not flagged.
    text3 = ("Ще се прилагат добри строителни практики "
             "[източник: Стара оферта.pdf, стр. 10].")
    assert applicability_warnings(text3, retrieved) == []
