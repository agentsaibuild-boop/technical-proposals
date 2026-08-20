"""Offline integration coverage for the real Chroma storage/query boundary."""

from __future__ import annotations

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

from src import document_indexer
from src.document_indexer import DocChunk, _index_chunks
from src.rag_retriever import retrieve


class DeterministicEmbedding(EmbeddingFunction[Documents]):
    """Tiny keyword embedding used to test Chroma without model downloads."""

    def __init__(self) -> None:
        pass

    def __call__(self, input: Documents) -> Embeddings:
        terms = ("excavation", "asphalt", "pipe")
        return [
            [float(text.lower().count(term)) for term in terms] + [0.01]
            for text in input
        ]

    @staticmethod
    def name() -> str:
        return "offline-deterministic-embedding"

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(_config: dict) -> "DeterministicEmbedding":
        return DeterministicEmbedding()


def test_real_ephemeral_chroma_indexes_and_retrieves_expected_page(monkeypatch):
    client = chromadb.EphemeralClient()
    embedding = DeterministicEmbedding()
    monkeypatch.setattr(document_indexer, "_chroma_client", lambda: client)
    monkeypatch.setattr(document_indexer, "_embedding_fn", lambda: embedding)

    chunks = [
        DocChunk("Excavation proceeds in controlled layers.", "scope.pdf", 7),
        DocChunk("Asphalt markings complete the road surface.", "method.pdf", 3),
    ]
    assert _index_chunks(chunks, "offline_integration") == 2

    results = retrieve("excavation", "offline_integration", top_k=2)

    assert results
    assert results[0].text == chunks[0].text
    assert results[0].source == "scope.pdf"
    assert results[0].page == 7
