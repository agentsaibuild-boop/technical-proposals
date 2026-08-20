"""Evaluate annotated query-to-evidence cases against the local RAG index.

The benchmark is API-free. It uses the configured local embedding model and
Chroma collections, so run it after indexing the representative documents.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.rag_retriever import RetrievedChunk, retrieve  # noqa: E402
from src.storage import write_json  # noqa: E402


def load_cases(path: Path) -> list[dict]:
    """Load and validate annotated retrieval cases."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("Retrieval cases must be a non-empty JSON array.")
    for index, case in enumerate(data, start=1):
        if not isinstance(case, dict):
            raise ValueError(f"Case {index} must be an object.")
        if not str(case.get("query", "")).strip():
            raise ValueError(f"Case {index} has no query.")
        if not str(case.get("collection", "")).strip():
            raise ValueError(f"Case {index} has no collection.")
        expected = case.get("expected")
        if not isinstance(expected, list) or not expected:
            raise ValueError(f"Case {index} has no expected evidence.")
        if any(not str(item.get("source", "")).strip() for item in expected):
            raise ValueError(f"Case {index} has expected evidence without a source.")
    return data


def _matches(chunk: RetrievedChunk, expected: dict) -> bool:
    """Return whether one retrieved chunk matches one annotation."""
    if chunk.source.strip().casefold() != str(expected["source"]).strip().casefold():
        return False
    if "page" in expected and chunk.page != expected["page"]:
        return False
    contains = str(expected.get("contains", "")).strip().casefold()
    return not contains or contains in chunk.text.casefold()


def evaluate_cases(
    cases: list[dict],
    *,
    default_top_k: int = 10,
    retrieve_fn: Callable[..., list[RetrievedChunk]] = retrieve,
) -> dict:
    """Return recall-at-k and reciprocal-rank metrics for annotated cases."""
    if default_top_k <= 0:
        raise ValueError("default_top_k must be positive.")
    details: list[dict] = []
    reciprocal_rank_total = 0.0
    hits = 0
    for index, case in enumerate(cases, start=1):
        top_k = int(case.get("top_k", default_top_k))
        if top_k <= 0:
            raise ValueError(f"Case {index} has a non-positive top_k.")
        chunks = retrieve_fn(case["query"], case["collection"], top_k=top_k)
        rank = next(
            (
                rank
                for rank, chunk in enumerate(chunks, start=1)
                if any(_matches(chunk, item) for item in case["expected"])
            ),
            None,
        )
        if rank is not None:
            hits += 1
            reciprocal_rank_total += 1.0 / rank
        details.append(
            {
                "id": str(case.get("id") or index),
                "query": case["query"],
                "collection": case["collection"],
                "top_k": top_k,
                "hit": rank is not None,
                "first_relevant_rank": rank,
                "retrieved": [
                    {
                        "source": chunk.source,
                        "page": chunk.page,
                        "score": chunk.score,
                    }
                    for chunk in chunks
                ],
            }
        )
    total = len(cases)
    return {
        "total": total,
        "hits": hits,
        "recall_at_k": hits / total if total else 0.0,
        "mrr": reciprocal_rank_total / total if total else 0.0,
        "details": details,
    }


def main() -> None:
    """Run the annotated local benchmark and write a JSON report."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output", type=Path,
                        default=Path("benchmark/retrieval_results.json"))
    parser.add_argument("--top-k", type=int, default=10)
    args = parser.parse_args()

    result = evaluate_cases(load_cases(args.cases), default_top_k=args.top_k)
    write_json(args.output, result)
    print(
        f"Retrieval benchmark: {result['hits']}/{result['total']} hits, "
        f"recall@k={result['recall_at_k']:.3f}, MRR={result['mrr']:.3f}"
    )
    print(f"Report: {args.output}")


if __name__ == "__main__":
    main()
