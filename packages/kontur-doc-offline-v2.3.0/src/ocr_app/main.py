from __future__ import annotations

import asyncio
import json
import queue
import re
import threading
import urllib.error
import urllib.request
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import (
    BASE_SIZE,
    CROP_MODE,
    DATA_DIR,
    DEFAULT_DPI,
    DEVICE,
    ENGINE_NAME,
    IMAGE_SIZE,
    MAX_LENGTH,
    MAX_PAGES,
    MAX_UPLOAD_MB,
    PHYSICAL_GPU_INDEX,
    PRELOAD_MODEL,
    SUMMARY_ENABLED,
    SUMMARY_REQUEST_TIMEOUT,
    SUMMARY_SERVICE_URL,
    WEB_DIR,
    ensure_directories,
)
from .document_text import SUPPORTED_EXTENSIONS, extract_document_text, supported_formats_label
from .docx_export import write_docx
from .debug_status import build_debug_status
from .engine import engine
from .jobs import store, utc_now
from .pdf_pipeline import inspect_pdf, process_job


work_queue: queue.Queue[str | None] = queue.Queue()
worker_thread: threading.Thread | None = None
SUMMARY_WATERMARK = "АНАЛИТИЧЕСКИЙ ОБЗОР • ТРЕБУЕТ ПРОВЕРКИ ПО ИСХОДНОМУ ДОКУМЕНТУ"


def worker_loop() -> None:
    while True:
        job_id = work_queue.get()
        try:
            if job_id is None:
                return
            process_job(job_id)
        finally:
            work_queue.task_done()


def preload_model() -> None:
    try:
        engine.load()
    except Exception:
        # The detailed error is retained by the engine and exposed by /api/health.
        return


@asynccontextmanager
async def lifespan(app: FastAPI):
    global worker_thread
    ensure_directories()
    store.recover_interrupted()
    worker_thread = threading.Thread(target=worker_loop, name="ocr-worker", daemon=True)
    worker_thread.start()
    if PRELOAD_MODEL and ENGINE_NAME != "mock":
        threading.Thread(target=preload_model, name="model-loader", daemon=True).start()
    yield
    work_queue.put(None)


app = FastAPI(
    title="Контур.DOC",
    description="Локальное распознавание и интеллектуальный обзор документов",
    version="2.3.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
)
app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")


def public_job(job: dict) -> dict:
    return {key: value for key, value in job.items() if key not in {"source_path"}}


def require_job(job_id: str) -> dict:
    job = store.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    return job


def require_document_summary_id(job_id: str) -> None:
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(status_code=422, detail="Некорректный ID обзора")


def public_document_summary(summary: dict) -> dict:
    result = dict(summary)
    if result.get("output"):
        job_id = result["ocr_job_id"]
        result["output"] = {
            "pdf": f"/api/document-summaries/{job_id}/download/pdf",
            "docx": f"/api/document-summaries/{job_id}/download/docx",
            "markdown": f"/api/document-summaries/{job_id}/download/markdown",
            "json": f"/api/document-summaries/{job_id}/download/json",
        }
    return result


def summary_request(method: str, path: str, payload: dict | None = None) -> dict:
    if not SUMMARY_ENABLED:
        raise HTTPException(status_code=503, detail="Сервис подготовки обзора отключён")
    body = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"{SUMMARY_SERVICE_URL}{path}", data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=SUMMARY_REQUEST_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail")
        except Exception:
            detail = None
        raise HTTPException(status_code=exc.code, detail=detail or "Ошибка сервиса подготовки обзора") from exc
    except (OSError, urllib.error.URLError) as exc:
        raise HTTPException(status_code=503, detail="Сервис подготовки обзора пока недоступен") from exc


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/debug", response_class=HTMLResponse)
async def debug_page() -> FileResponse:
    return FileResponse(WEB_DIR / "debug.html")


