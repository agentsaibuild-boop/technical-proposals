"""Document indexer — PDF/DOCX/XLSX → Markdown → ChromaDB.

Самостоятелна имплементация (PyMuPDF + python-docx + openpyxl),
без зависимост от външни проекти. Markdown файловете пазят маркери
за страници (`<!-- стр. N -->`), за да могат цитатите да сочат
точна страница.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

PAGE_MARKER_RE = re.compile(r"<!-- стр\. (\d+) -->")

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx"}


@dataclass
class DocChunk:
    text: str
    source: str
    page: int | None
    # Диапазон в markdown файла — заедно с hash-а на текста дава непроменлив
    # идентификатор на доказателството (име+страница не е достатъчно: имена
    # се преименуват, а страници се разместват при нова редакция).
    start: int | None = None
    end: int | None = None


# Предупреждения от последните конвертирания (напр. сканирани PDF-и)
_warnings: list[str] = []


def pop_warnings() -> list[str]:
    """Връща и изчиства натрупаните предупреждения (за показване в UI)."""
    global _warnings
    out, _warnings = _warnings, []
    return out


# ---------------------------------------------------------------------------
# Конвертиране към Markdown
# ---------------------------------------------------------------------------


def pdf_to_markdown(pdf_path: Path, output_dir: Path | None = None) -> Path:
    """PDF → Markdown с маркери за страници (PyMuPDF)."""
    import fitz  # PyMuPDF

    output_dir = output_dir or config.PROCESSED_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{pdf_path.stem}.md"

    parts: list[str] = [f"# {pdf_path.stem}\n"]
    total_pages = 0
    empty_pages = 0
    total_chars = 0
    with fitz.open(pdf_path) as doc:
        for page_num, page in enumerate(doc, start=1):
            total_pages += 1
            text = page.get_text("text").strip()
            if not text:
                empty_pages += 1
                continue
            total_chars += len(text)
            parts.append(f"\n<!-- стр. {page_num} -->\n")
            parts.append(text)

    # Guard срещу сканирани PDF-и: почти няма текстов слой → писане на сляпо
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
    log.info("PDF → MD: %s (%d байта)", out_path.name, out_path.stat().st_size)
    return out_path


def docx_to_markdown(docx_path: Path, output_dir: Path | None = None) -> Path:
    """DOCX → Markdown (параграфи + таблици). DOCX няма страници → без маркери."""
    import docx  # python-docx

    output_dir = output_dir or config.PROCESSED_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{docx_path.stem}.md"

    document = docx.Document(str(docx_path))
    parts: list[str] = [f"# {docx_path.stem}\n"]

    for element in document.element.body:
        tag = element.tag.split("}")[-1]
        if tag == "p":
            para = next(
                (p for p in document.paragraphs if p._element is element), None
            )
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
            table = next((t for t in document.tables if t._element is element), None)
            if table is None:
                continue
            for i, row in enumerate(table.rows):
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                parts.append("| " + " | ".join(cells) + " |")
                if i == 0:
                    parts.append("|" + "---|" * len(cells))
            parts.append("")

    out_path.write_text("\n".join(parts), encoding="utf-8")
    log.info("DOCX → MD: %s (%d байта)", out_path.name, out_path.stat().st_size)
    return out_path


def xlsx_to_markdown(xlsx_path: Path, output_dir: Path | None = None) -> Path:
    """XLSX → Markdown таблици по листове (за линейни графици, КСС)."""
    import openpyxl

    output_dir = output_dir or config.PROCESSED_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{xlsx_path.stem}.md"

    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True, read_only=True)
    parts: list[str] = [f"# {xlsx_path.stem}\n"]

    for sheet in wb.worksheets:
        parts.append(f"\n## Лист: {sheet.title}\n")
        first = True
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in row]
            if not any(cells):
                continue
            parts.append("| " + " | ".join(cells) + " |")
            if first:
                parts.append("|" + "---|" * len(cells))
                first = False

    wb.close()
    out_path.write_text("\n".join(parts), encoding="utf-8")
    log.info("XLSX → MD: %s (%d байта)", out_path.name, out_path.stat().st_size)
    return out_path


def convert_to_markdown(path: Path, output_dir: Path | None = None) -> Path:
    """Диспечер по разширение."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pdf_to_markdown(path, output_dir)
    if ext == ".docx":
        return docx_to_markdown(path, output_dir)
    if ext == ".xlsx":
        return xlsx_to_markdown(path, output_dir)
    raise ValueError(f"Неподдържан формат: {path.name}")


