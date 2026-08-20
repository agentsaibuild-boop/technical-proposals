"""Offline tests for strict atomic state persistence."""

import pytest

from src.storage import InvalidStateError, delete_if_exists, read_json, write_json


def test_json_roundtrip_is_atomic_and_unicode_safe(tmp_path):
    path = tmp_path / "nested" / "state.json"
    data = {"name": "Обект", "items": [1, 2]}
    write_json(path, data)
    assert read_json(path, None) == data
    assert not path.with_suffix(".json.tmp").exists()


def test_missing_json_returns_default(tmp_path):
    default = []
    assert read_json(tmp_path / "missing.json", default) is default


def test_malformed_json_is_not_silently_treated_as_missing(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(InvalidStateError, match="state.json"):
        read_json(path, {})


def test_delete_if_exists_is_idempotent(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")
    delete_if_exists(path)
    delete_if_exists(path)
    assert not path.exists()
