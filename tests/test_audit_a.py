"""Fail-closed requirement extraction and mapping tests."""

import pytest

from src import requirements_matrix as rm


def _req(req_id: str, text: str) -> rm.Requirement:
    return rm.Requirement(req_id=req_id, source_document="ТС.docx",
                          location="", text=text, rtype="mandatory")


def test_mapping_missing_ids_fails_closed():
    mapping = {"R-001": [1]}  # R-002 is absent from the model response.
    with pytest.raises(ValueError, match="непълно"):
        rm.check_mapping_complete(["R-001", "R-002"], mapping)


def test_mapping_complete_passes():
    rm.check_mapping_complete(
        ["R-001", "R-002"], {"R-001": [1], "R-002": []}
    )  # Empty means uncovered; a missing ID means unanswered.


def test_dedupe_removes_overlap_duplicates():
    reqs = [
        _req("R-001", "Срок за изпълнение не по-дълъг от 180 дни"),
        _req("R-002", "срок  за изпълнение не по-дълъг от 180 дни  "),  # Duplicate.
        _req("R-003", "Друго изискване"),
    ]
    unique = rm.dedupe(reqs)
    assert [r.req_id for r in unique] == ["R-001", "R-003"]


def test_extraction_minimal_chunk_still_fails_closed(monkeypatch):
    from src import anthropic_client

    monkeypatch.setattr(
        anthropic_client, "complete",
        lambda **kw: '[{"text": "нещо", "type": "mandatory", "weight": null, "location": "x"}',
    )
    monkeypatch.setitem(anthropic_client.last_meta, "truncated", True)
    with pytest.raises(ValueError, match="прелива"):
        rm.extract_from_document("ТС.docx", "текст", 0)


def test_extraction_autosplits_on_truncation(monkeypatch):
    from src import anthropic_client

    calls = []

    def fake_complete(**kw):
        content = kw["messages"][0]["content"]
        calls.append(len(content))
        # Large chunks truncate; smaller chunks succeed.
        if len(content) > 12_000:
            anthropic_client.last_meta["truncated"] = True
            return "["
        anthropic_client.last_meta["truncated"] = False
        return '[{"text": "изискване ' + str(len(calls)) + '", "type": "mandatory", "weight": null, "location": "x"}]'

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    reqs = rm.extract_from_document("ТС.docx", "х" * 20_000, 0)
    assert len(reqs) >= 2  # Extracted from both halves.
    assert any(c > 12_000 for c in calls)  # The whole input is attempted first.
    assert all(r.rtype == "mandatory" for r in reqs)


def test_extraction_overlap_windows_cover_whole_document(monkeypatch):
    """Overlapping extraction windows cover the entire document."""
    from src import anthropic_client

    seen_parts: list[str] = []

    def fake_complete(**kw):
        seen_parts.append(kw["messages"][0]["content"])
        return "[]"

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    monkeypatch.setitem(anthropic_client.last_meta, "truncated", False)

    doc = "х" * (rm.EXTRACT_CHUNK_CHARS * 2)  # Two full extraction windows.
    rm.extract_from_document("ТС.docx", doc, 0)
    assert len(seen_parts) >= 2
    # The second part starts before the first part ends (overlap).
    assert f"част от символ {rm.EXTRACT_CHUNK_CHARS - rm.EXTRACT_OVERLAP_CHARS}" \
        in seen_parts[1]
