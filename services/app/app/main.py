import os
from typing import List, Optional, Dict, Any

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from qdrant_client import QdrantClient
from fastembed import TextEmbedding

app = FastAPI(title="Local RAG (Qdrant + Llama)")

# ---------------- ENV ----------------
LLAMA_BASE_URL = os.getenv("LLAMA_BASE_URL", "http://host.docker.internal:8080").rstrip("/")
LLAMA_MODEL = os.getenv("LLAMA_MODEL", "").strip()

QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs").strip()

EMBED_MODEL_NAME = os.getenv("EMBED_MODEL_NAME", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2").strip()
EMBED_CACHE_DIR = os.getenv("EMBED_CACHE_DIR", "/models/embeddings")

TOP_K_DEFAULT = int(os.getenv("TOP_K_DEFAULT", "5"))
LLM_TIMEOUT_SEC = float(os.getenv("LLM_TIMEOUT_SEC", "180"))

# ---------------- SINGLETONS ----------------
_qdrant = QdrantClient(url=QDRANT_URL)
_embedder = TextEmbedding(model_name=EMBED_MODEL_NAME, cache_dir=EMBED_CACHE_DIR)

SYSTEM_RAG = (
    "Ты помощник, который отвечает по внутренним документам. "
    "Отвечай по-русски. "
    "Если в контексте нет ответа — скажи, что в документах нет информации и что нужно уточнить вопрос. "
    "Не выдумывай факты."
)

# ---------------- RAG helpers ----------------
def embed_query(text: str) -> List[float]:
    # Для стабильности можно использовать префикс. Если индексировали без него — всё равно обычно ок.
    vec = next(_embedder.embed([f"query: {text}"]))
    return vec

def qdrant_search(query_vec: List[float], top_k: int) -> List[Dict[str, Any]]:
    hits = _qdrant.search(
        collection_name=QDRANT_COLLECTION,
        query_vector=query_vec,
        limit=top_k,
        with_payload=True,
        with_vectors=False,
    )
    out = []
    for h in hits:
        p = h.payload or {}
        out.append({
            "score": float(h.score),
            "source_path": p.get("source_path"),
            "chunk_id": p.get("chunk_id"),
            "title": p.get("title"),
            "text": p.get("text"),
            "sha256": p.get("sha256"),
        })
    return out

def build_context(hits: List[Dict[str, Any]], max_chars: int = 12000) -> str:
    parts = []
    total = 0
    for i, h in enumerate(hits, start=1):
        src = h.get("source_path") or ""
        cid = h.get("chunk_id")
        title = h.get("title") or ""
        txt = (h.get("text") or "").strip()

        block = f"[{i}] SOURCE: {src} (chunk {cid})\nTITLE: {title}\nTEXT:\n{txt}\n"
        if total + len(block) > max_chars:
            break
        parts.append(block)
        total += len(block)

    return "\n---\n".join(parts)

async def call_llama(question: str, context: str) -> str:
    if not LLAMA_MODEL:
        return "LLAMA_MODEL не задан в .env"

    url = f"{LLAMA_BASE_URL}/v1/chat/completions"
    messages = [
        {"role": "system", "content": SYSTEM_RAG},
        {"role": "user", "content": f"Вопрос:\n{question}\n\nКонтекст из документов:\n{context}\n\nОтвет:"},
    ]
    payload = {"model": LLAMA_MODEL, "messages": messages, "temperature": 0.2}

    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SEC) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        data = r.json()

    return data["choices"][0]["message"]["content"]


# ---------------- Minimal local web page (optional) ----------------
@app.get("/", response_class=HTMLResponse)
def index():
    return "<html><body><h3>OK</h3><p>Use /v1/models, /v1/chat/completions or /api/query</p></body></html>"


# ---------------- Simple API (optional) ----------------
class QueryRequest(BaseModel):
    question: str
    top_k: Optional[int] = None

@app.post("/api/query")
async def api_query(req: QueryRequest):
    q = (req.question or "").strip()
    if not q:
        return JSONResponse(status_code=400, content={"detail": "question is empty"})

    top_k = int(req.top_k or TOP_K_DEFAULT)
    if top_k < 1:
        top_k = 1
    if top_k > 20:
        top_k = 20

    vec = embed_query(q)
    hits = qdrant_search(vec, top_k=top_k)
    context = build_context(hits)
    answer = await call_llama(q, context)
    return {"answer": answer, "sources": hits}

@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------- OpenAI-compatible endpoints for Open WebUI ----------------
class OAChatMessage(BaseModel):
    role: str
    content: str

class OAChatRequest(BaseModel):
    model: Optional[str] = None
    messages: List[OAChatMessage]
    temperature: Optional[float] = 0.2
    stream: Optional[bool] = False

@app.get("/v1/models")
def v1_models():
    # Open WebUI иногда требует name/root/permission — даём сразу
    return {
        "object": "list",
        "data": [
            {
                "id": "rag-proxy",
                "name": "RAG (Qdrant + Llama)",
                "object": "model",
                "created": 0,
                "owned_by": "local",
                "permission": [],
                "root": "rag-proxy",
                "parent": None,
            }
        ],
    }

@app.post("/v1/chat/completions")
async def v1_chat_completions(req: OAChatRequest):
    question = ""
    for m in reversed(req.messages or []):
        if m.role == "user" and (m.content or "").strip():
            question = m.content.strip()
            break

    if not question:
        return JSONResponse(status_code=400, content={"error": {"message": "No user question in messages"}})

    top_k = TOP_K_DEFAULT
    vec = embed_query(question)
    hits = qdrant_search(vec, top_k=top_k)
    context = build_context(hits)

    answer = await call_llama(question, context)

    cites = []
    for i, h in enumerate(hits[:top_k], start=1):
        cites.append(f"[{i}] {h.get('source_path')} (chunk {h.get('chunk_id')}) score={h.get('score'):.3f}")
    if cites:
        answer = answer.rstrip() + "\n\nИсточники:\n" + "\n".join(cites)

    return {
        "id": "chatcmpl-local",
        "object": "chat.completion",
        "created": 0,
        "model": req.model or "rag-proxy",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": answer},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
