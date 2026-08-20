"""Tests for JSON extraction and repair of model responses."""

import pytest

from src.anthropic_client import extract_json_array, extract_json_array_ex


def test_clean_array():
    items, method = extract_json_array_ex('[{"a": 1}, {"a": 2}]')
    assert method == "clean"
    assert len(items) == 2


def test_code_fence():
    assert extract_json_array('текст ```json\n[{"a": 1}]\n``` текст') == [{"a": 1}]


def test_bulgarian_quotes_inside_string():
    # An ASCII closing quote after Bulgarian quotes breaks the JSON.
    raw = '[{"title": "Фаза „Технически проект" съгласно ЗУТ", "n": 1}]'
    items, method = extract_json_array_ex(raw)
    assert method == "escaped"
    assert "Технически проект" in items[0]["title"]


def test_bulgarian_quotes_followed_by_comma():
    raw = '[{"brief": "Фаза „Идеен проект", вкл. съгласуване", "n": 2}]'
    items, _ = extract_json_array_ex(raw)
    assert "Идеен проект" in items[0]["brief"]
    assert items[0]["n"] == 2


def test_trailing_comma():
    items, _ = extract_json_array_ex('[{"a": 1}, {"a": 2},]')
    assert len(items) == 2


def test_truncated_array_is_flagged():
    # A max-token-truncated response parses, but reports "truncated".
    raw = '[{"a": 1}, {"a": 2}, {"a": 3'
    items, method = extract_json_array_ex(raw)
    assert method == "truncated"
    assert len(items) == 2  # Only complete objects survive.


def test_no_array_raises():
    with pytest.raises(ValueError):
        extract_json_array("няма масив тук")