@app.get("/api/health")
async def health() -> dict:
    service_status = (
        "ready"
        if engine.state == "ready"
        else "error"
        if engine.state == "error"
        else "loading"
    )
    result = {
        "status": service_status,
        "engine": ENGINE_NAME,
        "engine_state": engine.state,
        "engine_error": engine.error,
        "peak_gpu_mb": engine.peak_gpu_mb,
        "model": engine.model_name,
        "model_revision": engine.model_revision,
        "dtype": engine.dtype,
        "device": engine.device,
        "physical_gpu_index": PHYSICAL_GPU_INDEX,
        "pipeline": engine.pipeline,
        "queue": work_queue.qsize(),
        "offline": True,
    }
    if SUMMARY_ENABLED:
        try:
            result["summary"] = await asyncio.to_thread(summary_request, "GET", "/api/health")
        except HTTPException as exc:
            result["summary"] = {"status": "unavailable", "detail": exc.detail}
    else:
        result["summary"] = {"status": "disabled"}
    return result


@app.get("/api/config")
async def config() -> dict:
    return {
        "service_name": "Контур.DOC",
        "max_upload_mb": MAX_UPLOAD_MB,
        "max_pages": MAX_PAGES,
        "default_dpi": DEFAULT_DPI,
        "model": engine.model_name,
        "model_revision": engine.model_revision,
        "device": engine.device,
        "engine": ENGINE_NAME,
        "dtype": engine.dtype,
        "max_length": MAX_LENGTH,
        "base_size": BASE_SIZE,
        "image_size": IMAGE_SIZE,
        "crop_mode": CROP_MODE,
        "summary_formats": sorted(extension.removeprefix(".") for extension in SUPPORTED_EXTENSIONS),
    }


@app.get("/api/debug/status")
async def debug_status() -> dict:
    summary: dict
    if SUMMARY_ENABLED:
        try:
            summary = await asyncio.to_thread(summary_request, "GET", "/api/health")
        except HTTPException as exc:
            summary = {"status": "unavailable", "detail": exc.detail}
    else:
        summary = {"status": "disabled"}
    return await asyncio.to_thread(
        build_debug_status,
        {
            "engine": ENGINE_NAME,
            "state": engine.state,
            "error": engine.error,
            "model": engine.model_name,
            "revision": engine.model_revision,
            "pipeline": engine.pipeline,
            "device": engine.device,
            "physical_gpu_index": PHYSICAL_GPU_INDEX,
            "dtype": engine.dtype,
            "peak_gpu_mb": engine.peak_gpu_mb,
        },
        summary,
        work_queue.qsize(),
        store.list(limit=20),
    )


@app.get("/api/mail/status")
async def mail_status() -> dict:
    mail_dir = DATA_DIR / "mail"
    settings_path = mail_dir / "mail-settings.json"
    status_path = mail_dir / "status.json"
    settings: dict = {}
    status: dict = {"state": "starting"}
    try:
        if settings_path.is_file():
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if status_path.is_file():
            status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {"state": "error", "error": "Не удалось прочитать настройки почты"}
    return {
        **status,
        "recipient": settings.get("recipient", status.get("recipient", "documents@documentum.local")),
        "listen_port": settings.get("listen_port", status.get("listen_port", 2525)),
        "relay_configured": bool(settings.get("relay_host")),
    }


@app.post("/api/document-summaries", status_code=202)
async def create_document_summary(file: UploadFile = File(...)) -> dict:
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if not filename or suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Поддерживаются: {supported_formats_label()}",
        )
    job_id = uuid.uuid4().hex
    job_dir = DATA_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=False)
    destination = job_dir / f"source{suffix}"
    max_bytes = MAX_UPLOAD_MB * 1024 * 1024
    size = 0
    try:
        with destination.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=413, detail=f"Файл больше лимита {MAX_UPLOAD_MB} МБ"
                    )
                target.write(chunk)
        text = await asyncio.to_thread(extract_document_text, destination)
        (job_dir / "result.md").write_text(text, encoding="utf-8")
        summary = await asyncio.to_thread(
            summary_request,
            "POST",
            "/api/summaries",
            {"ocr_job_id": job_id, "filename": filename},
        )
        return public_document_summary(summary)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()


