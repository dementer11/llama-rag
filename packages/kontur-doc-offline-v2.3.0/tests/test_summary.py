from __future__ import annotations

import json
import zipfile
from pathlib import Path

from pypdf import PdfReader

from summary_app import report
from ocr_app.docx_export import write_docx
from summary_app.pipeline import (
    _assemble_summary,
    _chunks,
    _normalize_chunk_note,
    _page_label,
)


def sample_summary() -> dict:
    return {
        "title": "Отчёт по проекту «Север»",
        "executive_summary": (
            "Документ описывает ход закрытого проекта и достигнутые результаты. "
            "Основное решение — перенести обработку документов во внутренний контур."
        ),
        "key_points": [
            "OCR и языковая модель работают без внешних API.",
            "На каждый вычислительный сервис выделена отдельная Tesla T4.",
        ],
        "sections": [
            {"title": "Архитектура", "summary": "Сервисы обмениваются только идентификатором задания через локальную сеть Docker."},
            {"title": "Эксплуатация", "summary": "Результаты сохраняются в PDF, Markdown и JSON."},
        ],
        "decisions": ["Использовать две видеокарты и единый веб-интерфейс."],
        "risks": ["На Windows 10 требуется исправно работающий WSL2 и свежий драйвер NVIDIA."],
        "actions": ["Проверить комплект на целевой машине до передачи в закрытый контур."],
        "facts": ["OCR: GPU 0; саммари: GPU 1; внешних API: 0."],
    }


def test_report_pdf_markdown_and_json(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(report, "FONT_PATH", Path(r"C:\Windows\Fonts\arial.ttf"))
    monkeypatch.setattr(report, "BOLD_FONT_PATH", Path(r"C:\Windows\Fonts\arialbd.ttf"))
    summary = sample_summary()
    pdf = tmp_path / "summary.pdf"
    markdown = tmp_path / "summary.md"
    structured = tmp_path / "summary.json"
    report.write_pdf(summary, pdf, "source.pdf")
    report.write_markdown(summary, markdown, "source.pdf")
    report.write_json(summary, structured, "source.pdf", {"model": "test"})
    assert pdf.read_bytes().startswith(b"%PDF")
    extracted = "\n".join(page.extract_text() or "" for page in PdfReader(pdf).pages)
    assert "Отчёт по проекту" in extracted
    assert "Ключевые тезисы" in extracted
    # The visual warning is deliberately rasterized: it must not pollute text
    # selection, copying or downstream extraction from the overview PDF.
    assert "АНАЛИТИЧЕСКИЙ ОБЗОР" not in extracted
    assert "ТРЕБУЕТ ПРОВЕРКИ" not in extracted
    assert "Tesla T4" in markdown.read_text(encoding="utf-8")
    assert json.loads(structured.read_text(encoding="utf-8"))["summary"]["title"] == summary["title"]


def test_summary_docx_contains_background_ai_warning(tmp_path: Path):
    target = tmp_path / "overview.docx"
    warning = "АНАЛИТИЧЕСКИЙ ОБЗОР • ТРЕБУЕТ ПРОВЕРКИ ПО ИСХОДНОМУ ДОКУМЕНТУ"
    write_docx("# Обзор\n\nТекст документа", target, "Обзор", watermark=warning)
    with zipfile.ZipFile(target) as archive:
        header = archive.read("word/header1.xml").decode("utf-8")
        document = archive.read("word/document.xml").decode("utf-8")
        relationships = archive.read("word/_rels/document.xml.rels").decode("utf-8")
    assert warning in header
    assert "KonturDocWatermark" in header
    assert 'opacity="0.055"' in header
    assert 'w:headerReference w:type="default" r:id="rId2"' in document
    assert 'Target="header1.xml"' in relationships


def test_chunker_keeps_all_text():
    source = "\n\n".join(f"<!-- page {page} -->\n" + (f"страница-{page} " * 1500) for page in range(1, 4))
    chunks = _chunks(source)
    assert len(chunks) >= 3
    rebuilt = "\n\n".join(chunks)
    for page in range(1, 4):
        assert f"страница-{page}" in rebuilt


def test_structured_notes_preserve_late_document_sections():
    first = _normalize_chunk_note(
        json.dumps(
            {
                "document_title": "Положение о премировании",
                "overview": "Общие положения и размер фонда.",
                "sections": [
                    {
                        "title": "5.2 Размер фонда",
                        "summary": "Фонд составляет до 40 процентов.",
                        "pages": "стр. 1-6",
                    }
                ],
                "facts": ["Фонд: до 40 процентов"],
            },
            ensure_ascii=False,
        ),
        "<!-- page 1 -->\nначало\n<!-- page 6 -->\nфонд",
        1,
        2,
    )
    last = _normalize_chunk_note(
        json.dumps(
            {
                "overview": "Ограничения, разовые выплаты и приложения.",
                "sections": [
                    {
                        "title": "5.7 Ограничение премии",
                        "summary": "Перечислены основания снижения и неначисления.",
                        "pages": "стр. 11-15",
                    },
                    {
                        "title": "Приложение В",
                        "summary": "Форма акта о невыполнении норм выработки.",
                        "pages": "стр. 17",
                    },
                ],
                "facts": ["Снижение не менее чем на 50 процентов"],
            },
            ensure_ascii=False,
        ),
        "<!-- page 11 -->\nограничения\n<!-- page 17 -->\nприложение",
        2,
        2,
    )

    summary = _assemble_summary(
        [first, last],
        "source.pdf",
        "Положение о премировании",
        "Документ описывает все виды и ограничения премирования.",
    )

    titles = [section["title"] for section in summary["sections"]]
    assert any("5.2" in title for title in titles)
    assert any("5.7" in title for title in titles)
    assert any("Приложение В" in title for title in titles)
    assert "Снижение не менее чем на 50 процентов" in summary["facts"]
    assert _page_label("<!-- page 16 -->\nA\n<!-- page 17 -->\nB", 4) == "стр. 16-17"


def test_invalid_chunk_json_falls_back_without_losing_coverage():
    note = _normalize_chunk_note(
        "Оборванный ответ модели без JSON",
        "<!-- page 21 -->\nтекст последней страницы",
        8,
        8,
    )
    assert note["parse_error"]
    assert note["pages"] == "стр. 21"
    assert note["sections"][0]["summary"] == "Оборванный ответ модели без JSON"
