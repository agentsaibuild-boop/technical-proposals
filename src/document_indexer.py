"""Document indexer — PDF/DOCX → Markdown → ChromaDB.

Преизползва preprocessor от /home/nikolay-zarov/ai-agent/rag за PDF→MD.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

_RAG_PATH = Path("/home/nikolay-zarov/ai-agent")
if str(_RAG_PATH) not in sys.path:
    sys.path.insert(0, str(_RAG_PATH))


def pdf_to_markdown(pdf_path: Path, output_dir: Path | None = None) -> Path:
    """PDF → структуриран Markdown чрез rag/preprocessor."""
    from rag.preprocessor.processor import process

    result = process(
        pdf_path=str(pdf_path),
        output_dir=str(output_dir) if output_dir else None,
        skip_vision=True,
    )
    return Path(result["markdown_path"])


def docx_to_markdown(docx_path: Path, output_dir: Path | None = None) -> Path:
    """DOCX → Markdown чрез rag/preprocessor/office_extractor."""
    raise NotImplementedError("TODO: интеграция с rag/preprocessor/office_extractor")


def index_documents(source_dir: Path, collection_name: str) -> int:
    """Индексира всички документи от source_dir в ChromaDB колекция.

    Returns:
        брой индексирани чанкове
    """
    raise NotImplementedError("TODO: chunker + ChromaDB upsert")
