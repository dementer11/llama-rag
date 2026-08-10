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


class JobStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()

    def directory(self, job_id: str) -> Path:
        return DATA_DIR / job_id

    def metadata_path(self, job_id: str) -> Path:
        return self.directory(job_id) / "job.json"

    def create(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            job_dir = self.directory(job["id"])
            job_dir.mkdir(parents=True, exist_ok=False)
            (job_dir / "pages").mkdir()
            (job_dir / "results").mkdir()
            self._write(job["id"], job)
            return deepcopy(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        path = self.metadata_path(job_id)
        if not path.is_file():
            return None
        with self._lock:
            return json.loads(path.read_text(encoding="utf-8"))

    def update(self, job_id: str, **changes: Any) -> dict[str, Any]:
        with self._lock:
            job = self.get(job_id)
            if job is None:
                raise KeyError(job_id)
            job.update(changes)
            job["updated_at"] = utc_now()
            job["revision"] = int(job.get("revision", 0)) + 1
            self._write(job_id, job)
            return deepcopy(job)

    def mutate(self, job_id: str, callback) -> dict[str, Any]:
        with self._lock:
            job = self.get(job_id)
            if job is None:
                raise KeyError(job_id)
            callback(job)
            job["updated_at"] = utc_now()
            job["revision"] = int(job.get("revision", 0)) + 1
            self._write(job_id, job)
            return deepcopy(job)

    def list(self, limit: int = 30) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        for path in DATA_DIR.glob("*/job.json"):
            try:
                jobs.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        jobs.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return jobs[:limit]

    def recover_interrupted(self) -> None:
        for job in self.list(limit=10000):
            if job.get("status") in {"queued", "rendering", "processing", "assembling"}:
                self.update(
                    job["id"],
                    status="interrupted",
                    stage="Остановлено при перезапуске",
                    error="Задание было прервано перезапуском сервиса. Загрузите документ повторно.",
                )

    def _write(self, job_id: str, job: dict[str, Any]) -> None:
        path = self.metadata_path(job_id)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(path)


store = JobStore()
