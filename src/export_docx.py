"""Export DOCX — сглобява всички раздели в един финален документ."""

from __future__ import annotations

from pathlib import Path

from .proposal_writer import WrittenSection


def export_proposal(
    sections: list[WrittenSection],
    output_path: Path,
    title: str = "Техническо предложение",
    metadata: dict | None = None,
) -> Path:
    """Експортира готовите раздели в DOCX.

    Args:
        sections: Готовите раздели в реда на писане
        output_path: Път до изходния .docx файл
        title: Заглавие на документа
        metadata: Допълнителни метаданни (възложител, поръчка №, дата)

    Returns:
        Път до създадения файл
    """
    raise NotImplementedError("TODO: python-docx с кирилица, заглавия H1/H2, footer с източници")
