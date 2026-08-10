from __future__ import annotations

import json
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SummaryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()

    def directory(self, ocr_job_id: str) -> Path:
        return DATA_DIR / ocr_job_id / "summary"

    def metadata_path(self, ocr_job_id: str) -> Path:
        return self.directory(ocr_job_id) / "job.json"

    def get(self, ocr_job_id: str) -> dict[str, Any] | None:
        path = self.metadata_path(ocr_job_id)
        if not path.is_file():
            return None
        with self._lock:
            return json.loads(path.read_text(encoding="utf-8"))

    def create(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            directory = self.directory(job["ocr_job_id"])
            directory.mkdir(parents=True, exist_ok=True)
            self._write(job["ocr_job_id"], job)
            return deepcopy(job)

    def update(self, ocr_job_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            job = self.get(ocr_job_id)
            if job is None:
                raise KeyError(ocr_job_id)
            job.update(changes)
            job["updated_at"] = utc_now()
            job["revision"] = int(job.get("revision", 0)) + 1
            self._write(ocr_job_id, job)
            return deepcopy(job)

    def recover_interrupted(self) -> None:
        for path in DATA_DIR.glob("*/summary/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if job.get("status") in {"queued", "reading", "summarizing", "rendering"}:
                self.update(
                    job["ocr_job_id"],
                    status="interrupted",
                    stage="Остановлено при перезапуске",
                    error="Подготовка обзора была прервана. Запустите её повторно.",
                )

    def _write(self, ocr_job_id: str, job: dict[str, Any]) -> None:
        path = self.metadata_path(ocr_job_id)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)


store = SummaryStore()
