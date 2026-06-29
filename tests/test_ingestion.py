from docx import Document
from pptx import Presentation

from app.ingestion import chunk_sections, chunk_text, extract_docx, extract_pdf, extract_pptx, normalize_text


def test_normalize_text_collapses_whitespace():
    assert normalize_text("a   b\n\n\nc") == "a b\n\nc"


def test_chunk_text_preserves_content_with_overlap():
    text = "\n\n".join([f"paragraph {index} " + ("x" * 20) for index in range(8)])
    chunks = chunk_text(text, chunk_chars=90, overlap=10)
    joined = "\n".join(chunks)
    assert "paragraph 0" in joined
    assert "paragraph 7" in joined
    assert len(chunks) > 1


def test_chunk_sections_carries_metadata():
    sections = [{"page": 3, "text": "hello world " * 20}]
    chunks = chunk_sections(sections, chunk_chars=80, overlap=10)
    assert chunks
    assert chunks[0]["metadata"]["page"] == 3


def test_extract_docx_reads_paragraphs(tmp_path):
    path = tmp_path / "sample.docx"
    doc = Document()
    doc.add_paragraph("Important Word document text")
    doc.save(path)

    sections = extract_docx(path)

    assert "Important Word document text" in sections[0]["text"]


def test_extract_pptx_reads_slide_text(tmp_path):
    path = tmp_path / "sample.pptx"
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Important PowerPoint slide text"
    deck.save(path)

    sections = extract_pptx(path)

    assert sections[0]["slide"] == 1
    assert "Important PowerPoint slide text" in sections[0]["text"]


def test_extract_pdf_reads_page_text(tmp_path):
    path = tmp_path / "sample.pdf"
    write_minimal_pdf(path, "Important PDF document text")

    sections = extract_pdf(path)

    assert sections[0]["page"] == 1
    assert "Important PDF document text" in sections[0]["text"]


def write_minimal_pdf(path, text):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects.append(b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream")

    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(output))
