"""Тестове за одит (a) — fail-closed извличане/свързване на изискванията."""

import pytest

from src import requirements_matrix as rm


def _req(req_id: str, text: str) -> rm.Requirement:
    return rm.Requirement(req_id=req_id, source_document="ТС.docx",
                          location="", text=text, rtype="mandatory")


def test_mapping_missing_ids_fails_closed():
    mapping = {"R-001": [1]}  # R-002 липсва от отговора на модела
    with pytest.raises(ValueError, match="непълно"):
        rm.check_mapping_complete(["R-001", "R-002"], mapping)


def test_mapping_complete_passes():
    rm.check_mapping_complete(
        ["R-001", "R-002"], {"R-001": [1], "R-002": []}
    )  # празен списък = отговорено „непокрито“; липса = неотговорено


def test_dedupe_removes_overlap_duplicates():
    reqs = [
        _req("R-001", "Срок за изпълнение не по-дълъг от 180 дни"),
        _req("R-002", "срок  за изпълнение не по-дълъг от 180 дни  "),  # дубл.
        _req("R-003", "Друго изискване"),
    ]
    unique = rm.dedupe(reqs)
    assert [r.req_id for r in unique] == ["R-001", "R-003"]


def test_extraction_rejects_truncated_response(monkeypatch):
    from src import anthropic_client

    monkeypatch.setattr(
        anthropic_client, "complete",
        lambda **kw: '[{"text": "нещо", "type": "mandatory", "weight": null, "location": "x"}',
    )
    monkeypatch.setitem(anthropic_client.last_meta, "truncated", True)
    with pytest.raises(ValueError, match="отрязано"):
        rm.extract_from_document("ТС.docx", "текст", 0)


def test_extraction_overlap_windows_cover_whole_document(monkeypatch):
    """Частите се застъпват и покриват целия документ."""
    from src import anthropic_client

    seen_parts: list[str] = []

    def fake_complete(**kw):
        seen_parts.append(kw["messages"][0]["content"])
        return "[]"

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    monkeypatch.setitem(anthropic_client.last_meta, "truncated", False)

    doc = "х" * (rm.EXTRACT_CHUNK_CHARS * 2)  # 2 пълни части
    rm.extract_from_document("ТС.docx", doc, 0)
    assert len(seen_parts) >= 2
    # втората част започва ПРЕДИ края на първата (застъпване)
    assert f"част от символ {rm.EXTRACT_CHUNK_CHARS - rm.EXTRACT_OVERLAP_CHARS}" \
        in seen_parts[1]
