"""Convert supported documents to Markdown and index citeable chunks in ChromaDB."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import config, workflow_state

log = logging.getLogger(__name__)

PAGE_MARKER_RE = re.compile(r"<!-- page: (\d+) -->")

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx"}


class ExtractionQualityError(ValueError):
    """Raised when conversion would silently omit critical document content."""


@dataclass
class DocChunk:
    text: str
    source: str
    page: int | None


def markdown_path(path: Path, output_dir: Path | None = None) -> Path:
    """Return a collision-resistant path for a converted Markdown artifact."""
    output_dir = output_dir or config.PROCESSED_DIR
    source_hash = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()
    return output_dir / f"{path.stem}-{source_hash[:12]}.md"


# Warnings from the most recent conversion batch, consumed by the UI.
_warnings: list[str] = []


def pop_warnings() -> list[str]:
    """Return and clear accumulated conversion warnings."""
    global _warnings
    out, _warnings = _warnings, []
    return out


# Conversion to Markdown


def pdf_to_markdown(
    pdf_path: Path,
    output_dir: Path | None = None,
    *,
    strict_extraction: bool = False,
) -> Path:
    """Convert a PDF and optionally reject suspiciously incomplete extraction."""
    import pymupdf

    output_dir = output_dir or config.PROCESSED_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = markdown_path(pdf_path, output_dir)

    parts: list[str] = [f"# {pdf_path.stem}\n"]
    total_pages = 0
    empty_pages = 0
    total_chars = 0
    with pymupdf.open(pdf_path) as doc:
        for page_num, page in enumerate(doc, start=1):
            total_pages += 1
            text = page.get_text("text").strip()
            if not text:
                empty_pages += 1
                continue
            total_chars += len(text)
            parts.append(f"\n<!-- page: {page_num} -->\n")
            parts.append(text)

    if total_pages == 0:
        raise ExtractionQualityError(f"PDF has no pages: {pdf_path.name}")
    if total_chars == 0:
        raise ExtractionQualityError(
            f"PDF has no extractable text: {pdf_path.name}. Run OCR before indexing."
        )

    # Warn when text extraction indicates a scanned PDF without OCR.
    avg_chars = total_chars / max(total_pages - empty_pages, 1)
    incomplete_extraction = total_pages and (
        empty_pages > total_pages / 2
        or avg_chars < config.SCANNED_PDF_MIN_CHARS_PER_PAGE
    )
    if incomplete_extraction:
        _warnings.append(
            f"⚠️ „{pdf_path.name}“: {empty_pages}/{total_pages} празни страници, "
            f"~{avg_chars:.0f} символа/стр. — вероятно е СКАНИРАН PDF без текстов "
            "слой. Индексиран е само наличният текст; за пълно покритие е нужен OCR."
        )
        if strict_extraction:
            raise ExtractionQualityError(
                f"PDF extraction is critically incomplete for {pdf_path.name}: "
                f"{empty_pages}/{total_pages} empty pages and about "
                f"{avg_chars:.0f} characters per non-empty page. Run OCR first."
            )

    out_path.write_text("\n".join(parts), encoding="utf-8")
    log.info("PDF converted to Markdown: %s (%d bytes)", out_path.name, out_path.stat().st_size)
    return out_path


def docx_to_markdown(docx_path: Path, output_dir: Path | None = None) -> Path:
    """Convert a DOCX to Markdown. DOCX has no reliable page metadata."""
    import docx  # python-docx

    output_dir = output_dir or config.PROCESSED_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = markdown_path(docx_path, output_dir)

    document = docx.Document(str(docx_path))
    parts: list[str] = [f"# {docx_path.stem}\n"]
    paragraphs = {id(paragraph._element): paragraph for paragraph in document.paragraphs}
    tables = {id(table._element): table for table in document.tables}

    for element in document.element.body:
        tag = element.tag.split("}")[-1]
        if tag == "p":
            para = paragraphs.get(id(element))
            if para is None or not para.text.strip():
                continue
            style = (para.style.name or "").lower() if para.style else ""
            text = para.text.strip()
            if style.startswith("heading 1"):
                parts.append(f"\n## {text}\n")
            elif style.startswith("heading"):
                parts.append(f"\n### {text}\n")
            else:
                parts.append(text)
        elif tag == "tbl":
            table = tables.get(id(element))
            if table is None:
                continue
            for i, row in enumerate(table.rows):
                cells = [_markdown_cell(c.text) for c in row.cells]
                parts.append("| " + " | ".join(cells) + " |")
                if i == 0:
                    parts.append("|" + "---|" * len(cells))
            parts.append("")

    out_path.write_text("\n".join(parts), encoding="utf-8")
    log.info("DOCX converted to Markdown: %s (%d bytes)", out_path.name, out_path.stat().st_size)
    return out_path


def _markdown_cell(value: object) -> str:
    """Convert a table cell to one safe Markdown-table value."""
    return " ".join(str(value).split()).replace("|", "\\|")


def xlsx_to_markdown(xlsx_path: Path, output_dir: Path | None = None) -> Path:
    """Convert each non-empty XLSX worksheet to a Markdown table."""
    import openpyxl

    output_dir = output_dir or config.PROCESSED_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = markdown_path(xlsx_path, output_dir)

    formula_wb = openpyxl.load_workbook(
        str(xlsx_path), data_only=False, read_only=True
    )
    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True, read_only=True)
    missing_formula_cache: list[str] = []
    for formula_sheet in formula_wb.worksheets:
        cached_sheet = wb[formula_sheet.title]
        for row in formula_sheet.iter_rows():
            for cell in row:
                if cell.data_type != "f":
                    continue
                if cached_sheet[cell.coordinate].value is None:
                    missing_formula_cache.append(
                        f"{formula_sheet.title}!{cell.coordinate}"
                    )
                    if len(missing_formula_cache) >= 20:
                        break
            if len(missing_formula_cache) >= 20:
                break
        if len(missing_formula_cache) >= 20:
            break
    formula_wb.close()
    if missing_formula_cache:
        wb.close()
        locations = ", ".join(missing_formula_cache)
        raise ExtractionQualityError(
            f"XLSX formulas have no cached values in {xlsx_path.name}: {locations}. "
            "Recalculate and save the workbook before indexing."
        )
    parts: list[str] = [f"# {xlsx_path.stem}\n"]

    for sheet in wb.worksheets:
        parts.append(f"\n## Sheet: {sheet.title}\n")
        first = True
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if v is None else _markdown_cell(v) for v in row]
            if not any(cells):
                continue
            parts.append("| " + " | ".join(cells) + " |")
            if first:
                parts.append("|" + "---|" * len(cells))
                first = False

    wb.close()
    out_path.write_text("\n".join(parts), encoding="utf-8")
    log.info("XLSX converted to Markdown: %s (%d bytes)", out_path.name, out_path.stat().st_size)
    return out_path


def convert_to_markdown(
    path: Path,
    output_dir: Path | None = None,
    *,
    strict_extraction: bool = False,
) -> Path:
    """Dispatch conversion by file extension."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pdf_to_markdown(
            path, output_dir, strict_extraction=strict_extraction
        )
    if ext == ".docx":
        return docx_to_markdown(path, output_dir)
    if ext == ".xlsx":
        return xlsx_to_markdown(path, output_dir)
    raise ValueError(f"Unsupported file format: {path.name}")


