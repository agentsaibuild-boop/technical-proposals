"""RAG retriever — хибридно търсене (dense + BM25 → RRF → reranker) с цитати.

Защо хибридно: семантичното търсене само по себе си се проваля точно там,
където тръжната документация е най-конкретна — „чл. 137", „БДС EN 1090-2",
номер на позиция от КСС, количество. Тези низове са редки и косинусовото
сходство ги размива. BM25 ги хваща точно, а dense хваща перифразите.
Двете класирания се сливат по РАНГ (RRF), не по оценка — скалите им са
несравними. Накрая cross-encoder пренарежда финалистите, ако е наличен.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from . import config, lexical
from .document_indexer import get_collection

log = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    text: str
    source: str
    page: int | None
    score: float
    # Непроменлив идентификатор: "<файл>:<страница>:<hash на текста>" —
    # преживява преименуване на файл и разместване на страници.
    chunk_id: str = ""
    start: int | None = None
    end: int | None = None
    dense_score: float | None = None
    lexical_score: float | None = None

    def citation(self) -> str:
        if self.page is not None:
            return f"[източник: {self.source}, стр. {self.page}]"
        return f"[източник: {self.source}]"


# ---------------------------------------------------------------------------
# Лексикален индекс — построява се лениво от съдържанието на колекцията
# ---------------------------------------------------------------------------

# {име на колекция: (брой чанкове, ids, documents, metadatas, BM25)}
_corpus_cache: dict[str, tuple] = {}


def clear_cache() -> None:
    """Изхвърля лексикалните индекси (след преиндексиране)."""
    _corpus_cache.clear()


def _corpus(collection_name: str, col, count: int):
    """BM25 индекс + суровите документи на колекцията (кеширани)."""
    cached = _corpus_cache.get(collection_name)
    if cached and cached[0] == count:
        return cached[1:]

    data = col.get(include=["documents", "metadatas"])
    ids = list(data.get("ids") or [])
    documents = list(data.get("documents") or [])
    metadatas = list(data.get("metadatas") or [])
    index = lexical.BM25.build(documents)
    _corpus_cache[collection_name] = (count, ids, documents, metadatas, index)
    log.info("Лексикален индекс за %s: %d чанка", collection_name, len(ids))
    return ids, documents, metadatas, index


# ---------------------------------------------------------------------------
# Reranker (cross-encoder) — по избор; липсата му не спира търсенето
# ---------------------------------------------------------------------------

_reranker: object | None = None
_reranker_failed = False


def _get_reranker():
    global _reranker, _reranker_failed
    if not config.RERANK_ENABLED or not config.RERANKER_MODEL:
        return None
    if _reranker is not None or _reranker_failed:
        return _reranker
    try:
        from sentence_transformers import CrossEncoder

        _reranker = CrossEncoder(config.RERANKER_MODEL)
        log.info("Reranker зареден: %s", config.RERANKER_MODEL)
    except Exception as exc:
        # офлайн машина, липсващ модел, малко памет — търсенето продължава
        # без пренареждане вместо да се счупи
        _reranker_failed = True
        log.warning("Reranker недостъпен (%s) — само RRF подредба", exc)
    return _reranker


def _sigmoid(x: float) -> float:
    import math

    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


# ---------------------------------------------------------------------------
# Търсене
# ---------------------------------------------------------------------------


def _to_chunk(chunk_id: str, text: str, meta: dict, score: float,
              dense: float | None, lex: float | None) -> RetrievedChunk:
    page = (meta or {}).get("page")
    start = (meta or {}).get("start")
    end = (meta or {}).get("end")
    return RetrievedChunk(
        text=text,
        source=str((meta or {}).get("source", "?")),
        page=None if page in (None, -1) else int(page),
        score=score,
        chunk_id=chunk_id,
        start=None if start in (None, -1) else int(start),
        end=None if end in (None, -1) else int(end),
        dense_score=dense,
        lexical_score=lex,
    )


def retrieve(
    query: str,
    collection_name: str,
    top_k: int = 5,
) -> list[RetrievedChunk]:
    """Връща top_k най-релевантни чанкове + цитати (хибридно търсене)."""
    col = get_collection(collection_name)
    count = col.count()
    if count == 0:
        return []

    candidates = max(top_k, min(config.RETRIEVAL_CANDIDATES, count))

    # --- 1. Семантично класиране ------------------------------------------
    dense_rank: list[str] = []
    dense_scores: dict[str, float] = {}
    payload: dict[str, tuple[str, dict]] = {}

    result = col.query(
        query_texts=[query],
        n_results=candidates,
        include=["documents", "metadatas", "distances"],
    )
    for chunk_id, text, meta, distance in zip(
        result["ids"][0],
        result["documents"][0],
        result["metadatas"][0],
        result["distances"][0],
    ):
        dense_rank.append(chunk_id)
        dense_scores[chunk_id] = 1.0 - float(distance)  # cosine distance → сходство
        payload[chunk_id] = (text, meta)

    # --- 2. Лексикално класиране ------------------------------------------
    ids, documents, metadatas, index = _corpus(collection_name, col, count)
    lex_rank: list[str] = []
    lex_scores: dict[str, float] = {}
    for position, score in index.top_n(query, candidates):
        if position >= len(ids):
            continue
        chunk_id = ids[position]
        lex_rank.append(chunk_id)
        lex_scores[chunk_id] = score
        payload.setdefault(chunk_id, (documents[position], metadatas[position]))

    # --- 3. Сливане по ранг ------------------------------------------------
    fused = lexical.reciprocal_rank_fusion(
        [r for r in (dense_rank, lex_rank) if r], k=config.RRF_K
    )
    if not fused:
        return []

    # Прагът важи само за чанкове, дошли ЕДИНСТВЕНО от семантичното търсене.
    # Точно съвпадение по идентификатор често има ниско косинусово сходство —
    # изхвърлянето му по този праг е точно грешката, която BM25 поправя.
    def keep(chunk_id: str) -> bool:
        if chunk_id in lex_scores:
            return True
        return dense_scores.get(chunk_id, 0.0) >= config.MIN_RETRIEVAL_SCORE

    ordered = sorted(
        (cid for cid in fused if keep(cid)),
        key=lambda cid: fused[cid],
        reverse=True,
    )[:candidates]
    if not ordered:
        return []

    # --- 4. Пренареждане с cross-encoder (ако е наличен) -------------------
    reranker = _get_reranker()
    final_scores: dict[str, float] = {}
    if reranker is not None:
        try:
            pairs = [(query, payload[cid][0]) for cid in ordered]
            raw = reranker.predict(pairs)
            final_scores = {
                cid: _sigmoid(float(value)) for cid, value in zip(ordered, raw)
            }
            ordered.sort(key=lambda cid: final_scores[cid], reverse=True)
        except Exception as exc:
            log.warning("Пренареждането се провали (%s) — остава RRF подредбата", exc)
            final_scores = {}

    if not final_scores:
        top = max(fused[cid] for cid in ordered) or 1.0
        final_scores = {cid: fused[cid] / top for cid in ordered}

    return [
        _to_chunk(
            cid,
            payload[cid][0],
            payload[cid][1],
            round(final_scores[cid], 4),
            dense_scores.get(cid),
            lex_scores.get(cid),
        )
        for cid in ordered[:top_k]
    ]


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
