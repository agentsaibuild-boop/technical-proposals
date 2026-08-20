"""Semantic retrieval from ChromaDB with citeable source metadata."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from . import config
from .document_indexer import embed_texts, get_collection

log = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    text: str
    source: str
    page: int | None
    score: float

    def citation(self) -> str:
        if self.page is not None:
            return f"[източник: {self.source}, стр. {self.page}]"
        return f"[източник: {self.source}]"


def retrieve(
    query: str,
    collection_name: str,
    top_k: int = 5,
    query_embedding: list[float] | None = None,
) -> list[RetrievedChunk]:
    """Return relevant, citeable chunks ordered by vector similarity."""
    if not query.strip() or top_k <= 0:
        return []
    col = get_collection(collection_name)
    count = col.count()
    if count == 0:
        return []

    query_input = (
        {"query_embeddings": [query_embedding]}
        if query_embedding is not None
        else {"query_texts": [query]}
    )
    result = col.query(
        **query_input,
        n_results=min(top_k, count),
        include=["documents", "metadatas", "distances"],
    )

    documents = result.get("documents") or [[]]
    metadatas = result.get("metadatas") or [[]]
    distances = result.get("distances") or [[]]
    chunks: list[RetrievedChunk] = []
    seen: set[tuple[str, int | None, str]] = set()
    for text, meta, distance in zip(
        documents[0] or [], metadatas[0] or [], distances[0] or []
    ):
        score = 1.0 - float(distance)
        if score < config.MIN_RETRIEVAL_SCORE:
            continue
        page = (meta or {}).get("page")
        page = None if page in (None, -1) else int(page)
        source = str((meta or {}).get("source", "?"))
        key = (source, page, str(text))
        if key in seen:
            continue
        seen.add(key)
        chunks.append(
            RetrievedChunk(
                text=str(text),
                source=source,
                page=page,
                score=score,
            )
        )
    return chunks


_COLLECTION_MAP = {
    "offers": (config.COLLECTION_OFFERS, 5),
    "regulations": (config.COLLECTION_REGULATIONS, 3),
    "tender": (config.COLLECTION_TENDER, 4),
    "schedule": (config.COLLECTION_SCHEDULE, 3),
}


def build_section_query(
    section_title: str,
    section_brief: str,
    requirement_contexts: list[str] | None = None,
) -> str:
    """Build one embedding query including the section's exact obligations.

    Requirement strings should include their ID, type, source document, and
    clause/page location when known.  Empty entries are ignored and duplicate
    entries retain their first occurrence.
    """
    base = [section_title.strip(), section_brief.strip()]
    requirements = list(
        dict.fromkeys(
            context.strip()
            for context in (requirement_contexts or [])
            if context and context.strip()
        )
    )
    if requirements:
        base.append("Tender requirements: " + " | ".join(requirements))
    return ". ".join(part for part in base if part).strip()


def retrieve_for_section(
    section_title: str,
    section_brief: str,
    required_sources: list[str] | None = None,
    requirement_contexts: list[str] | None = None,
) -> dict[str, list[RetrievedChunk]]:
    """Retrieve evidence for a planned section.

    Empty ``required_sources`` requests all collections. Unknown source names
    are ignored so older or partially generated plans remain usable.
    """
    query = build_section_query(
        section_title, section_brief, requirement_contexts
    )
    wanted = list(dict.fromkeys(
        s for s in (required_sources or []) if s in _COLLECTION_MAP
    ))
    if not wanted:
        wanted = list(_COLLECTION_MAP)
    query_embedding = embed_texts([query])[0]
    return {
        key: retrieve(
            query,
            _COLLECTION_MAP[key][0],
            top_k=_COLLECTION_MAP[key][1],
            query_embedding=query_embedding,
        )
        for key in wanted
    }