# ---------------------------------------------------------------------------
# Чанкиране
# ---------------------------------------------------------------------------


def _split_text(text: str, size: int, overlap: int) -> list[tuple[str, int, int]]:
    """Разделя текст на чанкове, като предпочита граници на параграфи.

    Returns:
        [(чанк, начало, край)] — отместванията са в ПОДАДЕНИЯ текст, за да
        може всеки чанк да се адресира като (файл, hash, диапазон), а не
        само по име и страница.
    """
    lead = len(text) - len(text.lstrip())
    body = text.strip()
    if not body:
        return []
    if len(body) <= size:
        return [(body, lead, lead + len(body))]

    chunks: list[tuple[str, int, int]] = []
    start = 0
    while start < len(body):
        end = min(start + size, len(body))
        if end < len(body):
            # търси граница на параграф или изречение назад
            window = body[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "))
            if cut > size // 2:
                end = start + cut + 1
        raw = body[start:end]
        pad = len(raw) - len(raw.lstrip())
        tail = len(raw) - len(raw.rstrip())
        chunk = raw.strip()
        if chunk:
            chunks.append((chunk, lead + start + pad, lead + end - tail))
        if end >= len(body):
            break
        start = max(end - overlap, start + 1)
    return chunks


def chunk_markdown(md_path: Path, source_name: str | None = None) -> list[DocChunk]:
    """Markdown → чанкове с метаданни (източник, страница, диапазон)."""
    source = source_name or md_path.stem
    text = md_path.read_text(encoding="utf-8")

    chunks: list[DocChunk] = []
    page: int | None = None
    pos = 0

    def emit(piece: str, base: int, page_no: int | None) -> None:
        for part, start, end in _split_text(
            piece, config.CHUNK_SIZE_CHARS, config.CHUNK_OVERLAP_CHARS
        ):
            chunks.append(
                DocChunk(text=part, source=source, page=page_no,
                         start=base + start, end=base + end)
            )

    # текст преди първия маркер → page=None
    for match in PAGE_MARKER_RE.finditer(text):
        emit(text[pos : match.start()], pos, page)
        page = int(match.group(1))
        pos = match.end()
    emit(text[pos:], pos, page)
    return chunks


# ---------------------------------------------------------------------------
# ChromaDB
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _chroma_client():
    import chromadb

    config.CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(config.CHROMA_DIR))


def _split_windows(text: str, size: int) -> list[str]:
    """Разделя текст на прозорци с фиксирана дължина (за вграждане)."""
    text = text.strip()
    if not text:
        return [""]
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


class WindowedEmbeddingFunction:
    """Вгражда дълъг чанк на прозорци и усреднява векторите.

    `paraphrase-multilingual-mpnet-base-v2` приема 128 word-piece токена
    (~350 символа кирилица). Чанкът е 1500 символа — подаден директно, той
    се отрязва МЪЛЧАЛИВО и ~75% от текста е невидим за търсенето, докато
    пълният текст пак стига до писаря. Тук чанкът се кодира на прозорци и
    векторите се усредняват: цялото съдържание участва в търсенето, без да
    се променя нито размерът на чанка, нито съхраненият текст.

    Заявките са къси и минават през един прозорец — поведението им е
    непроменено.
    """

    def __init__(self, base, window: int):
        self._base = base
        self._window = window

    # Chroma сериализира името на функцията в конфигурацията на колекцията
    @staticmethod
    def name() -> str:
        return "windowed_sentence_transformer"

    def __call__(self, input):  # noqa: A002 — името е част от Chroma протокола
        texts = list(input)
        windows: list[str] = []
        spans: list[tuple[int, int]] = []
        for text in texts:
            parts = _split_windows(text, self._window)
            spans.append((len(windows), len(windows) + len(parts)))
            windows.extend(parts)

        vectors = self._base(windows)

        pooled = []
        for start, end in spans:
            group = [list(map(float, v)) for v in vectors[start:end]]
            if len(group) == 1:
                mean = group[0]
            else:
                dim = len(group[0])
                mean = [sum(v[i] for v in group) / len(group) for i in range(dim)]
            norm = math.sqrt(sum(x * x for x in mean)) or 1.0
            pooled.append([x / norm for x in mean])
        return pooled


