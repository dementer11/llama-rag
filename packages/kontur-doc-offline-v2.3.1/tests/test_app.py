from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote

os.environ["OCR_ENGINE"] = "mock"
os.environ["OCR_DATA_DIR"] = tempfile.mkdtemp(prefix="unlimited-ocr-test-")

import fitz
from fastapi.testclient import TestClient

from ocr_app.main import app


def make_pdf(path: Path) -> None:
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 92), "Kontur OCR test document", fontsize=18)
    document.save(path)
    document.close()


def test_mock_job_end_to_end(tmp_path: Path):
    source = tmp_path / "test.pdf"
    make_pdf(source)

    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["engine"] == "mock"

        with source.open("rb") as stream:
            response = client.post(
                "/api/jobs",
                files={"file": ("test.pdf", stream, "application/pdf")},
                data={"dpi": "120", "orientation": "false", "unwarping": "false"},
            )
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]

        deadline = time.time() + 15
        job = response.json()
        while time.time() < deadline and job["status"] not in {"done", "failed"}:
            time.sleep(0.1)
            job = client.get(f"/api/jobs/{job_id}").json()

        assert job["status"] == "done", job.get("error")
        assert job["progress"] == 100
        assert job["pages"][0]["blocks"] == 3

        pdf_response = client.get(f"/api/jobs/{job_id}/download/pdf")
        assert pdf_response.status_code == 200
        assert pdf_response.content.startswith(b"%PDF")
        assert client.get(f"/api/jobs/{job_id}/download/markdown").status_code == 200
        docx_response = client.get(f"/api/jobs/{job_id}/download/docx")
        assert docx_response.status_code == 200
        assert docx_response.content.startswith(b"PK")
        assert client.get(f"/api/jobs/{job_id}/pages/1/overlay").status_code == 200


def test_standalone_document_summary_upload(monkeypatch):
    from ocr_app import main as main_module

    def fake_summary_request(method: str, path: str, payload: dict | None = None) -> dict:
        if path == "/api/health":
            return {"status": "ok", "model_state": "ready"}
        assert method == "POST"
        assert payload is not None
        return {
            "ocr_job_id": payload["ocr_job_id"],
            "filename": payload["filename"],
            "status": "queued",
            "stage": "В очереди",
            "progress": 0,
            "revision": 0,
            "output": None,
        }

    monkeypatch.setattr(main_module, "summary_request", fake_summary_request)
    with TestClient(app) as client:
        response = client.post(
            "/api/document-summaries",
            files={"file": ("notes.txt", "Текст для отдельного саммари".encode("utf-8"), "text/plain")},
        )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["filename"] == "notes.txt"
    source = main_module.DATA_DIR / payload["ocr_job_id"] / "result.md"
    assert "Текст для отдельного саммари" in source.read_text(encoding="utf-8")


def test_docx_can_be_uploaded_for_summary(monkeypatch, tmp_path: Path):
    from ocr_app import main as main_module
    from ocr_app.docx_export import write_docx

    source_docx = tmp_path / "notes.docx"
    write_docx("# Раздел\n\nТекст для саммари DOCX", source_docx, "Документ")

    def fake_summary_request(method: str, path: str, payload: dict | None = None) -> dict:
        assert method == "POST"
        return {
            "ocr_job_id": payload["ocr_job_id"],
            "filename": payload["filename"],
            "status": "queued",
            "progress": 0,
            "revision": 0,
            "output": None,
        }

    monkeypatch.setattr(main_module, "summary_request", fake_summary_request)
    with TestClient(app) as client, source_docx.open("rb") as stream:
        response = client.post(
            "/api/document-summaries",
            files={"file": ("notes.docx", stream, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    assert response.status_code == 202, response.text
    job_id = response.json()["ocr_job_id"]
    extracted = (main_module.DATA_DIR / job_id / "result.md").read_text(encoding="utf-8")
    assert "Текст для саммари DOCX" in extracted


def test_standalone_summary_docx_download(monkeypatch):
    from ocr_app import main as main_module

    job_id = "a" * 32
    output_dir = main_module.DATA_DIR / job_id / "summary"
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "summary.docx").unlink(missing_ok=True)
    (output_dir / "summary.md").write_text("# Итог\n\nПолное саммари", encoding="utf-8")

    monkeypatch.setattr(
        main_module,
        "summary_request",
        lambda method, path, payload=None: {
            "ocr_job_id": job_id,
            "filename": "source.docx",
            "status": "done",
            "output": {"docx": "ready"},
        },
    )
    with TestClient(app) as client:
        response = client.get(f"/api/document-summaries/{job_id}/download/docx")
    assert response.status_code == 200
    assert response.content.startswith(b"PK")
    assert "ОБЗОР-source.docx" in unquote(response.headers["content-disposition"])
