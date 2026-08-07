from __future__ import annotations

import html
import json
import re
import zipfile
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import fitz


SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".xlsx",
    ".pptx",
    ".odt",
    ".rtf",
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".html",
    ".htm",
    ".log",
    ".eml",
}

MAX_ARCHIVE_MEMBER_BYTES = 64 * 1024 * 1024


def supported_formats_label() -> str:
    return "PDF, DOCX, XLSX, PPTX, ODT, RTF, TXT, MD, CSV, JSON, HTML, XML, LOG, EML"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "cp1251", "cp866"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _member(archive: zipfile.ZipFile, name: str) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
        raise ValueError(f"Слишком большой внутренний файл: {name}")
    return archive.read(info)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_paragraphs(data: bytes, paragraph_tags: set[str], text_tags: set[str]) -> str:
    root = ElementTree.fromstring(data)
    paragraphs: list[str] = []
    for element in root.iter():
        if _local_name(element.tag) not in paragraph_tags:
            continue
        pieces = [node.text or "" for node in element.iter() if _local_name(node.tag) in text_tags]
        value = "".join(pieces).strip()
        if value:
            paragraphs.append(value)
    return "\n".join(paragraphs)


def _pdf(path: Path) -> str:
    pages: list[str] = []
    with fitz.open(path) as document:
        if document.needs_pass:
            raise ValueError("PDF защищён паролем")
        for number, page in enumerate(document, 1):
            value = page.get_text("text").strip()
            if value:
                pages.append(f"<!-- page {number} -->\n{value}")
    if not pages:
        raise ValueError("В PDF нет текстового слоя. Загрузите его в режим OCR PDF")
    return "\n\n".join(pages)


def _docx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return _xml_paragraphs(_member(archive, "word/document.xml"), {"p"}, {"t"})


def _pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        slides = sorted(
            (name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
            key=lambda name: int(re.search(r"\d+", Path(name).stem).group()),
        )
        result = []
        for index, name in enumerate(slides, 1):
            text = _xml_paragraphs(_member(archive, name), {"p"}, {"t"})
            if text:
                result.append(f"<!-- slide {index} -->\n{text}")
        return "\n\n".join(result)


def _xlsx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(_member(archive, "xl/sharedStrings.xml"))
            for item in root.iter():
                if _local_name(item.tag) == "si":
                    shared.append("".join(node.text or "" for node in item.iter() if _local_name(node.tag) == "t"))
        sheets = sorted(name for name in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
        output: list[str] = []
        for sheet_index, name in enumerate(sheets, 1):
            root = ElementTree.fromstring(_member(archive, name))
            rows: list[str] = []
            for row in root.iter():
                if _local_name(row.tag) != "row":
                    continue
                values: list[str] = []
                for cell in row:
                    if _local_name(cell.tag) != "c":
                        continue
                    cell_type = cell.attrib.get("t")
                    value_node = next((node for node in cell.iter() if _local_name(node.tag) in {"v", "t"}), None)
                    value = value_node.text if value_node is not None and value_node.text else ""
                    if cell_type == "s" and value.isdigit() and int(value) < len(shared):
                        value = shared[int(value)]
                    values.append(value)
                if any(values):
                    rows.append("\t".join(values))
            if rows:
                output.append(f"<!-- sheet {sheet_index} -->\n" + "\n".join(rows))
        return "\n\n".join(output)


def _odt(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return _xml_paragraphs(_member(archive, "content.xml"), {"p", "h"}, {"p", "h", "span", "a"})


def _rtf(path: Path) -> str:
    source = path.read_bytes().decode("latin-1", errors="replace")
    source = re.sub(
        r"\\u(-?\d+)\??",
        lambda match: chr(int(match.group(1)) % 65536),
        source,
    )
    source = re.sub(
        r"\\'([0-9a-fA-F]{2})",
        lambda match: bytes.fromhex(match.group(1)).decode("cp1251", errors="replace"),
        source,
    )
    source = re.sub(r"\\(par|line)\b", "\n", source)
    source = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", source)
    source = source.replace("\\{", "{").replace("\\}", "}").replace("\\\\", "\\")
    return source.replace("{", "").replace("}", "")


class _TextHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


def _markup(path: Path) -> str:
    parser = _TextHTMLParser()
    parser.feed(_decode(path.read_bytes()))
    return "\n".join(html.unescape(part) for part in parser.parts)


def _eml(path: Path) -> str:
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    parts = [f"Тема: {message.get('subject', '')}", f"От: {message.get('from', '')}", f"Кому: {message.get('to', '')}"]
    bodies: list[str] = []
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_type() == "text/plain" and part.get_content_disposition() != "attachment":
            try:
                bodies.append(part.get_content())
            except Exception:
                payload = part.get_payload(decode=True) or b""
                bodies.append(_decode(payload))
    return "\n".join(parts + bodies)


def extract_document_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Формат {suffix or 'без расширения'} не поддерживается")
    try:
        if suffix == ".pdf":
            text = _pdf(path)
        elif suffix == ".docx":
            text = _docx(path)
        elif suffix == ".pptx":
            text = _pptx(path)
        elif suffix == ".xlsx":
            text = _xlsx(path)
        elif suffix == ".odt":
            text = _odt(path)
        elif suffix == ".rtf":
            text = _rtf(path)
        elif suffix in {".html", ".htm"}:
            text = _markup(path)
        elif suffix == ".eml":
            text = _eml(path)
        elif suffix == ".json":
            raw = _decode(path.read_bytes())
            text = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
        else:
            text = _decode(path.read_bytes())
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError, json.JSONDecodeError) as exc:
        raise ValueError(f"Не удалось прочитать {suffix.upper().lstrip('.')} документ") from exc
    cleaned = _clean(text)
    if not cleaned:
        raise ValueError("В документе не найден текст")
    return cleaned