@app.get("/api/document-summaries/{job_id}")
async def get_document_summary(job_id: str) -> dict:
    require_document_summary_id(job_id)
    summary = await asyncio.to_thread(summary_request, "GET", f"/api/summaries/{job_id}")
    return public_document_summary(summary)


@app.post("/api/document-summaries/{job_id}/cancel")
async def cancel_document_summary(job_id: str) -> dict:
    require_document_summary_id(job_id)
    summary = await asyncio.to_thread(
        summary_request, "POST", f"/api/summaries/{job_id}/cancel"
    )
    return public_document_summary(summary)


@app.get("/api/document-summaries/{job_id}/events")
async def document_summary_events(job_id: str, request: Request) -> StreamingResponse:
    require_document_summary_id(job_id)

    async def stream():
        last_revision = -1
        while True:
            if await request.is_disconnected():
                return
            try:
                summary = await asyncio.to_thread(
                    summary_request, "GET", f"/api/summaries/{job_id}"
                )
            except HTTPException as exc:
                payload = json.dumps(
                    {"status": "failed", "error": exc.detail}, ensure_ascii=False
                )
                yield f"event: summary\ndata: {payload}\n\n"
                return
            revision = int(summary.get("revision", 0))
            if revision != last_revision:
                payload = json.dumps(public_document_summary(summary), ensure_ascii=False)
                yield f"event: summary\ndata: {payload}\n\n"
                last_revision = revision
            else:
                yield ": keep-alive\n\n"
            if summary.get("status") in {"done", "failed", "cancelled", "interrupted"}:
                return
            await asyncio.sleep(0.7)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/document-summaries/{job_id}/download/{kind}")
async def download_document_summary(job_id: str, kind: str) -> FileResponse:
    require_document_summary_id(job_id)
    summary = await asyncio.to_thread(summary_request, "GET", f"/api/summaries/{job_id}")
    filename = Path(summary.get("filename") or "document").name
    files = {
        "pdf": ("summary.pdf", "application/pdf", f"ОБЗОР-{Path(filename).stem}.pdf"),
        "docx": (
            "summary.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            f"ОБЗОР-{Path(filename).stem}.docx",
        ),
        "markdown": ("summary.md", "text/markdown", f"ОБЗОР-{Path(filename).stem}.md"),
        "json": ("summary.json", "application/json", f"ОБЗОР-{Path(filename).stem}.json"),
    }
    if kind not in files:
        raise HTTPException(status_code=404, detail="Формат не найден")
    stored, media_type, download_name = files[kind]
    path = DATA_DIR / job_id / "summary" / stored
    if kind == "docx" and not path.is_file():
        markdown_path = path.parent / "summary.md"
        if markdown_path.is_file():
            await asyncio.to_thread(
                write_docx,
                markdown_path.read_text(encoding="utf-8"),
                path,
                f"Обзор: {Path(filename).stem}",
                watermark=SUMMARY_WATERMARK,
            )
    if not path.is_file():
        raise HTTPException(status_code=409, detail="Обзор ещё не готов")
    return FileResponse(path, media_type=media_type, filename=download_name)


@app.get("/api/jobs")
async def list_jobs() -> dict:
    return {"jobs": [public_job(job) for job in store.list()]}


