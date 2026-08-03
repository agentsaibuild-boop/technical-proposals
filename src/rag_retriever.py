"""RAG retriever — семантично търсене в ChromaDB с цитати."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from . import config
from .document_indexer import get_collection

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
) -> list[RetrievedChunk]:
    """Връща top_k най-релевантни чанкове + цитати."""
    col = get_collection(collection_name)
    count = col.count()
    if count == 0:
        return []

    result = col.query(
        query_texts=[query],
        n_results=min(top_k, count),
        include=["documents", "metadatas", "distances"],
    )

    chunks: list[RetrievedChunk] = []
    for text, meta, distance in zip(
        result["documents"][0], result["metadatas"][0], result["distances"][0]
    ):
        score = 1.0 - float(distance)  # cosine distance → сходство
        if score < config.MIN_RETRIEVAL_SCORE:
            continue  # нерелевантни резултати не стигат до писаря
        page = meta.get("page")
        chunks.append(
            RetrievedChunk(
                text=text,
                source=str(meta.get("source", "?")),
                page=None if page in (None, -1) else int(page),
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


def retrieve_for_section(
    section_title: str,
    section_brief: str,
    required_sources: list[str] | None = None,
) -> dict[str, list[RetrievedChunk]]:
    """Извлича релевантни чанкове за един раздел.

    Args:
        required_sources: от плана — кои колекции са нужни за раздела
            (подмножество на "offers"/"regulations"/"tender"/"schedule").
            Празно/None или без валидни стойности → търси във всички.

    Returns:
        {"offers": [...], "regulations": [...], "tender": [...], "schedule": [...]}
        (ключове само за търсените колекции)
    """
    query = f"{section_title}. {section_brief}".strip()
    wanted = [s for s in (required_sources or []) if s in _COLLECTION_MAP]
    if not wanted:
        wanted = list(_COLLECTION_MAP)
    return {
        key: retrieve(query, _COLLECTION_MAP[key][0], top_k=_COLLECTION_MAP[key][1])
        for key in wanted
    }
