import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from pydantic import BaseModel

from qdrant_client import QdrantClient
from fastembed import TextEmbedding
from qdrant_client.http import models as qm

app = FastAPI(title="Local RAG (Qdrant + Llama)")

# ---------------- ENV ----------------
LLAMA_BASE_URL = os.getenv("LLAMA_BASE_URL", "http://host.docker.internal:8080").rstrip("/")
LLAMA_MODEL = os.getenv("LLAMA_MODEL", "").strip()

QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs").strip()

EMBED_MODEL_NAME = os.getenv("EMBED_MODEL_NAME", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2").strip()
EMBED_CACHE_DIR = os.getenv("EMBED_CACHE_DIR", "/models/embeddings")

TOP_K_DEFAULT = int(os.getenv("TOP_K_DEFAULT", "6"))
RAG_MAX_CONTEXT_CHARS_DEFAULT = int(os.getenv("RAG_MAX_CONTEXT_CHARS", "14000"))
RAG_MIN_SCORE_DEFAULT = float(os.getenv("RAG_MIN_SCORE", "0.0"))
RAG_DEDUP_DEFAULT = os.getenv("RAG_DEDUP", "1").strip() != "0"

LLM_TIMEOUT_SEC = float(os.getenv("LLM_TIMEOUT_SEC", "180"))
LLM_TEMPERATURE_DEFAULT = float(os.getenv("LLM_TEMPERATURE_DEFAULT", "0.2"))

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

INBOUND_ROOT = Path(os.getenv("INBOUND_ROOT", "/data/inbound"))
SQLITE_PATH = Path(os.getenv("METADATA_DB_PATH", "/state/metadata/metadata.sqlite"))
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()

# Optional: enable multistep by default?
RAG_MULTISTEP_DEFAULT = os.getenv("RAG_MULTISTEP", "0").strip() == "1"

SYSTEM_RAG = (
    "Ты помощник, который отвечает по внутренним документам.\n"
    "Отвечай по-русски.\n"
    "Если в контексте нет ответа — скажи, что в документах нет информации и попроси уточнить.\n"
    "Не выдумывай факты.\n"
    "Если ты ссылаешься на документы — используй только предоставленные источники.\n"
)

# ---------------- SINGLETONS ----------------
_qdrant = QdrantClient(url=QDRANT_URL)
_embedder = TextEmbedding(model_name=EMBED_MODEL_NAME, cache_dir=EMBED_CACHE_DIR)


# ---------------- Admin auth ----------------
def require_admin(x_admin_token: Optional[str]):
    if not ADMIN_TOKEN:
        return
    if not x_admin_token or x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="admin token required")


# ---------------- SQLite helpers ----------------
def db_conn() -> sqlite3.Connection:
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(SQLITE_PATH))
    return conn


