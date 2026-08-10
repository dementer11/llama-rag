from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ocr_app.debug_status import build_debug_status
from ocr_app.jobs import store


APP_ROOT = Path(__file__).resolve().parents[1]
WEB = APP_ROOT / "web"
MAIN_HEALTH = os.getenv("DOCUMENTUM_MAIN_HEALTH", "http://127.0.0.1:8080/api/health")

app = FastAPI(title="Контур.DOC — диагностика", docs_url=None, redoc_url=None)
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


def read_main_health() -> dict:
    request = urllib.request.Request(MAIN_HEALTH, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return {
            "status": "unavailable",
            "engine": "unknown",
            "engine_state": "unavailable",
            "engine_error": f"{type(exc).__name__}: {exc}",
            "summary": {"status": "unavailable", "detail": str(exc)},
        }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(WEB / "debug.html")


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "status": "ok"}


@app.get("/api/debug/status")
async def status() -> dict:
    health = await asyncio.to_thread(read_main_health)
    ocr = {
        "engine": health.get("engine"),
        "state": health.get("engine_state"),
        "error": health.get("engine_error"),
        "model": health.get("model"),
        "revision": health.get("model_revision"),
        "pipeline": health.get("pipeline"),
        "device": health.get("device"),
        "physical_gpu_index": health.get("physical_gpu_index"),
        "dtype": health.get("dtype"),
        "peak_gpu_mb": health.get("peak_gpu_mb"),
    }
    return await asyncio.to_thread(
        build_debug_status,
        ocr,
        health.get("summary") or {"status": "unavailable"},
        int(health.get("queue") or 0),
        store.list(limit=20),
    )