# Chunking


def _split_oversized_block(block: str, size: int) -> list[str]:
    """Split one long block at sentence boundaries without cutting words."""
    sentences = re.split(r"(?<=[.!?;:])\s+", block.strip())
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        if len(sentence) > size:
            if current:
                chunks.append(current)
                current = ""
            words = sentence.split()
            line = ""
            for word in words:
                if line and len(line) + len(word) + 1 > size:
                    chunks.append(line)
                    line = word
                else:
                    line = f"{line} {word}".strip()
            if line:
                chunks.append(line)
        elif current and len(current) + len(sentence) + 1 > size:
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks


def _split_table(block: str, size: int) -> list[str]:
    """Split a Markdown table by rows while repeating its header."""
    lines = [line for line in block.splitlines() if line.strip()]
    if len(lines) < 3 or not lines[0].lstrip().startswith("|"):
        return _split_oversized_block(block, size)
    header = "\n".join(lines[:2])
    if len(header) >= size:
        return _split_oversized_block(block, size)
    chunks: list[str] = []
    current = header
    for row in lines[2:]:
        if len(row) > size - len(header) - 1:
            if current != header:
                chunks.append(current)
            chunks.extend(_split_oversized_block(f"{header}\n{row}", size))
            current = header
        elif len(current) + len(row) + 1 > size:
            chunks.append(current)
            current = f"{header}\n{row}"
        else:
            current = f"{current}\n{row}"
    if current != header:
        chunks.append(current)
    return chunks


