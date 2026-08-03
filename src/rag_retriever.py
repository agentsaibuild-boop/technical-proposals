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
        page = meta.get("page")
        chunks.append(
            RetrievedChunk(
                text=text,
                source=str(meta.get("source", "?")),
                page=None if page in (None, -1) else int(page),
                score=1.0 - float(distance),  # cosine distance → сходство
            )
        )
    return chunks


def retrieve_for_section(
    section_title: str,
    section_brief: str,
) -> dict[str, list[RetrievedChunk]]:
    """Извлича релевантни чанкове от 4-те колекции за един раздел.

    Returns:
        {
            "offers": [...],       # стари оферти
            "regulations": [...],  # нормативи
            "tender": [...],       # текущата тръжна документация
            "schedule": [...],     # линеен график
        }
    """
    query = f"{section_title}. {section_brief}".strip()
    return {
        "offers": retrieve(query, config.COLLECTION_OFFERS, top_k=5),
        "regulations": retrieve(query, config.COLLECTION_REGULATIONS, top_k=3),
        "tender": retrieve(query, config.COLLECTION_TENDER, top_k=4),
        "schedule": retrieve(query, config.COLLECTION_SCHEDULE, top_k=3),
    }