@app.post("/api/jobs", status_code=202)
async def create_job(
    file: UploadFile = File(...),
    dpi: int = Form(DEFAULT_DPI),
    orientation: bool = Form(False),
    unwarping: bool = Form(False),
    summary: bool = Form(True),
) -> dict:
    if file.content_type not in {"application/pdf", "application/octet-stream"}:
        raise HTTPException(status_code=415, detail="Поддерживаются только PDF-файлы")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Имя файла должно оканчиваться на .pdf")
    if dpi not in {120, 144, 168, 200}:
        raise HTTPException(status_code=422, detail="Недопустимое разрешение")

    job_id = uuid.uuid4().hex
    now = utc_now()
    job = {
        "id": job_id,
        "filename": Path(file.filename).name,
        "size": 0,
        "status": "uploading",
        "stage": "Загрузка документа",
        "progress": 0,
        "current_page": 0,
        "completed_pages": 0,
        "page_count": 0,
        "pages": [],
        "settings": {
            "dpi": dpi,
            "orientation": orientation,
            "unwarping": unwarping,
            "summary": summary,
        },
        "created_at": now,
        "updated_at": now,
        "revision": 0,
        "cancel_requested": False,
        "error": None,
        "output": None,
    }
    store.create(job)
    destination = store.directory(job_id) / "source.pdf"
    max_bytes = MAX_UPLOAD_MB * 1024 * 1024
    size = 0
    try:
        with destination.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=413, detail=f"Файл больше лимита {MAX_UPLOAD_MB} МБ"
                    )
                target.write(chunk)
        page_count, encrypted = inspect_pdf(destination)
        if encrypted:
            raise HTTPException(status_code=422, detail="PDF защищён паролем")
        if page_count < 1:
            raise HTTPException(status_code=422, detail="В PDF нет страниц")
        if page_count > MAX_PAGES:
            raise HTTPException(
                status_code=422, detail=f"В документе больше {MAX_PAGES} страниц"
            )
        pages = [
            {"page": page, "status": "queued", "stage": "В очереди"}
            for page in range(1, page_count + 1)
        ]
        job = store.update(
            job_id,
            size=size,
            page_count=page_count,
            pages=pages,
            status="queued",
            stage="В очереди",
        )
        work_queue.put(job_id)
        return public_job(job)
    except HTTPException:
        store.update(job_id, status="failed", stage="Ошибка загрузки")
        raise
    except ValueError as exc:
        store.update(job_id, status="failed", stage="Ошибка загрузки", error=str(exc))
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str) -> dict:
    return public_job(require_job(job_id))


@app.post("/api/jobs/{job_id}/summary", status_code=202)
async def create_summary(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail="Сначала дождитесь завершения OCR")
    return await asyncio.to_thread(
        summary_request,
        "POST",
        "/api/summaries",
        {"ocr_job_id": job_id, "filename": job["filename"]},
    )


@app.get("/api/jobs/{job_id}/summary")
async def get_summary(job_id: str) -> dict:
    require_job(job_id)
    return await asyncio.to_thread(summary_request, "GET", f"/api/summaries/{job_id}")


@app.post("/api/jobs/{job_id}/summary/cancel")
async def cancel_summary(job_id: str) -> dict:
    require_job(job_id)
    return await asyncio.to_thread(
        summary_request, "POST", f"/api/summaries/{job_id}/cancel"
    )


@app.get("/api/jobs/{job_id}/summary/events")
async def summary_events(job_id: str, request: Request) -> StreamingResponse:
    require_job(job_id)

    async def stream():
        last_revision = -1
        while True:
            if await request.is_disconnected():
                return
            try:
                summary = await asyncio.to_thread(
                    summary_request, "GET", f"/api/summaries/{job_id}"
                )
            except HTTPException as exc:
                payload = json.dumps({"status": "failed", "error": exc.detail}, ensure_ascii=False)
                yield f"event: summary\ndata: {payload}\n\n"
                return
            revision = int(summary.get("revision", 0))
            if revision != last_revision:
                payload = json.dumps(summary, ensure_ascii=False)
                yield f"event: summary\ndata: {payload}\n\n"
                last_revision = revision
            else:
                yield ": keep-alive\n\n"
            if summary.get("status") in {"done", "failed", "cancelled", "interrupted"}:
                return
            await asyncio.sleep(0.7)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/jobs/{job_id}/summary/download/{kind}")
