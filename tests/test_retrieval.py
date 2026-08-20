"""Тестове за хибридното търсене (Stage 1).

Работят БЕЗ chromadb и без embedding модел — колекцията е подменена с
двойник, за да може логиката на сливане и филтриране да се тества офлайн.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import config, lexical, rag_retriever  # noqa: E402
from src.document_indexer import _split_text, WindowedEmbeddingFunction  # noqa: E402


# ---------------------------------------------------------------------------
# Лексикално търсене
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "forms",
    [
        ("изискване", "изисквания", "изискванията"),
        ("работа", "работата", "работи", "работите"),
        ("качество", "качеството"),
        ("документ", "документа", "документи", "документите"),
        ("обект", "обекта", "обектът", "обекти"),
        # -ност е всекидневно в жанра и се чупи лесно при грубо рязане
        ("безопасност", "безопасността"),
        ("дейност", "дейности", "дейностите", "дейността"),
    ],
)
def test_stemmer_unifies_inflected_forms(forms):
    stems = {lexical.stem(f) for f in forms}
    assert len(stems) == 1, f"{forms} → {stems}"


def test_stemmer_keeps_short_words_and_numbers_intact():
    # къси думи остават цели — иначе несвързани думи се сливат
    assert lexical.stem("акт") == "акт"
    assert lexical.stem("вода") != lexical.stem("воден")
    # токени с цифри НИКОГА не се режат — те са точните идентификатори
    assert lexical.stem("1090-2") == "1090-2"
    assert lexical.stem("137") == "137"


def test_tokenize_splits_article_references():
    assert lexical.tokenize("чл. 137 от ЗУТ") == ["чл", "137", "от", "зут"]


def test_bm25_ranks_exact_identifier_first():
    docs = [
        "Общи изисквания към организацията на строителния процес.",
        "Въвеждането в експлоатация се извършва съгласно чл. 137 от ЗУТ.",
        "Контролът на качеството обхваща всички видове строително-монтажни работи.",
    ]
    index = lexical.BM25.build(docs)
    top = index.top_n("чл. 137 ЗУТ", 3)
    assert top, "точното съвпадение трябва да върне резултат"
    assert top[0][0] == 1


def test_bm25_returns_zero_scores_for_absent_terms():
    index = lexical.BM25.build(["организация на работата"])
    assert index.top_n("асфалтополагане", 5) == []


def test_rrf_rewards_documents_found_by_both_rankings():
    dense = ["a", "b", "c"]
    lex = ["c", "a", "z"]
    fused = lexical.reciprocal_rank_fusion([dense, lex], k=60)
    # "a" е 1-ви и 2-ри; "c" е 3-ти и 1-ви — и двата бият самотните
    assert fused["a"] > fused["b"]
    assert fused["c"] > fused["z"]


# ---------------------------------------------------------------------------
# Чанкове с диапазон (непроменлив идентификатор)
# ---------------------------------------------------------------------------


def test_split_text_returns_spans_that_locate_the_chunk():
    text = "  " + ("А" * 40 + ". ") * 60
    parts = _split_text(text, 300, 50)
    assert len(parts) > 1
    for chunk, start, end in parts:
        assert text[start:end] == chunk


def test_split_text_single_chunk_keeps_leading_offset():
    parts = _split_text("\n\n  Организация на работата.", 1500, 200)
    (chunk, start, end) = parts[0]
    assert chunk == "Организация на работата."
    assert start == 4 and end == 4 + len(chunk)


# ---------------------------------------------------------------------------
# Прозоречно вграждане
# ---------------------------------------------------------------------------


def test_windowed_embedding_covers_whole_chunk():
    """Всеки прозорец трябва да стигне до модела — не само първият."""
    seen: list[str] = []

    def fake_base(texts):
        seen.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    fn = WindowedEmbeddingFunction(fake_base, window=10)
    out = fn(["А" * 35])
    assert len(seen) == 4, "35 символа / прозорец 10 = 4 прозореца"
    assert len(out) == 1, "връща се един вектор на документ"
    assert pytest.approx(sum(x * x for x in out[0]), rel=1e-6) == 1.0


def test_windowed_embedding_averages_and_normalises():
    def fake_base(texts):
        return [[1.0, 0.0] if i == 0 else [0.0, 1.0] for i, _ in enumerate(texts)]

    fn = WindowedEmbeddingFunction(fake_base, window=5)
    vector = fn(["АААААБББББ"])[0]
    assert pytest.approx(vector[0], rel=1e-6) == pytest.approx(vector[1], rel=1e-6)
    assert pytest.approx(sum(x * x for x in vector), rel=1e-6) == 1.0


# ---------------------------------------------------------------------------
# Хибридното търсене от край до край (с двойник на колекцията)
# ---------------------------------------------------------------------------


class FakeCollection:
    """Двойник на chroma колекция: dense резултатите се задават ръчно."""

    def __init__(self, docs: list[tuple[str, str, dict]], dense_order, distances):
        self._docs = docs
        self._dense_order = dense_order
        self._distances = distances

    def count(self) -> int:
        return len(self._docs)

    def get(self, include=None):
        return {
            "ids": [d[0] for d in self._docs],
            "documents": [d[1] for d in self._docs],
            "metadatas": [d[2] for d in self._docs],
        }

    def query(self, query_texts, n_results, include=None):
        by_id = {d[0]: d for d in self._docs}
        order = self._dense_order[:n_results]
        return {
            "ids": [order],
            "documents": [[by_id[i][1] for i in order]],
            "metadatas": [[by_id[i][2] for i in order]],
            "distances": [[self._distances[i] for i in order]],
        }


def _meta(source="Документация.pdf", page=3, start=0, end=50):
    return {"source": source, "page": page, "start": start, "end": end}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    rag_retriever.clear_cache()
    monkeypatch.setattr(config, "RERANK_ENABLED", False)
    yield
    rag_retriever.clear_cache()


def test_retrieve_surfaces_exact_match_the_dense_threshold_would_have_dropped(
    monkeypatch,
):
    """Регресия: чанк с точния идентификатор, но ниско косинусово сходство.

    Преди хибридното търсене прагът MIN_RETRIEVAL_SCORE го изхвърляше и
    писарят никога не виждаше нормата, която трябва да цитира.
    """
    docs = [
        ("c1", "Общи приказки за организацията на строителството.", _meta()),
        ("c2", "Въвеждане в експлоатация съгласно чл. 137 от ЗУТ.", _meta(page=9)),
    ]
    # dense харесва грешния чанк; правилният е под прага
    fake = FakeCollection(docs, dense_order=["c1", "c2"],
                          distances={"c1": 0.5, "c2": 0.95})
    monkeypatch.setattr(rag_retriever, "get_collection", lambda name: fake)

    hits = rag_retriever.retrieve("чл. 137 ЗУТ", "tender", top_k=2)
    ids = [h.chunk_id for h in hits]
    assert "c2" in ids, "точното съвпадение трябва да оцелее прага"
    assert hits[0].chunk_id == "c2", "и да е първо"
    assert hits[0].lexical_score and hits[0].lexical_score > 0


def test_retrieve_still_applies_threshold_to_dense_only_noise(monkeypatch):
    docs = [
        ("c1", "Съвсем несвързан текст за озеленяване.", _meta()),
    ]
    fake = FakeCollection(docs, dense_order=["c1"], distances={"c1": 0.99})
    monkeypatch.setattr(rag_retriever, "get_collection", lambda name: fake)

    assert rag_retriever.retrieve("асфалтополагане", "tender", top_k=5) == []


def test_retrieve_carries_immutable_identifiers(monkeypatch):
    docs = [("c1", "Контрол на качеството.", _meta(start=120, end=180))]
    fake = FakeCollection(docs, dense_order=["c1"], distances={"c1": 0.1})
    monkeypatch.setattr(rag_retriever, "get_collection", lambda name: fake)

    hit = rag_retriever.retrieve("контрол на качеството", "tender", top_k=1)[0]
    assert hit.chunk_id == "c1"
    assert (hit.start, hit.end) == (120, 180)
    assert hit.citation() == "[източник: Документация.pdf, стр. 3]"


def test_retrieve_empty_collection_returns_nothing(monkeypatch):
    fake = FakeCollection([], dense_order=[], distances={})
    monkeypatch.setattr(rag_retriever, "get_collection", lambda name: fake)
    assert rag_retriever.retrieve("каквото и да е", "tender") == []


def test_corpus_cache_rebuilds_when_collection_grows(monkeypatch):
    docs = [("c1", "Първи чанк.", _meta())]
    fake = FakeCollection(docs, dense_order=["c1"], distances={"c1": 0.1})
    monkeypatch.setattr(rag_retriever, "get_collection", lambda name: fake)
    rag_retriever.retrieve("първи", "tender", top_k=1)

    docs.append(("c2", "Втори чанк за асфалтополагане.", _meta()))
    fake._dense_order = ["c1", "c2"]
    fake._distances["c2"] = 0.2
    hits = rag_retriever.retrieve("асфалтополагане", "tender", top_k=2)
    assert any(h.chunk_id == "c2" for h in hits), "новият чанк трябва да е индексиран"


def test_reranker_failure_falls_back_to_rrf(monkeypatch):
    docs = [
        ("c1", "Организация на работата.", _meta()),
        ("c2", "Контрол на качеството.", _meta()),
    ]
    fake = FakeCollection(docs, dense_order=["c1", "c2"],
                          distances={"c1": 0.1, "c2": 0.2})
    monkeypatch.setattr(rag_retriever, "get_collection", lambda name: fake)

    class Exploding:
        def predict(self, pairs):
            raise RuntimeError("моделът не се зареди")

    monkeypatch.setattr(config, "RERANK_ENABLED", True)
    monkeypatch.setattr(rag_retriever, "_get_reranker", lambda: Exploding())

    hits = rag_retriever.retrieve("организация", "tender", top_k=2)
    assert len(hits) == 2, "провалът на reranker-а не спира търсенето"
