import pytest

from src.document_indexer import (
    DocChunk,
    ExtractionQualityError,
    _index_chunks,
    _split_text,
    chunk_markdown,
    index_paths,
    markdown_path,
)
from src.rag_retriever import retrieve, retrieve_for_section


def test_split_text_keeps_paragraphs_and_never_starts_mid_word():
    text = (
        "First paragraph contains complete sentences. It remains readable.\n\n"
        "Second paragraph is deliberately long enough to be placed in another chunk."
    )
    chunks = _split_text(text, size=58, overlap=20)
    assert chunks
    assert "paragraph" in " ".join(chunks)
    assert all(not chunk.startswith(("raph", "ond")) for chunk in chunks)
    assert all(len(chunk) <= 58 for chunk in chunks)


def test_chunk_markdown_discards_pdf_title_and_preserves_page(tmp_path):
    source = tmp_path / "offer.md"
    source.write_text(
        "# Offer\n\n<!-- page: 1 -->\nPage one fact.\n\n"
        "<!-- page: 2 -->\nPage two fact.",
        encoding="utf-8",
    )
    chunks = chunk_markdown(source, source_name="offer.pdf")
    assert [(chunk.text, chunk.page) for chunk in chunks] == [
        ("Page one fact.", 1),
        ("Page two fact.", 2),
    ]


def test_chunk_markdown_without_page_markers_keeps_all_content(tmp_path):
    source = tmp_path / "schedule.md"
    source.write_text("# Schedule\n\nWork item", encoding="utf-8")
    chunks = chunk_markdown(source)
    assert len(chunks) == 1
    assert chunks[0].page is None
    assert "Work item" in chunks[0].text


def test_markdown_artifacts_do_not_collide_for_identical_stems(tmp_path):
    tender = tmp_path / "tender" / "scope.pdf"
    archive = tmp_path / "archive" / "scope.docx"
    assert markdown_path(tender, tmp_path) != markdown_path(archive, tmp_path)


def test_split_text_repeats_markdown_table_header_per_chunk():
    table = "\n".join([
        "| Task | Days |",
        "|---|---|",
        "| Excavation | 10 |",
        "| Paving | 15 |",
        "| Marking | 2 |",
    ])
    chunks = _split_text(table, size=55)
    assert len(chunks) > 1
    assert all(chunk.startswith("| Task | Days |\n|---|---|") for chunk in chunks)
    assert "| Excavation | 10 |" in "\n".join(chunks)
    assert "| Marking | 2 |" in "\n".join(chunks)


def test_index_chunks_deduplicates_before_upsert(monkeypatch):
    calls = []

    class Collection:
        def upsert(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr("src.document_indexer.get_collection", lambda _: Collection())
    chunks = [
        DocChunk("Same text", "folder/offer.pdf", 1),
        DocChunk("Same text", "folder/offer.pdf", 1),
    ]
    assert _index_chunks(chunks, "test") == 1
    assert calls[0]["documents"] == ["Same text"]


def test_retrieve_rejects_blank_query_without_opening_collection(monkeypatch):
    monkeypatch.setattr(
        "src.rag_retriever.get_collection",
        lambda _: (_ for _ in ()).throw(AssertionError("must not be called")),
    )
    assert retrieve("   ", "test") == []


def test_retrieve_skips_low_score_and_duplicate_results(monkeypatch):
    class Collection:
        def count(self):
            return 3

        def query(self, **kwargs):
            return {
                "documents": [["Supported", "Supported", "Irrelevant"]],
                "metadatas": [[
                    {"source": "offer.pdf", "page": 1},
                    {"source": "offer.pdf", "page": 1},
                    {"source": "offer.pdf", "page": 2},
                ]],
                "distances": [[0.1, 0.1, 0.9]],
            }

    monkeypatch.setattr("src.rag_retriever.get_collection", lambda _: Collection())
    chunks = retrieve("work scope", "test", top_k=5)
    assert [(chunk.text, chunk.page) for chunk in chunks] == [("Supported", 1)]


def test_retrieve_for_section_embeds_query_once_for_all_collections(monkeypatch):
    embedded = []
    calls = []
    monkeypatch.setattr(
        "src.rag_retriever.embed_texts",
        lambda texts: embedded.append(texts) or [[0.1, 0.2]],
    )

    def fake_retrieve(query, collection, top_k, query_embedding=None):
        calls.append((query, collection, top_k, query_embedding))
        return []

    monkeypatch.setattr("src.rag_retriever.retrieve", fake_retrieve)
    result = retrieve_for_section("Scope", "Methods", ["tender", "schedule"])
    assert result == {"tender": [], "schedule": []}
    assert embedded == [["Scope. Methods"]]
    assert len(calls) == 2
    assert all(call[3] == [0.1, 0.2] for call in calls)


def test_index_paths_batches_documents_and_uses_requested_source_names(
    tmp_path, monkeypatch
):
    paths = [tmp_path / "one.pdf", tmp_path / "two.pdf"]
    markdown = []
    for path, text in zip(paths, ("One", "Two")):
        md_path = tmp_path / f"{path.stem}.md"
        md_path.write_text(text, encoding="utf-8")
        markdown.append(md_path)

    monkeypatch.setattr(
        "src.document_indexer.convert_to_markdown",
        lambda path, **_kwargs: markdown[paths.index(path)],
    )
    indexed = []
    monkeypatch.setattr(
        "src.document_indexer._index_chunks",
        lambda chunks, collection: indexed.extend(chunks) or len(chunks),
    )
    count, result = index_paths(paths, "test", ["first.pdf", "second.pdf"])
    assert count == 2
    assert result == markdown
    assert [(chunk.text, chunk.source) for chunk in indexed] == [
        ("One", "first.pdf"), ("Two", "second.pdf"),
    ]


def test_index_paths_rejects_zero_chunks_before_opening_collection(
    tmp_path, monkeypatch
):
    source = tmp_path / "empty.docx"
    markdown = tmp_path / "empty.md"
    markdown.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        "src.document_indexer.convert_to_markdown", lambda _path, **_kwargs: markdown
    )
    monkeypatch.setattr(
        "src.document_indexer._index_chunks",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("index must not be opened for empty content")
        ),
    )

    with pytest.raises(ExtractionQualityError, match="No indexable content"):
        index_paths([source], "test")
