from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .config import (
    CHUNK_CHARS,
    CHUNK_NOTE_TOKENS,
    DATA_DIR,
    EXECUTIVE_INPUT_CHARS,
    EXECUTIVE_TOKENS,
    LLM_MODEL,
    MAX_SOURCE_CHARS,
)
from .llm import complete, extract_json
from ocr_app.docx_export import write_docx
from .report import AI_WATERMARK, normalize_summary, write_json, write_markdown, write_pdf
from .store import store, utc_now


CHUNK_SCHEMA = """Верни только JSON без Markdown в формате:
{
  "document_title": "название документа, если видно",
  "overview": "плотное резюме именно этого фрагмента",
  "sections": [
    {"title": "номер и название раздела", "summary": "все существенные положения", "pages": "страницы"}
  ],
  "key_points": ["тезис"],
  "decisions": ["решение"],
  "risks": ["риск или ограничение"],
  "actions": ["действие, исполнитель и срок, если указаны"],
  "facts": ["важный факт, число, процент или дата"]
}
Отражай отдельными sections разделы и подразделы уровня 5, 5.1, 5.2 и т. п.,
а их подпункты 5.2.1, 5.2.2 объединяй в summary родительского подраздела.
Каждый summary делай плотным, не более 3 предложений. В каждом массиве оставляй
не более 12 наиболее значимых элементов. Пустые категории оставляй пустыми
массивами. Не выдумывай сведения."""

EXECUTIVE_SCHEMA = """Верни только JSON без Markdown в формате:
{
  "title": "название документа",
  "executive_summary": "связное общее резюме в 3-8 абзацах"
}
Не добавляй факты, которых нет в обзорах."""


def _chunks(text: str) -> list[str]:
    pages = re.split(r"(?=<!--\s*page\s+\d+\s*-->)", text)
    units: list[str] = []
    for page in pages:
        page = page.strip()
        if not page:
            continue
        while len(page) > CHUNK_CHARS:
            cut = page.rfind("\n\n", 0, CHUNK_CHARS)
            if cut < CHUNK_CHARS // 2:
                cut = CHUNK_CHARS
            units.append(page[:cut].strip())
            page = page[cut:].strip()
        if page:
            units.append(page)
    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}\n\n{unit}".strip()
        if current and len(candidate) > CHUNK_CHARS:
            chunks.append(current)
            current = unit
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or [text]


def _cancelled(ocr_job_id: str) -> bool:
    job = store.get(ocr_job_id)
    return bool(job and job.get("cancel_requested"))


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _items(value: Any) -> list[str]:
    if isinstance(value, list):
        return [item for item in (_text(entry) for entry in value) if item]
    item = _text(value)
    return [item] if item else []


def _page_label(chunk: str, index: int) -> str:
    pages = [int(value) for value in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk)]
    if not pages:
        return f"фрагмент {index}"
    if min(pages) == max(pages):
        return f"стр. {pages[0]}"
    return f"стр. {min(pages)}-{max(pages)}"


def _normalize_chunk_note(
    raw: str,
    chunk: str,
    index: int,
    total: int,
) -> dict[str, Any]:
    page_label = _page_label(chunk, index)
    try:
        data = extract_json(raw)
        parse_error = None
    except (ValueError, json.JSONDecodeError) as exc:
        data = {"overview": raw}
        parse_error = f"{type(exc).__name__}: {exc}"

    overview = _text(
        data.get("overview") or data.get("executive_summary") or data.get("summary")
    )
    sections: list[dict[str, str]] = []
    for number, section in enumerate(data.get("sections") or [], 1):
        if isinstance(section, dict):
            title = _text(section.get("title"))
            summary = _text(section.get("summary") or section.get("content"))
            pages = _text(section.get("pages")) or page_label
        else:
            title = f"Раздел {number}"
            summary = _text(section)
            pages = page_label
        if title or summary:
            sections.append(
                {
                    "title": title or f"Фрагмент {index}",
                    "summary": summary or overview,
                    "pages": pages,
                }
            )
    if not sections:
        sections.append(
            {
                "title": f"Фрагмент {index} из {total}",
                "summary": overview or "Модель не вернула текст заметки.",
                "pages": page_label,
            }
        )

    return {
        "chunk": index,
        "chunks_total": total,
        "pages": page_label,
        "document_title": _text(data.get("document_title") or data.get("title")),
        "overview": overview or sections[0]["summary"],
        "sections": sections,
        "key_points": _items(data.get("key_points")),
        "decisions": _items(data.get("decisions")),
        "risks": _items(data.get("risks")),
        "actions": _items(data.get("actions")),
        "facts": _items(data.get("facts")),
        "parse_error": parse_error,
    }


