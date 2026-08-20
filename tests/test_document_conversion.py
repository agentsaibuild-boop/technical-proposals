"""Offline integration tests for supported document converters."""

import docx
import openpyxl
import pymupdf
import pytest

from src.document_indexer import (
    ExtractionQualityError,
    chunk_markdown,
    docx_to_markdown,
    pdf_to_markdown,
    pop_warnings,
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


def test_pdf_conversion_rejects_document_without_extractable_text(tmp_path):
    source = tmp_path / "scanned.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(source)
    document.close()

    with pytest.raises(ExtractionQualityError, match="no extractable text"):
        pdf_to_markdown(source, tmp_path / "processed")

    assert not list((tmp_path / "processed").glob("*.md"))


def test_strict_pdf_conversion_rejects_mostly_empty_document(tmp_path):
    source = tmp_path / "partial-scan.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Only a small extracted fragment")
    document.new_page()
    document.new_page()
    document.save(source)
    document.close()

    pop_warnings()
    with pytest.raises(ExtractionQualityError, match="critically incomplete"):
        pdf_to_markdown(source, tmp_path / "strict", strict_extraction=True)
    assert pop_warnings()
    assert not list((tmp_path / "strict").glob("*.md"))


def test_noncritical_pdf_conversion_warns_but_keeps_partial_text(tmp_path):
    source = tmp_path / "archive-scan.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Small fragment")
    document.new_page()
    document.new_page()
    document.save(source)
    document.close()

    pop_warnings()
    result = pdf_to_markdown(source, tmp_path / "permissive")

    assert result.exists()
    assert "Small fragment" in result.read_text(encoding="utf-8")
    assert pop_warnings()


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


def test_xlsx_conversion_rejects_formulas_without_cached_values(tmp_path):
    source = tmp_path / "schedule-with-formula.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Costs"
    sheet.append(["Quantity", "Rate", "Total"])
    sheet.append([2, 5, "=A2*B2"])
    workbook.save(source)
    workbook.close()

    with pytest.raises(ExtractionQualityError, match=r"Costs!C2"):
        xlsx_to_markdown(source, tmp_path / "processed")

    assert not list((tmp_path / "processed").glob("*.md"))
