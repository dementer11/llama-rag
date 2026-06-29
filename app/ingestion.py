from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from docx import Document
from pptx import Presentation
from pypdf import PdfReader


SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt", ".md"}


def normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(path: Path) -> list[dict[str, str | int]]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_pdf(path)
    if suffix == ".docx":
        return extract_docx(path)
    if suffix == ".pptx":
        return extract_pptx(path)
    if suffix in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8", errors="ignore")
        return [{"section": 1, "text": normalize_text(text)}]
    raise ValueError(f"Unsupported file type: {suffix}")


def extract_pdf(path: Path) -> list[dict[str, str | int]]:
    reader = PdfReader(str(path))
    pages: list[dict[str, str | int]] = []
    for index, page in enumerate(reader.pages, start=1):
        text = normalize_text(page.extract_text() or "")
        if text:
            pages.append({"page": index, "text": text})
    return pages


def extract_docx(path: Path) -> list[dict[str, str | int]]:
    doc = Document(str(path))
    blocks: list[str] = []
    for paragraph in doc.paragraphs:
        if paragraph.text.strip():
            blocks.append(paragraph.text.strip())
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                blocks.append(" | ".join(cells))
    text = normalize_text("\n\n".join(blocks))
    return [{"section": 1, "text": text}] if text else []


def extract_pptx(path: Path) -> list[dict[str, str | int]]:
    deck = Presentation(str(path))
    slides: list[dict[str, str | int]] = []
    for index, slide in enumerate(deck.slides, start=1):
        texts: list[str] = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                texts.append(shape.text.strip())
        text = normalize_text("\n".join(texts))
        if text:
            slides.append({"slide": index, "text": text})
    return slides


def chunk_sections(
    sections: Iterable[dict[str, str | int]],
    chunk_chars: int,
    overlap: int,
) -> list[dict[str, object]]:
    chunks: list[dict[str, object]] = []
    for section in sections:
        text = str(section["text"])
        metadata = {key: value for key, value in section.items() if key != "text"}
        for part in chunk_text(text, chunk_chars=chunk_chars, overlap=overlap):
            chunks.append({"text": part, "metadata": metadata})
    return chunks


def chunk_text(text: str, chunk_chars: int, overlap: int) -> list[str]:
    text = normalize_text(text)
    if not text:
        return []
    if chunk_chars <= overlap:
        raise ValueError("chunk_chars must be greater than overlap")

    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for paragraph in paragraphs:
        if len(paragraph) > chunk_chars:
            flush()
            start = 0
            while start < len(paragraph):
                end = min(start + chunk_chars, len(paragraph))
                chunks.append(paragraph[start:end].strip())
                if end == len(paragraph):
                    break
                start = max(0, end - overlap)
            continue

        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= chunk_chars:
            current = candidate
        else:
            flush()
            current = paragraph
    flush()

    if overlap <= 0 or len(chunks) <= 1:
        return chunks

    overlapped: list[str] = [chunks[0]]
    for previous, item in zip(chunks, chunks[1:]):
        prefix = previous[-overlap:].strip()
        overlapped.append(f"{prefix}\n\n{item}".strip() if prefix else item)
    return overlapped