def _split_text(text: str, size: int, overlap: int = 0) -> list[str]:
    """Create self-contained chunks on paragraph and sentence boundaries.

    ``overlap`` is retained for API compatibility but deliberately ignored. Raw
    character overlap duplicated text and frequently started chunks mid-word.
    """
    del overlap
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    chunks: list[str] = []
    current = ""
    for block in blocks:
        if block.lstrip().startswith("|"):
            units = _split_table(block, size)
        else:
            units = _split_oversized_block(block, size) if len(block) > size else [block]
        for unit in units:
            if current and len(current) + len(unit) + 2 > size:
                chunks.append(current)
                current = unit
            else:
                current = f"{current}\n\n{unit}".strip()
    if current:
        chunks.append(current)
    return chunks


def chunk_markdown(md_path: Path, source_name: str | None = None) -> list[DocChunk]:
    """Return chunks with source and page metadata from converted Markdown."""
    source = source_name or md_path.stem
    text = md_path.read_text(encoding="utf-8")

    chunks: list[DocChunk] = []
    pieces = PAGE_MARKER_RE.split(text)
    # Ignore the generated document title before the first PDF page marker.
    first_content_index = 2 if len(pieces) > 1 else 0
    page: int | None = None
    for i, piece in enumerate(pieces):
        if i % 2 == 1:
            page = int(piece)
            continue
        if i < first_content_index:
            continue
        for part in _split_text(
            piece, config.CHUNK_SIZE_CHARS, config.CHUNK_OVERLAP_CHARS
        ):
            chunks.append(DocChunk(text=part, source=source, page=page))
    return chunks


# ChromaDB


@lru_cache(maxsize=1)
def _chroma_client():
    import chromadb

    config.CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(config.CHROMA_DIR))


