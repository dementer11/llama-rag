from __future__ import annotations

import os

os.environ["OCR_ENGINE"] = "mock"

from ocr_app.engine import _plain_text, parse_unlimited_output


def test_unlimited_markers_are_scaled_and_removed_from_markdown():
    raw = (
        "<|ref|>title<|/ref|><|det|>[100, 200, 900, 300]<|/det|>"
        "# Привет\n\n"
        "<|det|>text [[100, 350, 900, 800]]<|/det|>Основной текст"
    )
    result = parse_unlimited_output(raw, width=999, height=1998)
    assert result.blocks[0]["label"] == "doc_title"
    assert result.blocks[0]["bbox"] == [100.0, 400.0, 900.0, 600.0]
    assert result.blocks[1]["text"] == "Основной текст"
    assert "<|det|>" not in result.markdown


def test_plain_text_removes_markdown_and_html():
    assert _plain_text("## **Текст** <b>OCR</b>") == "Текст OCR"
