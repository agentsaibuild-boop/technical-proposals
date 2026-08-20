"""Small, strict, and atomic persistence helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class InvalidStateError(ValueError):
    """Raised when a persisted JSON artifact is malformed."""


def read_json(path: Path, default: Any) -> Any:
    """Read JSON, returning ``default`` only when the file is absent."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InvalidStateError(f"Invalid persisted state: {path}") from exc


def write_json(path: Path, data: Any) -> None:
    """Atomically replace a JSON artifact after fully writing a sibling file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    temporary.replace(path)


def delete_if_exists(path: Path) -> None:
    """Delete one optional state artifact."""
    path.unlink(missing_ok=True)