def ensure_admin_schema(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cmd TEXT NOT NULL,
            arg TEXT,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            done_at TEXT,
            result TEXT
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_commands_status ON commands(status);")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    conn.commit()


def enqueue_command(cmd: str, arg: Optional[str] = None):
    import datetime
    conn = db_conn()
    ensure_admin_schema(conn)
    conn.execute(
        "INSERT INTO commands(cmd, arg, status, created_at) VALUES(?,?,?,?)",
        (cmd, arg, "NEW", datetime.datetime.utcnow().isoformat(timespec="seconds") + "Z"),
    )
    conn.commit()
    conn.close()


# ---------------- RAG helpers ----------------
def embed_query(text: str) -> List[float]:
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
        out.append(
            {
                "score": float(h.score),
                "source_path": p.get("source_path"),
                "chunk_id": p.get("chunk_id"),
                "title": p.get("title"),
                "text": p.get("text"),
                "sha256": p.get("sha256"),
                "page": p.get("page"),
            }
        )
    return out


def _norm(s: str) -> str:
    s = (s or "").replace("\u00a0", " ")
    s = " ".join(s.split())
    return s.strip().lower()


def dedup_hits(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Simple robust dedup:
    - by (sha256, chunk_id)
    - and by normalized prefix hash (helps with repeated headers)
    """
    seen_key = set()
    seen_text = set()
    out = []

    for h in hits:
        k = (h.get("sha256"), h.get("chunk_id"))
        if k in seen_key:
            continue

        txt = (h.get("text") or "").strip()
        if len(txt) < 30:
            continue

        prefix = _norm(txt[:220])
        if prefix and prefix in seen_text:
            continue

        seen_key.add(k)
        if prefix:
            seen_text.add(prefix)

        out.append(h)
    return out


def filter_hits(hits: List[Dict[str, Any]], min_score: float) -> List[Dict[str, Any]]:
    if min_score <= 0:
        return hits
    return [h for h in hits if float(h.get("score") or 0.0) >= min_score]


def build_context(hits: List[Dict[str, Any]], max_chars: int) -> str:
    parts = []
    total = 0
    for i, h in enumerate(hits, start=1):
        src = h.get("source_path") or ""
        title = (h.get("title") or "").strip()
        txt = (h.get("text") or "").strip()
        page = h.get("page")

        meta = f"[{i}] SOURCE: {src}"
        if page:
            meta += f" (page {page})"
        meta += "\n"
        if title:
            meta += f"TITLE: {title}\n"
        block = meta + "TEXT:\n" + txt + "\n"

        if total + len(block) > max_chars:
            break
        parts.append(block)
        total += len(block)

    return "\n---\n".join(parts)


async def call_llama(messages: List[Dict[str, str]], temperature: float) -> str:
    if not LLAMA_MODEL:
        return "LLAMA_MODEL не задан в .env"

    url = f"{LLAMA_BASE_URL}/v1/chat/completions"
    payload = {"model": LLAMA_MODEL, "messages": messages, "temperature": float(temperature)}

    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SEC) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        data = r.json()

    return data["choices"][0]["message"]["content"]


async def rewrite_question(question: str, temperature: float) -> str:
    """
    Multistep: rephrase query for retrieval.
    Very small prompt; safe.
    """
    msgs = [
        {"role": "system", "content": "Переформулируй вопрос для поиска по документам. Верни ТОЛЬКО одну строку, без комментариев."},
        {"role": "user", "content": question},
    ]
    out = await call_llama(msgs, temperature=max(0.0, min(0.5, temperature)))
    out = (out or "").strip().strip('"')
    # fallback
    return out if len(out) >= 5 else question


def filename_from_path(p: str) -> str:
    if not p:
        return ""
    return Path(p).name


def make_file_url(sha256_hex: str, page: Optional[int]) -> str:
    url = f"{PUBLIC_BASE_URL}/files/{sha256_hex}"
    if page:
        url += f"#page={int(page)}"
    return url


def format_sources_md(hits: List[Dict[str, Any]], debug: bool) -> str:
    if not hits:
        return ""
    lines = ["\n\n---\n\n### Источники\n"]
    for h in hits:
        sha = h.get("sha256") or ""
        src = h.get("source_path") or ""
        page = h.get("page")
        score = float(h.get("score") or 0.0)
        name = filename_from_path(src) or src or "document"
        url = make_file_url(sha, page) if sha else ""
        if url:
            base = f"- 📄 [{name}]({url})"
        else:
            base = f"- 📄 {name}"
        base += f" (score={score:.3f})"
        if debug:
            base += f" | chunk_id={h.get('chunk_id')} | page={page}"
        lines.append(base)
    return "\n".join(lines)


# ---------------- Control via system prompt ----------------
RAG_KV_RE = re.compile(r"(?im)^\s*rag\.(\w+)\s*=\s*([^\s#]+)\s*$")


def parse_rag_controls(messages: List[Dict[str, str]]) -> Dict[str, Any]:
    """
    Controls come from system messages:
      rag.top_k=12
      rag.max_chars=14000
      rag.min_score=0.2
      rag.debug=1
      rag.dedup=1
      rag.multistep=1
      rag.temperature=0.2  (optional override)
    """
    controls: Dict[str, Any] = {}
    for m in messages or []:
        if m.get("role") != "system":
            continue
        content = m.get("content") or ""
        for k, v in RAG_KV_RE.findall(content):
            controls[k.lower()] = v.strip()

    def get_int(key: str, default: int, lo: int, hi: int) -> int:
        v = controls.get(key, None)
        if v is None:
            return default
        try:
            x = int(float(v))
        except Exception:
            return default
        return max(lo, min(hi, x))

    def get_float(key: str, default: float, lo: float, hi: float) -> float:
        v = controls.get(key, None)
        if v is None:
            return default
        try:
            x = float(v)
        except Exception:
            return default
        return max(lo, min(hi, x))

    def get_bool(key: str, default: bool) -> bool:
        v = controls.get(key, None)
        if v is None:
            return default
        return str(v).strip().lower() in ("1", "true", "yes", "on")

    out = {
        "top_k": get_int("top_k", TOP_K_DEFAULT, 1, 30),
        "max_chars": get_int("max_chars", RAG_MAX_CONTEXT_CHARS_DEFAULT, 2000, 50000),
        "min_score": get_float("min_score", RAG_MIN_SCORE_DEFAULT, 0.0, 1.0),
        "debug": get_bool("debug", False),
        "dedup": get_bool("dedup", RAG_DEDUP_DEFAULT),
        "multistep": get_bool("multistep", RAG_MULTISTEP_DEFAULT),
        "temperature_override": get_float("temperature", -1.0, 0.0, 2.0),
    }
    return out


# ---------------- Minimal index ----------------
@app.get("/", response_class=HTMLResponse)
def index():
    return "<html><body><h3>OK</h3><p>Use /v1/models, /v1/chat/completions, /api/query, /admin</p></body></html>"


# ---------------- Simple API (optional) ----------------
class QueryRequest(BaseModel):
    question: str
    top_k: Optional[int] = None
    temperature: Optional[float] = None


@app.post("/api/query")
async def api_query(req: QueryRequest):
    q = (req.question or "").strip()
    if not q:
        return JSONResponse(status_code=400, content={"detail": "question is empty"})

    top_k = int(req.top_k or TOP_K_DEFAULT)
    top_k = max(1, min(30, top_k))
    temperature = float(req.temperature if req.temperature is not None else LLM_TEMPERATURE_DEFAULT)
    temperature = max(0.0, min(2.0, temperature))

    vec = embed_query(q)
    hits = qdrant_search(vec, top_k=top_k)
    hits = dedup_hits(hits)
    context = build_context(hits, max_chars=RAG_MAX_CONTEXT_CHARS_DEFAULT)

    messages = [
        {"role": "system", "content": SYSTEM_RAG},
        {"role": "user", "content": f"Вопрос:\n{q}\n\nКонтекст из документов:\n{context}\n\nОтвет:"},
    ]
    answer = await call_llama(messages, temperature=temperature)

    return {"answer": answer, "sources": hits}


@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------- File serving ----------------
def resolve_safe_inbound(relative_path: str) -> Path:
    rel = (relative_path or "").lstrip("/").replace("\\", "/")
    full = (INBOUND_ROOT / rel).resolve()
    root = INBOUND_ROOT.resolve()
    # python 3.8: no Path.is_relative_to
    if str(full).startswith(str(root)) and full.exists() and full.is_file():
        return full
    raise HTTPException(status_code=404, detail="file not found")


def find_doc_by_sha256(sha256_hex: str) -> Optional[Tuple[str, str]]:
    # returns (relative_path, filename)
    if not SQLITE_PATH.exists():
        return None
    conn = db_conn()
    try:
        row = conn.execute(
            "SELECT relative_path, filename FROM documents WHERE sha256=? LIMIT 1",
            (sha256_hex,),
        ).fetchone()
        if not row:
            return None
        return row[0], row[1]
    finally:
        conn.close()


@app.get("/files/{sha256_hex}")
def get_file(sha256_hex: str, download: int = Query(default=0)):
    rec = find_doc_by_sha256(sha256_hex)
    if not rec:
        raise HTTPException(status_code=404, detail="unknown sha256")
    rel, filename = rec
    full = resolve_safe_inbound(rel)
    # inline open by default, download if ?download=1
    if download:
        return FileResponse(str(full), filename=filename, media_type="application/octet-stream")
    return FileResponse(str(full), filename=filename)


# ---------------- OpenAI-compatible endpoints for Open WebUI ----------------
class OAChatMessage(BaseModel):
    role: str
    content: str


class OAChatRequest(BaseModel):
    model: Optional[str] = None
    messages: List[OAChatMessage]
    temperature: Optional[float] = None
    stream: Optional[bool] = False

    class Config:
        extra = "allow"


@app.get("/v1/models")
def v1_models():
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
    # Extract latest user question
    question = ""
    raw_messages = [{"role": m.role, "content": m.content} for m in (req.messages or [])]

    for m in reversed(raw_messages):
        if m["role"] == "user" and (m["content"] or "").strip():
            question = m["content"].strip()
            break
    if not question:
        return JSONResponse(status_code=400, content={"error": {"message": "No user question in messages"}})

    controls = parse_rag_controls(raw_messages)

    top_k = int(controls["top_k"])
    max_chars = int(controls["max_chars"])
    min_score = float(controls["min_score"])
    debug = bool(controls["debug"])
    do_dedup = bool(controls["dedup"])
    multistep = bool(controls["multistep"])

    # temperature: request overrides default, system rag.temperature overrides request
    temperature = LLM_TEMPERATURE_DEFAULT
    if req.temperature is not None:
        try:
            temperature = float(req.temperature)
        except Exception:
            pass
    if controls["temperature_override"] >= 0.0:
        temperature = float(controls["temperature_override"])
    temperature = max(0.0, min(2.0, temperature))

    # multistep: rewrite query
    query_for_search = question
    if multistep:
        query_for_search = await rewrite_question(question, temperature=temperature)

    vec = embed_query(query_for_search)
    hits = qdrant_search(vec, top_k=top_k)

    hits = filter_hits(hits, min_score=min_score)
    if do_dedup:
        hits = dedup_hits(hits)

    context = build_context(hits, max_chars=max_chars)

    # build LLM messages
    messages = [
        {"role": "system", "content": SYSTEM_RAG},
        {"role": "user", "content": f"Вопрос:\n{question}\n\nКонтекст из документов:\n{context}\n\nОтвет:"},
    ]
    answer = await call_llama(messages, temperature=temperature)

    sources_md = format_sources_md(hits[:top_k], debug=debug)
    if sources_md:
        answer = answer.rstrip() + sources_md

    return {
        "id": "chatcmpl-local",
        "object": "chat.completion",
        "created": 0,
        "model": req.model or "rag-proxy",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


# ---------------- Admin UI + API ----------------
ADMIN_HTML = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8"/>
  <title>RAG Admin</title>
  <style>
    body { font-family: Arial, sans-serif; margin: 16px; }
    .row { display:flex; gap:12px; flex-wrap: wrap; align-items: center; }
    button { padding: 8px 12px; cursor:pointer; }
    input { padding: 6px 8px; }
    table { border-collapse: collapse; width:100%; margin-top: 14px; }
    th, td { border: 1px solid #ddd; padding: 8px; font-size: 14px; }
    th { background:#f3f3f3; text-align:left; }
    .muted { color:#666; font-size: 12px; }
    .ok { color: #0a7; }
    .bad { color: #c33; }
    .box { border:1px solid #ddd; padding: 12px; border-radius: 8px; margin-top: 12px; }
  </style>
</head>
<body>
  <h2>RAG Admin</h2>
  <div class="muted">Если ADMIN_TOKEN задан — добавь заголовок X-Admin-Token в запросах (для UI проще открыть через curl/Swagger).</div>

  <div class="box">
    <div class="row">
      <button onclick="cmd('INGEST_ONCE')">Проиндексировать (1 проход)</button>
      <button onclick="cmd('PAUSE')">Пауза worker</button>
      <button onclick="cmd('RESUME')">Продолжить worker</button>
      <button onclick="clearQdrant()">Очистить Qdrant (collection)</button>
      <button onclick="refresh()">Обновить</button>
    </div>
  </div>

  <div class="box" id="statsBox"></div>

  <div class="box">
    <div class="row">
      <input id="q" placeholder="поиск по пути/имени" style="min-width:280px"/>
      <select id="status">
        <option value="">любой статус</option>
        <option value="DONE">DONE</option>
        <option value="NEW">NEW</option>
        <option value="PARSED">PARSED</option>
        <option value="CHUNKED">CHUNKED</option>
        <option value="FAILED_PARSE">FAILED_PARSE</option>
        <option value="FAILED_CHUNKING">FAILED_CHUNKING</option>
        <option value="FAILED_EMBED">FAILED_EMBED</option>
        <option value="SKIPPED_EMPTY">SKIPPED_EMPTY</option>
        <option value="SKIPPED_UNSUPPORTED">SKIPPED_UNSUPPORTED</option>
        <option value="SKIPPED_TOO_LARGE">SKIPPED_TOO_LARGE</option>
      </select>
      <button onclick="loadDocs()">Показать документы</button>
    </div>

    <table>
      <thead>
        <tr>
          <th>path</th><th>status</th><th>size</th><th>updated</th><th>error</th><th>actions</th>
        </tr>
      </thead>
      <tbody id="docs"></tbody>
    </table>
  </div>

<script>
async function api(path, opts={}) {
  const r = await fetch(path, Object.assign({headers: {"Content-Type":"application/json"}}, opts));
  const t = await r.text();
  let j = null;
  try { j = JSON.parse(t); } catch(e) {}
  if (!r.ok) throw new Error((j && j.detail) ? j.detail : t);
  return j;
}

async function refresh() {
  try {
    const s = await api('/admin/api/stats');
    const ok = '<span class="ok">OK</span>';
    document.getElementById('statsBox').innerHTML =
      '<div><b>Docs:</b> ' + (s.docs_total||0) +
      ' | <b>Qdrant points:</b> ' + (s.qdrant_points||0) +
      ' | <b>Worker paused:</b> ' + (s.worker_paused ? 'YES' : 'NO') +
      '</div><pre class="muted">'+ JSON.stringify(s.status_counts, null, 2) + '</pre>';
  } catch(e) {
    document.getElementById('statsBox').innerHTML = '<span class="bad">'+e.message+'</span>';
  }
}

async function loadDocs() {
  const q = document.getElementById('q').value || '';
  const st = document.getElementById('status').value || '';
  const url = '/admin/api/docs?q=' + encodeURIComponent(q) + '&status=' + encodeURIComponent(st) + '&limit=200';
  const tbody = document.getElementById('docs');
  tbody.innerHTML = '';
  try {
    const rows = await api(url);
    for (const d of rows.items) {
      const tr = document.createElement('tr');
      tr.innerHTML =
        '<td>'+escapeHtml(d.relative_path)+'</td>'+
        '<td>'+escapeHtml(d.status)+'</td>'+
        '<td>'+escapeHtml(String(d.size_bytes||""))+'</td>'+
        '<td>'+escapeHtml(d.updated_at||"")+'</td>'+
        '<td class="muted">'+escapeHtml(d.error||"")+'</td>'+
        '<td><button onclick="reindex(\\''+jsEsc(d.relative_path)+'\\')">reindex</button></td>';
      tbody.appendChild(tr);
    }
  } catch(e) {
    tbody.innerHTML = '<tr><td colspan="6" class="bad">'+escapeHtml(e.message)+'</td></tr>';
  }
}

async function reindex(path) {
  try {
    await api('/admin/api/reindex', {method:'POST', body: JSON.stringify({relative_path: path})});
    await refresh();
    await loadDocs();
  } catch(e) { alert(e.message); }
}

async function cmd(name) {
  try {
    await api('/admin/api/command', {method:'POST', body: JSON.stringify({cmd: name})});
    await refresh();
  } catch(e) { alert(e.message); }
}

async function clearQdrant() {
  if (!confirm('Точно очистить коллекцию Qdrant?')) return;
  try {
    await api('/admin/api/qdrant/clear', {method:'POST', body: JSON.stringify({force: 1})});
    await refresh();
  } catch(e) { alert(e.message); }
}

function escapeHtml(s) {
  return String(s||"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
}
function jsEsc(s){ return String(s||"").replaceAll("\\\\","\\\\\\\\").replaceAll("'","\\\\'"); }

refresh();
loadDocs();
</script>
</body>
</html>
"""


@app.get("/admin", response_class=HTMLResponse)
def admin_page(x_admin_token: Optional[str] = Header(default=None)):
    require_admin(x_admin_token)
    return ADMIN_HTML


@app.get("/admin/api/stats")
def admin_stats(x_admin_token: Optional[str] = Header(default=None)):
    require_admin(x_admin_token)
    conn = db_conn()
    ensure_admin_schema(conn)

    # documents stats
    rows = []
    if SQLITE_PATH.exists():
        try:
            rows = conn.execute("SELECT status, COUNT(*) FROM documents GROUP BY status").fetchall()
        except Exception:
            rows = []
    status_counts = {r[0]: int(r[1]) for r in rows} if rows else {}

    docs_total = 0
    try:
        docs_total = int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])
    except Exception:
        docs_total = 0

    # paused
    worker_paused = False
    try:
        row = conn.execute("SELECT value FROM settings WHERE key='worker_paused'").fetchone()
        if row and str(row[0]).strip() in ("1", "true", "yes", "on"):
            worker_paused = True
    except Exception:
        pass

    # qdrant points (approx)
    qdrant_points = 0
    try:
        info = _qdrant.get_collection(QDRANT_COLLECTION)
        # points_count may be None depending on version/settings
        qdrant_points = int(getattr(info, "points_count", 0) or 0)
    except Exception:
        qdrant_points = 0

    conn.close()
    return {
        "docs_total": docs_total,
        "status_counts": status_counts,
        "qdrant_points": qdrant_points,
        "worker_paused": worker_paused,
        "collection": QDRANT_COLLECTION,
        "qdrant_url": QDRANT_URL,
        "sqlite_path": str(SQLITE_PATH),
    }