async def download_summary(job_id: str, kind: str) -> FileResponse:
    job = require_job(job_id)
    files = {
        "pdf": ("summary.pdf", "application/pdf", f"ОБЗОР-{job['filename']}"),
        "docx": (
            "summary.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            f"ОБЗОР-{Path(job['filename']).stem}.docx",
        ),
        "markdown": ("summary.md", "text/markdown", f"ОБЗОР-{Path(job['filename']).stem}.md"),
        "json": ("summary.json", "application/json", f"ОБЗОР-{Path(job['filename']).stem}.json"),
    }
    if kind not in files:
        raise HTTPException(status_code=404, detail="Формат не найден")
    stored, media_type, download_name = files[kind]
    path = store.directory(job_id) / "summary" / stored
    if kind == "docx" and not path.is_file():
        markdown_path = path.parent / "summary.md"
        if markdown_path.is_file():
            await asyncio.to_thread(
                write_docx,
                markdown_path.read_text(encoding="utf-8"),
                path,
                f"Обзор: {Path(job['filename']).stem}",
                watermark=SUMMARY_WATERMARK,
            )
    if not path.is_file():
        raise HTTPException(status_code=409, detail="Обзор ещё не готов")
    return FileResponse(path, media_type=media_type, filename=download_name)


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict:
    job = require_job(job_id)
    if job["status"] in {"done", "failed", "cancelled", "interrupted"}:
        return public_job(job)
    return public_job(store.update(job_id, cancel_requested=True, stage="Отмена…"))


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    require_job(job_id)

    async def stream():
        last_revision = -1
        while True:
            if await request.is_disconnected():
                return
            job = store.get(job_id)
            if not job:
                return
            revision = int(job.get("revision", 0))
            if revision != last_revision:
                payload = json.dumps(public_job(job), ensure_ascii=False)
                yield f"event: job\ndata: {payload}\n\n"
                last_revision = revision
            else:
                yield ": keep-alive\n\n"
            if job["status"] in {"done", "failed", "cancelled", "interrupted"}:
                return
            await asyncio.sleep(0.6)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def page_file(job_id: str, page: int, overlay: bool) -> Path:
    job = require_job(job_id)
    if page < 1 or page > int(job["page_count"]):
        raise HTTPException(status_code=404, detail="Страница не найдена")
    suffix = "-overlay" if overlay else ""
    path = store.directory(job_id) / "pages" / f"page-{page:04d}{suffix}.jpg"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Превью ещё не готово")
    return path


@app.get("/api/jobs/{job_id}/pages/{page}/preview")
async def preview(job_id: str, page: int) -> FileResponse:
    return FileResponse(page_file(job_id, page, False), media_type="image/jpeg")


@app.get("/api/jobs/{job_id}/pages/{page}/overlay")
async def overlay(job_id: str, page: int) -> FileResponse:
    return FileResponse(page_file(job_id, page, True), media_type="image/jpeg")


@app.get("/api/jobs/{job_id}/pages/{page}/result")
async def page_result(job_id: str, page: int) -> FileResponse:
    job = require_job(job_id)
    if page < 1 or page > int(job["page_count"]):
        raise HTTPException(status_code=404, detail="Страница не найдена")
    path = store.directory(job_id) / "results" / f"page-{page:04d}.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Результат ещё не готов")
    return FileResponse(path, media_type="application/json")


@app.get("/api/jobs/{job_id}/download/{kind}")
async def download(job_id: str, kind: str) -> FileResponse:
    job = require_job(job_id)
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail="Документ ещё не готов")
    files = {
        "pdf": ("result.pdf", "application/pdf", f"OCR-{job['filename']}"),
        "markdown": ("result.md", "text/markdown", f"{Path(job['filename']).stem}.md"),
        "json": ("result.json", "application/json", f"{Path(job['filename']).stem}.json"),
        "docx": (
            "result.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            f"OCR-{Path(job['filename']).stem}.docx",
        ),
    }
    if kind not in files:
        raise HTTPException(status_code=404, detail="Формат не найден")
    stored, media_type, download_name = files[kind]
    path = store.directory(job_id) / stored
    if kind == "docx" and not path.is_file():
        markdown_path = store.directory(job_id) / "result.md"
        if not markdown_path.is_file():
            raise HTTPException(status_code=404, detail="Распознанный текст не найден")
        await asyncio.to_thread(
            write_docx,
            markdown_path.read_text(encoding="utf-8"),
            path,
            Path(job["filename"]).stem,
        )
    return FileResponse(
        path,
        media_type=media_type,
        filename=download_name,
    )