@lru_cache(maxsize=1)
def _embedding_fn():
    from chromadb.utils.embedding_functions import (
        SentenceTransformerEmbeddingFunction,
    )

    base = SentenceTransformerEmbeddingFunction(model_name=config.EMBEDDING_MODEL)
    try:
        limit = base.models[config.EMBEDDING_MODEL].max_seq_length
        log.info("Embedding модел %s: max_seq_length=%s, прозорец=%d символа",
                 config.EMBEDDING_MODEL, limit, config.EMBED_WINDOW_CHARS)
    except Exception:  # различни версии на chromadb крият модела различно
        pass
    return WindowedEmbeddingFunction(base, config.EMBED_WINDOW_CHARS)


def get_collection(name: str):
    return _chroma_client().get_or_create_collection(
        name=name,
        embedding_function=_embedding_fn(),
        metadata={
            "hnsw:space": "cosine",
            "embedding_version": config.EMBEDDING_VERSION,
        },
    )


def stale_collections() -> list[str]:
    """Колекции, индексирани с по-стара схема на вграждане.

    Векторите им са несравними с новите — трябва преиндексиране, иначе
    търсенето мълчаливо връща слаби резултати.
    """
    stale: list[str] = []
    for name in (
        config.COLLECTION_OFFERS,
        config.COLLECTION_REGULATIONS,
        config.COLLECTION_TENDER,
        config.COLLECTION_SCHEDULE,
    ):
        try:
            col = _chroma_client().get_collection(name)
        except Exception:
            continue  # няма такава колекция — няма какво да е остаряло
        try:
            if col.count() == 0:
                continue
            version = (col.metadata or {}).get("embedding_version")
        except Exception:
            continue
        if version != config.EMBEDDING_VERSION:
            stale.append(name)
    return stale


def collection_count(name: str) -> int:
    """Брой чанкове в колекция БЕЗ да зарежда embedding модела (за статус)."""
    try:
        return _chroma_client().get_collection(name).count()
    except Exception:
        return 0


def _invalidate_lexical_cache() -> None:
    """Лексикалният индекс на retriever-а е в паметта — при промяна пада.

    Импортът е вътре във функцията: rag_retriever зависи от този модул,
    обратната зависимост на ниво модул би затворила цикъл.
    """
    try:
        from . import rag_retriever

        rag_retriever.clear_cache()
    except Exception:  # pragma: no cover — не спира индексирането
        pass


def reset_collection(name: str) -> None:
    """Изтрива и създава наново колекция (за текуща тръжна док./график)."""
    client = _chroma_client()
    try:
        client.delete_collection(name)
    except Exception:
        pass
    get_collection(name)
    _invalidate_lexical_cache()


def _index_chunks(chunks: list[DocChunk], collection_name: str) -> int:
    if not chunks:
        return 0
    col = get_collection(collection_name)
    batch = 100
    for i in range(0, len(chunks), batch):
        part = chunks[i : i + batch]
        ids = [
            f"{c.source}:{c.page or 0}:{hashlib.md5(c.text.encode()).hexdigest()[:12]}"
            for c in part
        ]
        col.upsert(
            ids=ids,
            documents=[c.text for c in part],
            metadatas=[
                {
                    "source": c.source,
                    "page": c.page if c.page is not None else -1,
                    "start": c.start if c.start is not None else -1,
                    "end": c.end if c.end is not None else -1,
                }
                for c in part
            ],
        )
    _invalidate_lexical_cache()
    return len(chunks)


def index_file(path: Path, collection_name: str) -> int:
    """Конвертира и индексира един файл. Връща брой чанкове."""
    md_path = convert_to_markdown(path)
    chunks = chunk_markdown(md_path, source_name=path.name)
    n = _index_chunks(chunks, collection_name)
    log.info("Индексиран %s → %s (%d чанка)", path.name, collection_name, n)
    return n


def index_documents(source_dir: Path, collection_name: str) -> int:
    """Индексира рекурсивно всички поддържани документи от source_dir.

    Returns:
        брой индексирани чанкове
    """
    total = 0
    for path in sorted(source_dir.rglob("*")):
        if path.suffix.lower() in SUPPORTED_EXTENSIONS and path.is_file():
            try:
                total += index_file(path, collection_name)
            except Exception as exc:  # един счупен файл не спира индекса
                log.warning("Пропуснат %s: %s", path.name, exc)
    return total
