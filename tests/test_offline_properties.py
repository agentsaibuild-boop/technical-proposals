"""Property-based checks for text and structured-output boundaries."""

from __future__ import annotations

import json

from hypothesis import given
from hypothesis import strategies as st

from src.anthropic_client import extract_json_array_ex
from src.citation_checker import validate_citations
from src.document_indexer import _split_text
from src.rag_retriever import RetrievedChunk

safe_word = st.text(
    alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd")),
    min_size=1,
    max_size=12,
)


@given(st.lists(safe_word, min_size=1, max_size=100), st.integers(32, 160))
def test_split_text_preserves_whole_words(words, size):
    chunks = _split_text(" ".join(words), size=size)

    assert [word for chunk in chunks for word in chunk.split()] == words
    assert all(len(chunk) <= size for chunk in chunks)


json_scalars = st.none() | st.booleans() | st.integers() | st.text(max_size=30)


@given(st.lists(st.dictionaries(safe_word, json_scalars, max_size=8), max_size=12))
def test_clean_json_arrays_round_trip_without_repair(items):
    parsed, method = extract_json_array_ex(json.dumps(items, ensure_ascii=False))

    assert parsed == items
    assert method == "clean"


@given(st.lists(st.dictionaries(safe_word, json_scalars, max_size=5), min_size=1))
def test_truncated_json_keeps_only_complete_objects(items):
    raw = json.dumps(items, ensure_ascii=False)[:-1] + ', {"unfinished": '
    parsed, method = extract_json_array_ex(raw)

    assert parsed == items
    assert method == "truncated"


@given(
    st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters=" -_,.",
        ),
        min_size=1,
        max_size=80,
    ).filter(lambda value: value.strip() and "]" not in value),
    st.integers(min_value=1, max_value=100_000),
)
def test_generated_citations_validate_against_their_evidence(source, page):
    source = source.strip()
    evidence = RetrievedChunk("Evidence", source, page, 1.0)
    citation = evidence.citation()

    assert validate_citations(citation, {"tender": [evidence]}) == []
