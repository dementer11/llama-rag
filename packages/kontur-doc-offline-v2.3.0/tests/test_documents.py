from __future__ import annotations

import zipfile
from pathlib import Path

import fitz

from ocr_app.document_text import extract_document_text
from ocr_app.docx_export import write_docx


def test_docx_export_and_text_extraction(tmp_path: Path) -> None:
    path = tmp_path / "document.docx"
    write_docx(
        "<!-- page 1 -->\n# Заголовок\nТекст первой страницы\n\n<!-- page 2 -->\nВторая страница",
        path,
        "Результат OCR",
    )
    assert zipfile.is_zipfile(path)
    text = extract_document_text(path)
    assert "Результат OCR" in text
    assert "Текст первой страницы" in text
    assert "Вторая страница" in text


def test_pdf_and_plain_text_extraction(tmp_path: Path) -> None:
    pdf = tmp_path / "source.pdf"
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "Standalone summary source")
        document.save(pdf)
    assert "Standalone summary source" in extract_document_text(pdf)

    text = tmp_path / "notes.txt"
    text.write_bytes("Краткие заметки для саммари".encode("cp1251"))
    assert extract_document_text(text) == "Краткие заметки для саммари"
