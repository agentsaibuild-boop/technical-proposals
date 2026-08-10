# -*- coding: utf-8 -*-
"""Генерира run_manifest.json — замразява какво точно е тествано.

Употреба (от корена на проекта):
    .venv\\Scripts\\python benchmark\\make_manifest.py                     # преди пускане
    .venv\\Scripts\\python benchmark\\make_manifest.py --cost 11.40 --duration 95   # след края
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _hash_dir(directory: Path, patterns: tuple[str, ...]) -> dict[str, str]:
    if not directory.exists():
        return {}
    return {
        str(p.relative_to(directory)): _sha256(p)
        for pattern in patterns
        for p in sorted(directory.rglob(pattern))
        if p.is_file()
    }


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:
        return "unknown"


def _read_json(path: Path):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def build_manifest() -> dict:
    docs = ("*.pdf", "*.docx", "*.xlsx")
    return {
        "commit_sha": _git_sha(),
        "model": (f"openrouter:{config.OPENROUTER_MODEL}"
                  if config.OPENROUTER_API_KEY else config.ANTHROPIC_MODEL),
        "run_started_at": datetime.now().isoformat(timespec="seconds"),
        "configuration": {
            "PLANNER_MAX_TOKENS": config.PLANNER_MAX_TOKENS,
            "WRITER_MAX_TOKENS": config.WRITER_MAX_TOKENS,
            "REVIEWER_MAX_TOKENS": config.REVIEWER_MAX_TOKENS,
            "PLANNER_CONTEXT_CHARS": config.PLANNER_CONTEXT_CHARS,
            "MIN_RETRIEVAL_SCORE": config.MIN_RETRIEVAL_SCORE,
            "MAX_REVISION_ROUNDS": config.MAX_REVISION_ROUNDS,
            "MAX_BUDGET_USD": config.MAX_BUDGET_USD,
            "EMBEDDING_MODEL": config.EMBEDDING_MODEL,
            "CHUNK_SIZE_CHARS": config.CHUNK_SIZE_CHARS,
        },
        "source_file_hashes": {
            "tender": _hash_dir(config.UPLOADS_DIR / "tender", docs),
            "schedule": _hash_dir(config.UPLOADS_DIR / "schedule", docs),
            "knowledge": _hash_dir(config.KNOWLEDGE_DIR, docs),
        },
        "archive_file_hashes": _hash_dir(config.ARCHIVE_DIR, docs),
        "approved_interview_answers": _read_json(
            config.PROCESSED_DIR / "_intake_answers.json"
        ),
        "approved_facts": [
            f for f in (_read_json(config.PROCESSED_DIR / "_facts.json") or [])
            if f.get("approved")
        ],
        "api_cost_usd": None,
        "generation_duration_minutes": None,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--cost", type=float, help="краен API разход (USD)")
    parser.add_argument("--duration", type=float, help="продължителност (мин)")
    args = parser.parse_args()

    out = Path(__file__).parent / "run_manifest.json"
    if (args.cost is not None or args.duration is not None) and out.exists():
        manifest = json.loads(out.read_text(encoding="utf-8"))
        if args.cost is not None:
            manifest["api_cost_usd"] = args.cost
        if args.duration is not None:
            manifest["generation_duration_minutes"] = args.duration
        out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print(f"Допълнен: {out}")
        return

    manifest = build_manifest()
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    n_archive = len(manifest["archive_file_hashes"])
    n_tender = len(manifest["source_file_hashes"]["tender"])
    print(f"Създаден: {out}")
    print(f"commit {manifest['commit_sha'][:10]} · модел {manifest['model']} · "
          f"tender файлове: {n_tender} · архив файлове: {n_archive}")


if __name__ == "__main__":
    main()
