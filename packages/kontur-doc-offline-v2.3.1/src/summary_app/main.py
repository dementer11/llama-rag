from __future__ import annotations

import queue
import re
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .config import (
    DATA_DIR,
    LLM_DEVICE,
    LLM_MODEL,
    LLM_PHYSICAL_GPU_INDEX,
    ensure_directories,
)
from .llm import health as llm_health
from .pipeline import process_summary
from .store import store, utc_now


work_queue: queue.Queue[str | None] = queue.Queue()


class SummaryRequest(BaseModel):
    ocr_job_id: str
    filename: str


def worker_loop() -> None:
    while True:
        job_id = work_queue.get()
        try:
            if job_id is None:
                return
            process_summary(job_id)
        finally:
            work_queue.task_done()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_directories()
    store.recover_interrupted()
    worker = threading.Thread(target=worker_loop, name="summary-worker", daemon=True)
    worker.start()
    yield
    work_queue.put(None)


app = FastAPI(title="Контур.DOC — обзор документов", version="2.3.0", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)


def require_job(ocr_job_id: str) -> dict:
    job = store.get(ocr_job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Обзор не найден")
    return job


@app.get("/api/health")
async def health() -> dict:
    llm = llm_health()
    return {
        "status": "ok",
        "model_state": llm["status"],
        "model": LLM_MODEL.removesuffix(".gguf"),
        "device": LLM_DEVICE,
        "physical_gpu_index": LLM_PHYSICAL_GPU_INDEX,
        "queue": work_queue.qsize(),
        "llm": llm,
        "offline": True,
    }


@app.post("/api/summaries", status_code=202)
async def create_summary(request: SummaryRequest) -> dict:
    if not re.fullmatch(r"[a-f0-9]{32}", request.ocr_job_id):
        raise HTTPException(status_code=422, detail="Некорректный ID OCR-задания")
    source = DATA_DIR / request.ocr_job_id / "result.md"
    if not source.is_file():
        raise HTTPException(status_code=409, detail="Сначала завершите OCR документа")
    existing = store.get(request.ocr_job_id)
    if existing and existing["status"] in {"queued", "reading", "summarizing", "rendering", "done"}:
        return existing
    now = utc_now()
    job = {
        "ocr_job_id": request.ocr_job_id,
        "filename": request.filename,
        "status": "queued",
        "stage": "В очереди на подготовку обзора",
        "progress": 0,
        "chunks_total": 0,
        "chunks_done": 0,
        "created_at": now,
        "updated_at": now,
        "revision": 0,
        "cancel_requested": False,
        "error": None,
        "output": None,
    }
    store.create(job)
    work_queue.put(request.ocr_job_id)
    return job


@app.get("/api/summaries/{ocr_job_id}")
async def get_summary(ocr_job_id: str) -> dict:
    return require_job(ocr_job_id)


@app.post("/api/summaries/{ocr_job_id}/cancel")
async def cancel_summary(ocr_job_id: str) -> dict:
    job = require_job(ocr_job_id)
    if job["status"] in {"done", "failed", "cancelled", "interrupted"}:
        return job
    return store.update(ocr_job_id, cancel_requested=True, stage="Отмена…")