def _deduplicate(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = _text(item)
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _group_by_chars(items: list[str], limit: int) -> list[list[str]]:
    groups: list[list[str]] = []
    current: list[str] = []
    size = 0
    for item in items:
        if current and size + len(item) > limit:
            groups.append(current)
            current = []
            size = 0
        current.append(item)
        size += len(item)
    if current:
        groups.append(current)
    return groups


def _reduce_overviews(overviews: list[str], ocr_job_id: str) -> list[str]:
    """Reduce only executive overviews; detailed section notes remain untouched."""
    while len("\n\n".join(overviews)) > EXECUTIVE_INPUT_CHARS and len(overviews) > 1:
        reduced: list[str] = []
        for group in _group_by_chars(overviews, EXECUTIVE_INPUT_CHARS):
            if _cancelled(ocr_job_id):
                return []
            reduced.append(
                complete(
                    "Объедини обзоры фрагментов в один связный обзор. Сохрани диапазоны "
                    "страниц, все темы, противоречия и значимые числа:\n\n"
                    + "\n\n---\n\n".join(group),
                    max_tokens=EXECUTIVE_TOKENS,
                )
            )
        overviews = reduced
    return overviews


def _assemble_summary(
    notes: list[dict[str, Any]],
    filename: str,
    title: str,
    executive_summary: str,
) -> dict[str, Any]:
    sections: list[dict[str, str]] = []
    collected: dict[str, list[str]] = {
        "key_points": [],
        "decisions": [],
        "risks": [],
        "actions": [],
        "facts": [],
    }
    for note in notes:
        for section in note["sections"]:
            section_title = _text(section["title"])
            pages = _text(section.get("pages"))
            if pages and pages.casefold() not in section_title.casefold():
                section_title = f"{section_title} ({pages})"
            sections.append(
                {"title": section_title, "summary": _text(section["summary"])}
            )
        for key in collected:
            collected[key].extend(note.get(key) or [])

    data: dict[str, Any] = {
        "title": title,
        "executive_summary": executive_summary,
        "sections": sections,
    }
    for key, values in collected.items():
        data[key] = _deduplicate(values)
    return normalize_summary(data, filename)


def process_summary(ocr_job_id: str) -> None:
    job = store.get(ocr_job_id)
    if not job:
        return
    started = time.perf_counter()
    filename = job["filename"]
    source = DATA_DIR / ocr_job_id / "result.md"
    output_dir = store.directory(ocr_job_id)
    notes_dir = output_dir / "chunks"
    try:
        store.update(
            ocr_job_id,
            status="reading",
            stage="Чтение OCR-результата",
            progress=2,
            error=None,
        )
        if not source.is_file():
            raise FileNotFoundError("OCR Markdown не найден")
        text = source.read_text(encoding="utf-8")
        if not text.strip():
            raise ValueError("В документе нет распознанного текста")
        if len(text) > MAX_SOURCE_CHARS:
            raise ValueError(
                f"Распознанный текст больше лимита {MAX_SOURCE_CHARS} символов"
            )

        chunks = _chunks(text)
        notes_dir.mkdir(parents=True, exist_ok=True)
        for old_note in notes_dir.glob("chunk-*.json"):
            old_note.unlink()
        store.update(
            ocr_job_id,
            status="summarizing",
            stage=f"Анализ фрагментов: 0/{len(chunks)}",
            chunks_total=len(chunks),
            chunks_done=0,
            progress=5,
        )

        notes: list[dict[str, Any]] = []
        for index, chunk in enumerate(chunks, 1):
            if _cancelled(ocr_job_id):
                store.update(ocr_job_id, status="cancelled", stage="Отменено")
                return
            pages = _page_label(chunk, index)
            prompt = (
                f"Это фрагмент {index} из {len(chunks)} документа {filename}, {pages}. "
                "Разбери весь фрагмент. Каждый раздел и подраздел отрази отдельным "
                "элементом sections; подпункты объедини с родительским подразделом. "
                "Сохрани существенные условия, исключения, числа, "
                "проценты, сроки и ответственных.\n\n"
                + CHUNK_SCHEMA
                + "\n\nТЕКСТ ФРАГМЕНТА:\n"
                + chunk
            )
            raw = complete(prompt, max_tokens=CHUNK_NOTE_TOKENS)
            note = _normalize_chunk_note(raw, chunk, index, len(chunks))
            if note["parse_error"]:
                retry_prompt = (
                    f"Предыдущий JSON для фрагмента {index} из {len(chunks)} не "
                    "поместился. Повтори анализ компактнее. Верни завершённый JSON: "
                    "не более 3 предложений на раздел, подпункты объедини с "
                    "родительским разделом, но обязательно охвати весь диапазон "
                    f"{pages}.\n\n"
                    + CHUNK_SCHEMA
                    + "\n\nТЕКСТ ФРАГМЕНТА:\n"
                    + chunk
                )
                retry_raw = complete(retry_prompt, max_tokens=CHUNK_NOTE_TOKENS)
                retry_note = _normalize_chunk_note(
                    retry_raw, chunk, index, len(chunks)
                )
                if not retry_note["parse_error"]:
                    note = retry_note
            notes.append(note)
            (notes_dir / f"chunk-{index:03d}.json").write_text(
                json.dumps(note, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            progress = 5 + round(index / len(chunks) * 68)
            store.update(
                ocr_job_id,
                stage=f"Анализ фрагментов: {index}/{len(chunks)}",
                chunks_done=index,
                progress=progress,
            )

        if _cancelled(ocr_job_id):
            store.update(ocr_job_id, status="cancelled", stage="Отменено")
            return

        store.update(ocr_job_id, stage="Сборка общего обзора", progress=80)
        overviews = [f"{note['pages']}: {note['overview']}" for note in notes]
        overviews = _reduce_overviews(overviews, ocr_job_id)
        if _cancelled(ocr_job_id):
            store.update(ocr_job_id, status="cancelled", stage="Отменено")
            return
        overview_text = "\n\n---\n\n".join(overviews)
        title_hint = next(
            (note["document_title"] for note in notes if note["document_title"]),
            Path(filename).stem,
        )
        final_prompt = (
            f"Составь только название и общее резюме документа {filename}. "
            "Обзоры перечислены в порядке страниц; охвати начало, середину и конец. "
            "Подробные разделы будут добавлены программой отдельно.\n\n"
            + EXECUTIVE_SCHEMA
            + f"\n\nПРЕДПОЛАГАЕМОЕ НАЗВАНИЕ: {title_hint}"
            + "\n\nОБЗОРЫ ФРАГМЕНТОВ:\n"
            + overview_text
        )
        raw_final = complete(final_prompt, max_tokens=EXECUTIVE_TOKENS)
        try:
            final = extract_json(raw_final)
            title = _text(final.get("title")) or title_hint
            executive_summary = _text(final.get("executive_summary")) or overview_text
        except (ValueError, json.JSONDecodeError):
            title = title_hint
            executive_summary = overview_text

        summary = _assemble_summary(
            notes, filename, title, executive_summary
        )
        store.update(
            ocr_job_id,
            status="rendering",
            stage="Формирование PDF",
            progress=92,
        )
        meta = {
            "model": LLM_MODEL.removesuffix(".gguf"),
            "pipeline": "coverage-v2",
            "chunks": len(chunks),
            "source_chars": len(text),
            "sections": len(summary["sections"]),
            "chunk_notes": "chunks/chunk-*.json",
            "coverage": [note["pages"] for note in notes],
        }
        markdown_path = output_dir / "summary.md"
        write_markdown(summary, markdown_path, filename)
        write_json(summary, output_dir / "summary.json", filename, meta)
        write_pdf(summary, output_dir / "summary.pdf", filename)
        write_docx(
            markdown_path.read_text(encoding="utf-8"),
            output_dir / "summary.docx",
            summary["title"],
            watermark=AI_WATERMARK,
        )
        store.update(
            ocr_job_id,
            status="done",
            stage="Обзор документа готов",
            progress=100,
            finished_at=utc_now(),
            processing_seconds=round(time.perf_counter() - started, 1),
            output={
                "pdf": f"/api/jobs/{ocr_job_id}/summary/download/pdf",
                "docx": f"/api/jobs/{ocr_job_id}/summary/download/docx",
                "markdown": f"/api/jobs/{ocr_job_id}/summary/download/markdown",
                "json": f"/api/jobs/{ocr_job_id}/summary/download/json",
            },
        )
    except Exception as exc:
        store.update(
            ocr_job_id,
            status="failed",
            stage="Ошибка подготовки обзора",
            error=f"{type(exc).__name__}: {exc}",
        )
