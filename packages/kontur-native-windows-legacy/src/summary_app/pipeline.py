from __future__ import annotations

import re
import time
from pathlib import Path

from .config import CHUNK_CHARS, DATA_DIR, FINAL_NOTES_CHARS, LLM_MODEL, MAX_SOURCE_CHARS
from .llm import complete, extract_json
from .report import normalize_summary, write_json, write_markdown, write_pdf
from .store import store, utc_now


FINAL_SCHEMA = """Верни только JSON без Markdown в формате:
{
  "title": "название документа",
  "executive_summary": "связное резюме в 2-5 абзацах",
  "key_points": ["тезис"],
  "sections": [{"title": "раздел", "summary": "содержание"}],
  "decisions": ["решение"],
  "risks": ["риск или ограничение"],
  "actions": ["действие, исполнитель и срок, если указаны"],
  "facts": ["важный факт, число или дата"]
}
Пустые категории оставляй пустыми массивами. Не выдумывай факты."""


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


def _condense(notes: list[str], ocr_job_id: str) -> list[str]:
    while sum(len(note) for note in notes) > FINAL_NOTES_CHARS and len(notes) > 1:
        reduced: list[str] = []
        for index in range(0, len(notes), 5):
            if _cancelled(ocr_job_id):
                return []
            group = "\n\n---\n\n".join(notes[index : index + 5])
            reduced.append(
                complete(
                    "Сожми промежуточные заметки, сохрани все важные факты, числа, решения, риски и действия:\n\n" + group,
                    max_tokens=700,
                )
            )
        notes = reduced
    return notes


def process_summary(ocr_job_id: str) -> None:
    job = store.get(ocr_job_id)
    if not job:
        return
    started = time.perf_counter()
    filename = job["filename"]
    source = DATA_DIR / ocr_job_id / "result.md"
    output_dir = store.directory(ocr_job_id)
    try:
        store.update(ocr_job_id, status="reading", stage="Чтение OCR-результата", progress=2, error=None)
        if not source.is_file():
            raise FileNotFoundError("OCR Markdown не найден")
        text = source.read_text(encoding="utf-8")
        if not text.strip():
            raise ValueError("В документе нет распознанного текста")
        if len(text) > MAX_SOURCE_CHARS:
            raise ValueError(f"Распознанный текст больше лимита {MAX_SOURCE_CHARS} символов")
        chunks = _chunks(text)
        store.update(ocr_job_id, status="summarizing", stage=f"Анализ фрагментов: 0/{len(chunks)}", chunks_total=len(chunks), chunks_done=0, progress=5)
        notes: list[str] = []
        for index, chunk in enumerate(chunks, 1):
            if _cancelled(ocr_job_id):
                store.update(ocr_job_id, status="cancelled", stage="Отменено")
                return
            prompt = (
                f"Это фрагмент {index} из {len(chunks)} документа {filename}. "
                "Составь плотные фактологические заметки: тема, тезисы, факты и цифры, "
                "решения, риски, действия. Указывай номера страниц из маркеров, если они есть.\n\n"
                + chunk
            )
            notes.append(complete(prompt, max_tokens=800))
            progress = 5 + round(index / len(chunks) * 68)
            store.update(ocr_job_id, stage=f"Анализ фрагментов: {index}/{len(chunks)}", chunks_done=index, progress=progress)
        notes = _condense(notes, ocr_job_id)
        if _cancelled(ocr_job_id):
            store.update(ocr_job_id, status="cancelled", stage="Отменено")
            return
        store.update(ocr_job_id, stage="Сборка итогового саммари", progress=82)
        final_prompt = (
            f"Собери итоговое саммари документа {filename} по заметкам ниже. "
            "Устрани повторы, сохрани противоречия и не теряй значимые числа.\n\n"
            + FINAL_SCHEMA
            + "\n\nЗАМЕТКИ:\n"
            + "\n\n---\n\n".join(notes)
        )
        raw = complete(final_prompt, max_tokens=1800)
        summary = normalize_summary(extract_json(raw), filename)
        store.update(ocr_job_id, status="rendering", stage="Формирование PDF", progress=92)
        meta = {"model": LLM_MODEL.removesuffix(".gguf"), "chunks": len(chunks), "source_chars": len(text)}
        write_markdown(summary, output_dir / "summary.md", filename)
        write_json(summary, output_dir / "summary.json", filename, meta)
        write_pdf(summary, output_dir / "summary.pdf", filename)
        store.update(
            ocr_job_id,
            status="done",
            stage="Саммари готово",
            progress=100,
            finished_at=utc_now(),
            processing_seconds=round(time.perf_counter() - started, 1),
            output={
                "pdf": f"/api/jobs/{ocr_job_id}/summary/download/pdf",
                "markdown": f"/api/jobs/{ocr_job_id}/summary/download/markdown",
                "json": f"/api/jobs/{ocr_job_id}/summary/download/json",
            },
        )
    except Exception as exc:
        store.update(ocr_job_id, status="failed", stage="Ошибка саммари", error=f"{type(exc).__name__}: {exc}")
