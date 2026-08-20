"""Convert supported documents to Markdown and index citeable chunks in ChromaDB."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

PAGE_MARKER_RE = re.compile(r"<!-- page: (\d+) -->")

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx"}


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


def pdf_to_markdown(pdf_path: Path, output_dir: Path | None = None) -> Path:
    """Convert a PDF to Markdown with internal page markers."""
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

    # Warn when text extraction indicates a scanned PDF without OCR.
    avg_chars = total_chars / max(total_pages - empty_pages, 1)
    if total_pages and (
        empty_pages > total_pages / 2
        or avg_chars < config.SCANNED_PDF_MIN_CHARS_PER_PAGE
    ):
        _warnings.append(
            f"⚠️ „{pdf_path.name}“: {empty_pages}/{total_pages} празни страници, "
            f"~{avg_chars:.0f} символа/стр. — вероятно е СКАНИРАН PDF без текстов "
            "слой. Индексиран е само наличният текст; за пълно покритие е нужен OCR."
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

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True, read_only=True)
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


def convert_to_markdown(path: Path, output_dir: Path | None = None) -> Path:
    """Dispatch conversion by file extension."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pdf_to_markdown(path, output_dir)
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


def get_collection(name: str):
    return _chroma_client().get_or_create_collection(
        name=name,
        embedding_function=_embedding_fn(),
        metadata={"hnsw:space": "cosine"},
    )


def collection_count(name: str) -> int:
    """Return a collection count without loading the embedding model."""
    try:
        return _chroma_client().get_collection(name).count()
    except ValueError:
        return 0


def reset_collection(name: str) -> None:
    """Recreate a collection and propagate unexpected database errors."""
    client = _chroma_client()
    try:
        client.delete_collection(name)
    except ValueError:
        pass
    get_collection(name)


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


def index_paths(
    paths: list[Path], collection_name: str, source_names: list[str] | None = None
) -> tuple[int, list[Path]]:
    """Convert and index files in one embedding batch.

    ``source_names`` controls the citation label for each matching path. All
    conversion happens before the first database write, so unsupported or
    malformed input cannot leave a partially indexed collection.
    """
    if source_names is not None and len(source_names) != len(paths):
        raise ValueError("source_names must match paths length")
    markdown_paths = [convert_to_markdown(path) for path in paths]
    chunks = [
        chunk
        for path, md_path, source_name in zip(
            paths, markdown_paths, source_names or [path.name for path in paths]
        )
        for chunk in chunk_markdown(md_path, source_name=source_name)
    ]
    count = _index_chunks(chunks, collection_name)
    log.info("Indexed %d files into %s (%d chunks)", len(paths), collection_name, count)
    return count, markdown_paths


def index_file(
    path: Path, collection_name: str, source_name: str | None = None
) -> int:
    """Convert and index one file."""
    count, _ = index_paths([path], collection_name, [source_name or path.name])
    return count


def index_documents(source_dir: Path, collection_name: str) -> int:
    """Recursively index all supported documents in ``source_dir``."""
    paths: list[Path] = []
    source_names: list[str] = []
    for path in sorted(source_dir.rglob("*")):
        if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.is_file():
            paths.append(path)
            source_names.append(path.relative_to(source_dir).as_posix())
    if not paths:
        return 0
    count, _ = index_paths(paths, collection_name, source_names)
    return count