@app.get("/admin/api/docs")
def admin_docs(
    x_admin_token: Optional[str] = Header(default=None),
    status: str = Query(default=""),
    q: str = Query(default=""),
    limit: int = Query(default=200, ge=1, le=1000),
):
    require_admin(x_admin_token)
    conn = db_conn()
    ensure_admin_schema(conn)

    where = []
    args: List[Any] = []
    if status:
        where.append("status=?")
        args.append(status)
    if q:
        where.append("(relative_path LIKE ? OR filename LIKE ?)")
        args.extend([f"%{q}%", f"%{q}%"])

    sql = "SELECT relative_path, filename, ext, size_bytes, sha256, status, error, updated_at FROM documents"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC LIMIT ?"
    args.append(int(limit))

    items = []
    try:
        for row in conn.execute(sql, args).fetchall():
            items.append(
                {
                    "relative_path": row[0],
                    "filename": row[1],
                    "ext": row[2],
                    "size_bytes": row[3],
                    "sha256": row[4],
                    "status": row[5],
                    "error": row[6],
                    "updated_at": row[7],
                }
            )
    except Exception:
        items = []

    conn.close()
    return {"items": items}


class ReindexReq(BaseModel):
    relative_path: str


@app.post("/admin/api/reindex")
def admin_reindex(req: ReindexReq, x_admin_token: Optional[str] = Header(default=None)):
    require_admin(x_admin_token)
    rel = (req.relative_path or "").strip().replace("\\", "/")
    if not rel:
        raise HTTPException(status_code=400, detail="relative_path required")
    enqueue_command("REINDEX_PATH", rel)
    return {"ok": True}


class CmdReq(BaseModel):
    cmd: str


@app.post("/admin/api/command")
def admin_command(req: CmdReq, x_admin_token: Optional[str] = Header(default=None)):
    require_admin(x_admin_token)
    cmd = (req.cmd or "").strip().upper()
    if cmd not in ("INGEST_ONCE", "PAUSE", "RESUME"):
        raise HTTPException(status_code=400, detail="unknown cmd")
    enqueue_command(cmd, None)
    return {"ok": True}


class ClearReq(BaseModel):
    force: int = 0


@app.post("/admin/api/qdrant/clear")
def admin_qdrant_clear(req: ClearReq, x_admin_token: Optional[str] = Header(default=None)):
    require_admin(x_admin_token)
    if int(req.force or 0) != 1:
        raise HTTPException(status_code=400, detail="set force=1")
    enqueue_command("CLEAR_COLLECTION", None)
    return {"ok": True}
