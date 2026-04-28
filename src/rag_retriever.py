"""RAG retriever — семантично търсене в ChromaDB с цитати."""

from __future__ import annotations

from dataclasses import dataclass

from . import config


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
    raise NotImplementedError("TODO: ChromaDB query + RetrievedChunk mapping")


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
    raise NotImplementedError("TODO: multi-collection retrieve")
