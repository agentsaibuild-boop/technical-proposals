"""Offline integration tests for supported document converters."""

from pathlib import Path

import docx
import openpyxl
import pymupdf

from src.document_indexer import (
    chunk_markdown,
    docx_to_markdown,
    pdf_to_markdown,
    xlsx_to_markdown,
)


def test_pdf_conversion_preserves_real_page_numbers(tmp_path):
    source = tmp_path / "scope.pdf"
    document = pymupdf.open()
    for text in ("First page scope", "Second page schedule"):
        page = document.new_page()
        page.insert_text((72, 72), text)
    document.save(source)
    document.close()

    markdown = pdf_to_markdown(source, tmp_path / "processed")
    chunks = chunk_markdown(markdown, source_name=source.name)
    assert [(chunk.text, chunk.page) for chunk in chunks] == [
        ("First page scope", 1),
        ("Second page schedule", 2),
    ]


def test_docx_conversion_preserves_body_order_and_escapes_tables(tmp_path):
    source = tmp_path / "method.docx"
    document = docx.Document()
    document.add_heading("Method", level=1)
    document.add_paragraph("Introductory paragraph")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Task"
    table.cell(0, 1).text = "Value"
    table.cell(1, 0).text = "A | B"
    table.cell(1, 1).text = "10"
    document.add_paragraph("Closing paragraph")
    document.save(source)

    text = docx_to_markdown(source, tmp_path / "processed").read_text(encoding="utf-8")
    assert text.index("## Method") < text.index("Introductory paragraph")
    assert text.index("Introductory paragraph") < text.index("A \\| B")
    assert text.index("A \\| B") < text.index("Closing paragraph")


def test_xlsx_conversion_skips_empty_rows_and_escapes_cells(tmp_path):
    source = tmp_path / "schedule.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Works"
    sheet.append(["Task", "Days"])
    sheet.append([None, None])
    sheet.append(["Paving | marking", 12])
    workbook.save(source)
    workbook.close()

    text = xlsx_to_markdown(source, tmp_path / "processed").read_text(encoding="utf-8")
    assert "## Sheet: Works" in text
    assert "Paving \\| marking" in text
    assert "| Paving \\| marking | 12 |" in text
