from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import get_settings
from app.db import Database
from app.embeddings import EmbeddingModel
from app.ingestion import SUPPORTED_EXTENSIONS, chunk_sections, extract_text
from app.rag import Reranker, build_prompt, call_llm, ensure_citations, extractive_answer
from app.vector_store import QdrantVectorStore, SqliteVectorStore, VectorStore

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

settings = get_settings()
db = Database(settings.database_path)
embedder = EmbeddingModel(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)
reranker = Reranker(settings) if settings.enable_reranker else None
_vector_store: VectorStore | None = None

app = FastAPI(title=settings.app_name)
static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=8, ge=1, le=50)


class AskRequest(BaseModel):
    question: str = Field(min_length=1)
    top_k: int = Field(default=6, ge=1, le=20)
    use_llm: bool = True


@app.get("/")
def index() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "vector_backend": settings.vector_backend,
        "embedding_model": settings.embedding_model,
        "llm_enabled": settings.enable_llm,
        "reranker_enabled": settings.enable_reranker,
    }


@app.get("/api/documents")
def list_documents() -> dict[str, Any]:
    return {"documents": db.list_documents()}


@app.post("/api/documents")
async def upload_documents(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    results = []
    for upload in files:
        result = await ingest_upload(upload)
        results.append(result)
    return {"documents": results}


@app.delete("/api/documents/{document_id}")
def delete_document(document_id: str) -> dict[str, str]:
    document = db.get_document(document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    get_vector_store().delete_document(document_id)
    db.delete_document(document_id)
    stored_path = Path(document["stored_path"])
    if stored_path.exists():
        stored_path.unlink()
    return {"status": "deleted"}


@app.post("/api/search")
def search(request: SearchRequest) -> dict[str, Any]:
    chunks = retrieve(request.query, request.top_k)
    return {"chunks": public_chunks(chunks)}


@app.post("/api/ask")
async def ask(request: AskRequest) -> dict[str, Any]:
    chunks = retrieve(request.question, max(request.top_k * 3, request.top_k))
    if reranker:
        chunks = reranker.rerank(request.question, chunks, request.top_k)
    else:
        chunks = chunks[: request.top_k]

    answer = extractive_answer(chunks)
    used_llm = False
    if settings.enable_llm and request.use_llm:
        try:
            answer = await call_llm(
                settings,
                build_prompt(request.question, chunks, settings.max_context_chars),
            )
            answer = ensure_citations(answer, chunks)
            used_llm = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM call failed, returning extractive answer: %s", exc)
    return {"answer": answer, "used_llm": used_llm, "chunks": public_chunks(chunks)}


async def ingest_upload(upload: UploadFile) -> dict[str, Any]:
    filename = Path(upload.filename or "document").name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {suffix}")

    document_id = str(uuid.uuid4())
    stored_path = settings.documents_dir / f"{document_id}{suffix}"
    size = 0
    with stored_path.open("wb") as output:
        while True:
            block = await upload.read(1024 * 1024)
            if not block:
                break
            size += len(block)
            if size > settings.max_upload_mb * 1024 * 1024:
                stored_path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="File is too large")
            output.write(block)

    db.create_document(document_id, filename, stored_path, upload.content_type, size)
    try:
        sections = extract_text(stored_path)
        raw_chunks = chunk_sections(sections, settings.chunk_chars, settings.chunk_overlap)
        if not raw_chunks:
            raise ValueError("No text could be extracted from the document")
        chunks = [
            {
                "id": str(uuid.uuid4()),
                "document_id": document_id,
                "chunk_index": index,
                "text": chunk["text"],
                "metadata": chunk["metadata"],
            }
            for index, chunk in enumerate(raw_chunks)
        ]
        db.add_chunks(chunks)
        vectors = embedder.encode([chunk["text"] for chunk in chunks])
        get_vector_store(vectors.shape[1]).upsert(chunks, vectors)
        db.set_document_status(document_id, "ready", len(chunks))
    except Exception as exc:  # noqa: BLE001
        logger.exception("Document ingestion failed")
        db.set_document_status(document_id, "error", 0, str(exc))
    return db.get_document(document_id) or {"id": document_id, "status": "error"}


def retrieve(query: str, top_k: int) -> list[dict[str, Any]]:
    vector = embedder.encode([query])
    if vector.size == 0:
        return []
    return get_vector_store(vector.shape[1]).search(np.asarray(vector[0], dtype=np.float32), top_k)


def get_vector_store(vector_size: int | None = None) -> VectorStore:
    global _vector_store
    if _vector_store is not None:
        return _vector_store
    if settings.vector_backend == "qdrant":
        if vector_size is None and settings.embedding_dimension is None:
            raise RuntimeError("Vector size is required for initial Qdrant collection creation")
        _vector_store = QdrantVectorStore(settings, db, vector_size or settings.embedding_dimension or 1024)
    else:
        _vector_store = SqliteVectorStore(db)
    return _vector_store


def public_chunks(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": chunk["id"],
            "document_id": chunk["document_id"],
            "filename": chunk.get("filename"),
            "chunk_index": chunk["chunk_index"],
            "metadata": chunk.get("metadata", {}),
            "score": chunk.get("score"),
            "rerank_score": chunk.get("rerank_score"),
            "text": chunk["text"],
        }
        for chunk in chunks
    ]