@lru_cache(maxsize=1)
def _embedding_fn():
    from chromadb.utils.embedding_functions import (
        SentenceTransformerEmbeddingFunction,
    )

    return SentenceTransformerEmbeddingFunction(model_name=config.EMBEDDING_MODEL)


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed multiple texts in one model batch."""
    if not texts:
        return []
    return _embedding_fn()(texts)


def get_collection(name: str) -> Any:
    return _chroma_client().get_or_create_collection(
        name=name,
        embedding_function=_embedding_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def collection_count(name: str) -> int:
    """Return the usable collection count without loading the embedding model.

    A collection with a persisted non-ready manifest may contain only part of
    a failed replacement. Treat it as empty until a deterministic rebuild has
    completed and its expected count has been verified.
    """
    manifest = workflow_state.load_index_manifest(name)
    if manifest is not None and manifest.get("status") != "ready":
        return 0
    try:
        count = _chroma_client().get_collection(name).count()
    except ValueError:
        return 0
    if manifest is not None and count != manifest.get("chunk_count"):
        return 0
    return count


def _reset_collection_data(name: str) -> None:
    """Recreate collection data while preserving any recovery manifest."""
    client = _chroma_client()
    try:
        client.delete_collection(name)
    except ValueError:
        pass
    get_collection(name)


def reset_collection(name: str) -> None:
    """Discard a collection and its durable readiness manifest."""
    _reset_collection_data(name)
    workflow_state.clear_index_manifest(name)


def _index_chunks(chunks: list[DocChunk], collection_name: str) -> int:
    if not chunks:
        return 0
    unique = {(c.source, c.page, c.text): c for c in chunks}
    chunks = list(unique.values())
    col = get_collection(collection_name)
    batch = 100
    for i in range(0, len(chunks), batch):
        part = chunks[i : i + batch]
        ids = [
            f"{c.source}:{c.page or 0}:{hashlib.sha256(c.text.encode()).hexdigest()[:16]}"
            for c in part
        ]
        col.upsert(
            ids=ids,
            documents=[c.text for c in part],
            metadatas=[
                {"source": c.source, "page": c.page if c.page is not None else -1}
                for c in part
            ],
        )
    return len(chunks)


def _prepare_paths(
    paths: list[Path],
    source_names: list[str] | None,
    *,
    strict_extraction: bool = False,
) -> tuple[list[Path], list[DocChunk], list[str]]:
    """Convert paths and produce a complete in-memory chunk batch."""
    if source_names is not None and len(source_names) != len(paths):
        raise ValueError("source_names must match paths length")
    labels = source_names or [path.name for path in paths]
    markdown_paths = [
        convert_to_markdown(path, strict_extraction=strict_extraction)
        for path in paths
    ]
    chunks = [
        chunk
        for md_path, source_name in zip(markdown_paths, labels)
        for chunk in chunk_markdown(md_path, source_name=source_name)
    ]
    if paths and not chunks:
        names = ", ".join(path.name for path in paths)
        raise ExtractionQualityError(
            f"No indexable content was extracted from: {names}"
        )
    return markdown_paths, chunks, labels


def _index_configuration() -> dict[str, Any]:
    """Return configuration that determines collection contents and vectors."""
    return {
        "embedding_model": config.EMBEDDING_MODEL,
        "chunk_size_chars": config.CHUNK_SIZE_CHARS,
        "chunk_overlap_chars": config.CHUNK_OVERLAP_CHARS,
        "distance": "cosine",
        "converter_schema": 1,
    }


def replace_index(
    paths: list[Path],
    collection_name: str,
    source_names: list[str] | None = None,
    *,
    strict_extraction: bool = False,
) -> tuple[int, list[Path]]:
    """Replace an index with durable building/ready recovery semantics.

    Conversion completes before the old collection is touched. Once mutation
    starts, a ``building`` manifest makes a partial collection unusable. A
    failed build is emptied and remains non-ready; calling this function again
    deterministically rebuilds it from the same source hashes.
    """
    markdown_paths, chunks, labels = _prepare_paths(
        paths, source_names, strict_extraction=strict_extraction
    )
    unique_chunks = list({(c.source, c.page, c.text): c for c in chunks}.values())
    sources = [
        workflow_state.file_record(path, label)
        for path, label in zip(paths, labels)
    ]
    identity = {
        "schema_version": workflow_state.STATE_SCHEMA_VERSION,
        "collection": collection_name,
        "sources": sources,
        "configuration": _index_configuration(),
    }
    manifest: dict[str, Any] = {
        **identity,
        "revision": workflow_state.stable_hash(identity),
        "status": "building",
        "expected_chunk_count": len(unique_chunks),
        "chunk_count": None,
        "last_error": None,
    }
    workflow_state.save_index_manifest(collection_name, manifest)
    _reset_collection_data(collection_name)
    try:
        count = _index_chunks(unique_chunks, collection_name)
        actual_count = _chroma_client().get_collection(collection_name).count()
        if count != len(unique_chunks) or actual_count != count:
            raise RuntimeError(
                f"Index count mismatch for {collection_name}: "
                f"expected {len(unique_chunks)}, wrote {count}, found {actual_count}"
            )
    except Exception as exc:
        try:
            _reset_collection_data(collection_name)
        except Exception:
            log.exception("Could not empty failed index %s", collection_name)
        manifest["last_error"] = f"{type(exc).__name__}: {exc}"
        workflow_state.save_index_manifest(collection_name, manifest)
        raise
    manifest.update(status="ready", chunk_count=count, last_error=None)
    workflow_state.save_index_manifest(collection_name, manifest)
    log.info(
        "Replaced %s from %d files (%d chunks, revision %s)",
        collection_name,
        len(paths),
        count,
        manifest["revision"][:12],
    )
    return count, markdown_paths


def index_paths(
    paths: list[Path],
    collection_name: str,
    source_names: list[str] | None = None,
    *,
    strict_extraction: bool = False,
) -> tuple[int, list[Path]]:
    """Convert and index files in one embedding batch.

    ``source_names`` controls the citation label for each matching path. All
    conversion happens before the first database write, so unsupported or
    malformed input cannot leave a partially indexed collection.
    """
    markdown_paths, chunks, _ = _prepare_paths(
        paths, source_names, strict_extraction=strict_extraction
    )
    count = _index_chunks(chunks, collection_name)
    log.info("Indexed %d files into %s (%d chunks)", len(paths), collection_name, count)
    return count, markdown_paths


def index_file(
    path: Path,
    collection_name: str,
    source_name: str | None = None,
    *,
    strict_extraction: bool = False,
) -> int:
    """Convert and index one file."""
    count, _ = index_paths(
        [path],
        collection_name,
        [source_name or path.name],
        strict_extraction=strict_extraction,
    )
    return count


def index_documents(
    source_dir: Path,
    collection_name: str,
    *,
    strict_extraction: bool = False,
) -> int:
    """Recursively index all supported documents in ``source_dir``."""
    paths: list[Path] = []
    source_names: list[str] = []
    for path in sorted(source_dir.rglob("*")):
        if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.is_file():
            paths.append(path)
            source_names.append(path.relative_to(source_dir).as_posix())
    if not paths:
        return 0
    count, _ = index_paths(
        paths,
        collection_name,
        source_names,
        strict_extraction=strict_extraction,
    )
    return count
