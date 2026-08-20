"""Durable fingerprints and run state for restart-safe proposal writing."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import config
from .storage import delete_if_exists, read_json, write_json

STATE_SCHEMA_VERSION = 1


def stable_hash(value: Any) -> str:
    """Return a deterministic SHA-256 digest for JSON-compatible data."""
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_record(path: Path, label: str | None = None) -> dict[str, Any]:
    """Describe one source file without making its machine-specific path stable state."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
            size += len(block)
    return {
        "label": label or path.name,
        "size": size,
        "sha256": digest.hexdigest(),
    }


def index_manifest_path(collection_name: str) -> Path:
    """Return the durable manifest path for one logical vector collection."""
    return config.PROCESSED_DIR / "indexes" / f"{collection_name}.json"


def load_index_manifest(collection_name: str) -> dict[str, Any] | None:
    """Load an index manifest, if one has ever been written."""
    return read_json(index_manifest_path(collection_name), None)


def save_index_manifest(collection_name: str, manifest: dict[str, Any]) -> None:
    """Atomically save one index build state."""
    write_json(index_manifest_path(collection_name), manifest)


def clear_index_manifest(collection_name: str) -> None:
    """Remove the manifest when a collection is explicitly discarded."""
    delete_if_exists(index_manifest_path(collection_name))


def run_state_path() -> Path:
    """Return the single-user active-run state file."""
    return config.PROCESSED_DIR / "_run.json"


def new_run_state(
    workflow_fingerprint: str,
    sections: list[dict],
    workflow_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create pending state for every section in a proposal run."""
    now = datetime.now(UTC).isoformat()
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "run_id": uuid4().hex,
        "created_at": now,
        "updated_at": now,
        "workflow_fingerprint": workflow_fingerprint,
        "workflow_manifest": workflow_manifest or {},
        "status": "pending",
        "sections": {
            str(section["index"]): {
                "fingerprint": section["fingerprint"],
                "title": section.get("title", ""),
                "status": "pending",
                "attempts": 0,
                "last_error": None,
            }
            for section in sections
        },
    }


def load_run_state() -> dict[str, Any] | None:
    """Load the active run state."""
    return read_json(run_state_path(), None)


def save_run_state(state: dict[str, Any]) -> None:
    """Atomically save the active run state."""
    state["updated_at"] = datetime.now(UTC).isoformat()
    write_json(run_state_path(), state)


def clear_run_state() -> None:
    """Remove the active run state."""
    delete_if_exists(run_state_path())
