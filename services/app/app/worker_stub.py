import os
import time
import json
import hashlib
import sqlite3
from pathlib import Path
from datetime import datetime
from uuid import uuid5, UUID
from typing import List, Dict, Any, Optional, Tuple

import httpx
from docx import Document as DocxDocument
from pypdf import PdfReader

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from fastembed import TextEmbedding


# ---------------- Paths / Config ----------------
INBOUND_ROOT = Path(os.getenv("INBOUND_ROOT", "/data/inbound"))
SQLITE_PATH = Path(os.getenv("METADATA_DB_PATH", "/state/metadata/metadata.sqlite"))

PROCESSED_TEXT_DIR = Path(os.getenv("PROCESSED_TEXT_DIR", "/state/processed_text"))
CHUNKS_DIR = Path(os.getenv("CHUNKS_DIR", "/state/chunks"))

ALLOW_EXT = {".pdf", ".docx", ".txt", ".md"}

MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(200 * 1024 * 1024)))

SCAN_INTERVAL_SEC = float(os.getenv("SCAN_INTERVAL_SEC", "2"))

PARSE_BATCH_SIZE = int(os.getenv("PARSE_BATCH_SIZE", "25"))
CHUNK_BATCH_SIZE = int(os.getenv("CHUNK_BATCH_SIZE", "5"))

# Worker control
WORKER_MODE = os.getenv("WORKER_MODE", "loop").strip().lower()  # loop | once
WORKER_PAUSED = os.getenv("WORKER_PAUSED", "0").strip() in ("1", "true", "yes", "on")

# Chunker control
CHUNKER_MODE = os.getenv("CHUNKER_MODE", "llm").strip().lower()  # llm | simple (hybrid later)
SIMPLE_CHUNK_SIZE = int(os.getenv("SIMPLE_CHUNK_SIZE", "1200"))
SIMPLE_CHUNK_OVERLAP = int(os.getenv("SIMPLE_CHUNK_OVERLAP", "120"))

LLAMA_BASE_URL = os.getenv("LLAMA_BASE_URL", "http://host.docker.internal:8080").rstrip("/")
LLAMA_MODEL = os.getenv("LLAMA_MODEL", "").strip()
LLM_TIMEOUT_SEC = float(os.getenv("LLM_TIMEOUT_SEC", "120"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))

QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333").rstrip("/")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs").strip()

EMBED_MODEL_NAME = os.getenv("EMBED_MODEL_NAME", "intfloat/multilingual-e5-small").strip()
EMBED_CACHE_DIR = Path(os.getenv("EMBED_CACHE_DIR", "/models/embeddings"))
EMBED_CHUNK_BATCH = int(os.getenv("EMBED_CHUNK_BATCH", "64"))
QDRANT_UPSERT_BATCH = int(os.getenv("QDRANT_UPSERT_BATCH", "128"))

# Header/footer dedup tuning (can override via env)
DEDUP_MIN_REPEAT = int(os.getenv("DEDUP_MIN_REPEAT", "3"))
DEDUP_MAX_LINE_LEN = int(os.getenv("DEDUP_MAX_LINE_LEN", "180"))
DEDUP_PDF_MIN_PAGE_FRACTION = float(os.getenv("DEDUP_PDF_MIN_PAGE_FRACTION", "0.4"))

# For stable UUID point IDs
NAMESPACE_UUID = UUID("12345678-1234-5678-1234-567812345678")


# ---------------- Utils ----------------
def utc_now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def ensure_dirs():
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    INBOUND_ROOT.mkdir(parents=True, exist_ok=True)
    PROCESSED_TEXT_DIR.mkdir(parents=True, exist_ok=True)
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    EMBED_CACHE_DIR.mkdir(parents=True, exist_ok=True)


# ---------------- SQLite metadata ----------------
def connect_db() -> sqlite3.Connection:
    # Windows + Docker bind mount: WAL часто даёт disk I/O error → используем DELETE
    conn = sqlite3.connect(str(SQLITE_PATH), timeout=30)
    conn.row_factory = sqlite3.Row  # <-- ВАЖНО: чтобы row["col"] работало
    conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute("PRAGMA synchronous=FULL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    return conn


def ensure_schema(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            relative_path TEXT NOT NULL UNIQUE,
            filename TEXT NOT NULL,
            ext TEXT NOT NULL,
            size_bytes INTEGER,
            sha256 TEXT,
            status TEXT NOT NULL,
            error TEXT,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);")

    # Commands table (admin -> worker)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            command TEXT NOT NULL,
            args_json TEXT,
            status TEXT NOT NULL,          -- NEW | RUNNING | DONE | FAILED
            result TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_commands_status ON commands(status);")
    conn.commit()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def upsert_doc(conn, relative_path, filename, ext, size_bytes, sha256, status, error):
    conn.execute(
        """
        INSERT INTO documents(relative_path, filename, ext, size_bytes, sha256, status, error, updated_at)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(relative_path) DO UPDATE SET
            filename=excluded.filename,
            ext=excluded.ext,
            size_bytes=excluded.size_bytes,
            sha256=excluded.sha256,
            status=excluded.status,
            error=excluded.error,
            updated_at=excluded.updated_at
        """,
        (
            relative_path,
            filename,
            ext,
            size_bytes,
            sha256,
            status,
            error,
            utc_now_iso(),
        ),
    )


def set_status(conn: sqlite3.Connection, relative_path: str, status: str, error: str = None):
    conn.execute(
        "UPDATE documents SET status=?, error=?, updated_at=? WHERE relative_path=?",
        (status, error, utc_now_iso(), relative_path),
    )


# ---------------- Commands ----------------
def _cmd_set(conn: sqlite3.Connection, cmd_id: int, status: str, result: str = None):
    conn.execute(
        "UPDATE commands SET status=?, result=?, updated_at=? WHERE id=?",
        (status, result, utc_now_iso(), cmd_id),
    )


def fetch_next_command(conn: sqlite3.Connection) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM commands WHERE status='NEW' ORDER BY id ASC LIMIT 1"
    ).fetchone()


def parse_args(row: sqlite3.Row) -> dict:
    s = row["args_json"]
    if not s:
        return {}
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


# ---------------- Scan inbound ----------------
def scan_once(conn: sqlite3.Connection) -> dict:
    stats = {
        "seen": 0,
        "supported": 0,
        "new_or_updated": 0,
        "skipped_unsupported": 0,
        "skipped_too_large": 0,
        "failed": 0,
    }

    for path in INBOUND_ROOT.rglob("*"):
        if not path.is_file():
            continue

        stats["seen"] += 1
        rel = str(path.relative_to(INBOUND_ROOT))
        ext = path.suffix.lower()
        filename = path.name

        if ext not in ALLOW_EXT:
            stats["skipped_unsupported"] += 1
            try:
                size = path.stat().st_size
            except Exception:
                size = None
            upsert_doc(conn, rel, filename, ext or "", size, None, "SKIPPED_UNSUPPORTED", "unsupported extension")
            continue

        stats["supported"] += 1

        try:
            size_bytes = path.stat().st_size
        except Exception as e:
            stats["failed"] += 1
            upsert_doc(conn, rel, filename, ext, None, None, "FAILED_STAT", repr(e))
            continue

        if size_bytes > MAX_FILE_BYTES:
            stats["skipped_too_large"] += 1
            upsert_doc(conn, rel, filename, ext, size_bytes, None, "SKIPPED_TOO_LARGE", f"file too large: {size_bytes} bytes")
            continue

        try:
            digest = sha256_file(path)
        except Exception as e:
            stats["failed"] += 1
            upsert_doc(conn, rel, filename, ext, size_bytes, None, "FAILED_READ", repr(e))
            continue

        row = conn.execute(
            "SELECT sha256, status FROM documents WHERE relative_path=?",
            (rel,),
        ).fetchone()

        if row:
            old_sha, old_status = row["sha256"], row["status"]
            if old_sha == digest and old_status in ("PARSED", "CHUNKED", "DONE"):
                continue

        upsert_doc(conn, rel, filename, ext, size_bytes, digest, "NEW", None)
        stats["new_or_updated"] += 1

    conn.commit()
    return stats


# ---------------- Text normalization + dedup ----------------
def normalize_text(t: str) -> str:
    t = (t or "").replace("\x00", "")
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    while "\n\n\n" in t:
        t = t.replace("\n\n\n", "\n\n")
    return t.strip()


def _line_key(line: str) -> str:
    line = " ".join(line.strip().split())
    return line.lower()


def remove_repeated_lines(text: str, min_repeat: int = DEDUP_MIN_REPEAT, max_line_len: int = DEDUP_MAX_LINE_LEN) -> str:
    lines = (text or "").split("\n")
    freq: Dict[str, int] = {}
    for ln in lines:
        raw = ln.strip()
        if not raw or len(raw) > max_line_len:
            continue
        k = _line_key(raw)
        if k:
            freq[k] = freq.get(k, 0) + 1

    bad = {k for k, c in freq.items() if c >= min_repeat}
    if not bad:
        return text

    out_lines = []
    for ln in lines:
        raw = ln.strip()
        if not raw:
            out_lines.append(ln)
            continue
        if len(raw) <= max_line_len and _line_key(raw) in bad:
            continue
        out_lines.append(ln)

    return "\n".join(out_lines)


def remove_common_pdf_headers_footers(pages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not pages or len(pages) < 3:
        return pages

    per_line_pagecount: Dict[str, int] = {}
    n_pages = len(pages)

    for p in pages:
        lines = normalize_text(p.get("text", "")).split("\n")
        head = lines[:10]
        tail = lines[-10:] if len(lines) > 10 else lines
        cand = [x.strip() for x in (head + tail) if x.strip()]
        seen = set()
        for ln in cand:
            if len(ln) > DEDUP_MAX_LINE_LEN:
                continue
            k = _line_key(ln)
            if k and k not in seen:
                per_line_pagecount[k] = per_line_pagecount.get(k, 0) + 1
                seen.add(k)

    threshold = max(2, int(n_pages * DEDUP_PDF_MIN_PAGE_FRACTION))
    common = {k for k, c in per_line_pagecount.items() if c >= threshold}
    if not common:
        return pages

    cleaned = []
    for p in pages:
        lines = normalize_text(p.get("text", "")).split("\n")
        out = []
        for ln in lines:
            raw = ln.strip()
            if not raw:
                out.append(ln)
                continue
            if len(raw) <= DEDUP_MAX_LINE_LEN and _line_key(raw) in common:
                continue
            out.append(ln)
        cleaned.append({"page": int(p.get("page", 0) or 0), "text": "\n".join(out).strip()})
    return cleaned


# ---------------- Parsers ----------------
def parse_txt(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="strict")
    except Exception:
        return path.read_text(encoding="cp1251", errors="replace")


def parse_docx(path: Path) -> str:
    doc = DocxDocument(str(path))
    parts = []
    for p in doc.paragraphs:
        if p.text:
            parts.append(p.text)
    return "\n".join(parts)


def parse_pdf_pages(path: Path) -> List[Dict[str, Any]]:
    reader = PdfReader(str(path))
    pages: List[Dict[str, Any]] = []
    for i, page in enumerate(reader.pages, start=1):
        txt = page.extract_text() or ""
        if txt.strip():
            pages.append({"page": i, "text": txt})
    return pages


def parse_file(full_path: Path, ext: str):
    if ext in (".txt", ".md"):
        return parse_txt(full_path)
    if ext == ".docx":
        return parse_docx(full_path)
    if ext == ".pdf":
        return parse_pdf_pages(full_path)
    raise ValueError(f"unsupported ext for parse: {ext}")


def save_parsed_text(sha256_hex: str, text: str) -> Path:
    out = PROCESSED_TEXT_DIR / f"{sha256_hex}.txt"
    out.write_text(text, encoding="utf-8", errors="replace")
    return out


def save_pdf_pages(sha256_hex: str, pages: List[Dict[str, Any]]) -> Path:
    out = PROCESSED_TEXT_DIR / f"{sha256_hex}.pages.json"
    out.write_text(json.dumps(pages, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def load_pdf_pages(sha256_hex: str) -> Optional[List[Dict[str, Any]]]:
    p = PROCESSED_TEXT_DIR / f"{sha256_hex}.pages.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else None
    except Exception:
        return None


# ---------------- Pipeline: parse batch ----------------
def fetch_batch(conn: sqlite3.Connection, status: str, limit: int):
    return conn.execute(
        "SELECT relative_path, ext, sha256 FROM documents WHERE status=? ORDER BY updated_at ASC LIMIT ?",
        (status, limit),
    ).fetchall()


def parse_batch(conn: sqlite3.Connection) -> dict:
    stats = {"parsed": 0, "failed_parse": 0, "empty": 0}
    batch = fetch_batch(conn, "NEW", PARSE_BATCH_SIZE)
    if not batch:
        return stats

    for row in batch:
        rel, ext, sha = row["relative_path"], row["ext"], row["sha256"]
        full_path = INBOUND_ROOT / rel
        if not full_path.exists():
            set_status(conn, rel, "FAILED_MISSING", "file missing")
            stats["failed_parse"] += 1
            continue

        try:
            raw = parse_file(full_path, ext)

            if ext == ".pdf":
                pages = raw
                pages = remove_common_pdf_headers_footers(pages)

                cleaned_pages = []
                for p in pages:
                    t = normalize_text(p.get("text", ""))
                    t = remove_repeated_lines(t)
                    if t.strip():
                        cleaned_pages.append({"page": int(p.get("page", 0) or 0), "text": t})
                pages = cleaned_pages

                save_pdf_pages(sha, pages)
                text = "\n\n".join(p["text"] for p in pages if p.get("text", "").strip())
            else:
                text = normalize_text(raw)
                text = remove_repeated_lines(text)

            text = normalize_text(text)
            if len(text) < 50:
                set_status(conn, rel, "SKIPPED_EMPTY", "extracted text too small")
                stats["empty"] += 1
                continue

            save_parsed_text(sha, text)
            set_status(conn, rel, "PARSED", None)
            stats["parsed"] += 1

        except Exception as e:
            set_status(conn, rel, "FAILED_PARSE", repr(e))
            stats["failed_parse"] += 1

    conn.commit()
    return stats


# ---------------- Chunking ----------------
CHUNKING_SYSTEM = "You are a document chunking engine. Return ONLY valid JSON. No markdown. No commentary."


def build_chunking_prompt(text: str, source_path: str) -> str:
    max_chars = 20000
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[TRUNCATED]\n"

    return (
        "Task: Split the document into semantic chunks for retrieval.\n"
        "Rules:\n"
        "1) Remove boilerplate headers/footers if repeated.\n"
        "2) Each chunk should be coherent and <= 1200 characters.\n"
        "3) Create titles if useful.\n"
        "4) Output strict JSON exactly in this schema:\n"
        "{\n"
        '  "source_path": "<string>",\n'
        '  "chunks": [\n'
        "    {\n"
        '      "chunk_id": <int>,\n'
        '      "title": "<string>",\n'
        '      "text": "<string>"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "5) chunk_id must start at 1 and increment by 1.\n"
        "6) Do not include empty chunks.\n"
        "7) Ensure JSON is valid.\n"
        "\n"
        f"source_path: {source_path}\n"
        "\n"
        "DOCUMENT:\n"
        "-----\n"
        f"{text}\n"
        "-----\n"
    )


def json_loads_strict(s: str) -> dict:
    s = (s or "").strip()
    if s.startswith("{") and s.endswith("}"):
        return json.loads(s)
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(s[start:end + 1])
    raise ValueError("No JSON object found in LLM output")


async def llama_chunk(text: str, source_path: str) -> dict:
    if not LLAMA_MODEL:
        raise RuntimeError("LLAMA_MODEL is not set in environment")

    url = f"{LLAMA_BASE_URL}/v1/chat/completions"
    payload = {
        "model": LLAMA_MODEL,
        "messages": [
            {"role": "system", "content": CHUNKING_SYSTEM},
            {"role": "user", "content": build_chunking_prompt(text, source_path)},
        ],
        "temperature": 0.2,
    }

    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SEC) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        data = r.json()

    content = data["choices"][0]["message"]["content"]
    return json_loads_strict(content)


def simple_chunk(text: str) -> dict:
    t = normalize_text(text)
    if not t:
        return {"chunks": []}

    chunks = []
    i = 0
    cid = 1
    while i < len(t):
        end = min(len(t), i + SIMPLE_CHUNK_SIZE)
        part = t[i:end].strip()
        if part:
            chunks.append({"chunk_id": cid, "title": "", "text": part})
            cid += 1
        i = end - SIMPLE_CHUNK_OVERLAP if end - SIMPLE_CHUNK_OVERLAP > i else end

    return {"chunks": chunks}


def save_chunks(sha256_hex: str, obj: dict) -> Path:
    out = CHUNKS_DIR / f"{sha256_hex}.json"
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def _norm_for_search(s: str) -> str:
    return " ".join((s or "").replace("\u00a0", " ").split()).lower()


def detect_page_for_chunk(chunk_text: str, pages: List[Dict[str, Any]]) -> Optional[int]:
    if not chunk_text or not pages:
        return None

    probe_raw = chunk_text.strip()
    if len(probe_raw) < 30:
        return None

    probe = probe_raw[:200]
    probe_n = _norm_for_search(probe)

    for p in pages:
        ptxt = p.get("text", "")
        if not ptxt:
            continue
        if probe in ptxt:
            return int(p.get("page", 0) or 0)
        if probe_n and probe_n in _norm_for_search(ptxt):
            return int(p.get("page", 0) or 0)

    return None


async def chunk_batch(conn: sqlite3.Connection) -> dict:
    stats = {"chunked": 0, "failed_chunk": 0}
    batch = fetch_batch(conn, "PARSED", CHUNK_BATCH_SIZE)
    if not batch:
        return stats

    for row in batch:
        rel, sha = row["relative_path"], row["sha256"]
        ext = row["ext"]

        text_path = PROCESSED_TEXT_DIR / f"{sha}.txt"
        if not text_path.exists():
            set_status(conn, rel, "FAILED_CHUNKING", "missing processed text")
            stats["failed_chunk"] += 1
            continue

        text = text_path.read_text(encoding="utf-8", errors="replace")
        text = normalize_text(remove_repeated_lines(normalize_text(text)))

        pages = load_pdf_pages(sha) if ext == ".pdf" else None

        last_err = None
        try:
            if CHUNKER_MODE == "simple":
                obj = {"source_path": rel, **simple_chunk(text)}
            else:
                # LLM mode
                for attempt in range(LLM_MAX_RETRIES + 1):
                    try:
                        obj = await llama_chunk(text, rel)
                        if "chunks" not in obj or not isinstance(obj["chunks"], list):
                            raise ValueError("Invalid schema: missing chunks[]")
                        last_err = None
                        break
                    except Exception as e:
                        last_err = repr(e)
                        if attempt < LLM_MAX_RETRIES:
                            continue

                if last_err:
                    raise RuntimeError(last_err)

            if pages and obj.get("chunks"):
                for c in obj["chunks"]:
                    ctext = (c.get("text") or "").strip()
                    page = detect_page_for_chunk(ctext, pages)
                    if page:
                        c["page"] = page

            save_chunks(sha, obj)
            set_status(conn, rel, "CHUNKED", None)
            stats["chunked"] += 1

        except Exception as e:
            set_status(conn, rel, "FAILED_CHUNKING", repr(e))
            stats["failed_chunk"] += 1

    conn.commit()
    return stats


# ---------------- Qdrant + Embeddings ----------------
def get_qdrant() -> QdrantClient:
    return QdrantClient(url=QDRANT_URL)


def ensure_collection(client: QdrantClient, vector_size: int):
    cols = client.get_collections().collections
    if any(c.name == QDRANT_COLLECTION for c in cols):
        return
    client.create_collection(
        collection_name=QDRANT_COLLECTION,
        vectors_config=qm.VectorParams(size=vector_size, distance=qm.Distance.COSINE),
    )


def point_id(sha256_hex: str, chunk_id: int) -> str:
    return str(uuid5(NAMESPACE_UUID, f"{sha256_hex}:{chunk_id}"))


def load_chunks(sha256_hex: str) -> dict:
    p = CHUNKS_DIR / f"{sha256_hex}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def embedder():
    return TextEmbedding(model_name=EMBED_MODEL_NAME, cache_dir=str(EMBED_CACHE_DIR))


def _vec_to_float_list(vec) -> List[float]:
    # fastembed может вернуть numpy.ndarray / numpy.float32 → qdrant-client (pydantic) падает на ValidationError
    if hasattr(vec, "tolist"):
        vec = vec.tolist()
    return [float(x) for x in vec]


def embed_and_upsert_doc(client: QdrantClient, emb: TextEmbedding, rel_path: str, sha256_hex: str) -> int:
    obj = load_chunks(sha256_hex)
    chunks = obj.get("chunks", [])
    if not chunks:
        return 0

    texts: List[str] = []
    metas: List[Tuple[int, str, str, Optional[int]]] = []

    for c in chunks:
        cid = int(c.get("chunk_id", 0) or 0)
        text = (c.get("text") or "").strip()
        title = (c.get("title") or "").strip()
        page = c.get("page", None)
        try:
            page = int(page) if page is not None else None
        except Exception:
            page = None

        if cid <= 0 or not text:
            continue

        texts.append(f"passage: {text}")
        metas.append((cid, title, text, page))

    if not texts:
        return 0

    vec0 = next(emb.embed(["passage: test"]))
    vector_size = len(vec0)
    ensure_collection(client, vector_size)

    total_upserted = 0

    for i in range(0, len(texts), EMBED_CHUNK_BATCH):
        t_batch = texts[i:i + EMBED_CHUNK_BATCH]
        m_batch = metas[i:i + EMBED_CHUNK_BATCH]

        vectors = list(emb.embed(t_batch))

        points = []
        for (cid, title, raw_text, page), vec in zip(m_batch, vectors):
            pid = point_id(sha256_hex, cid)
            payload = {
                "sha256": sha256_hex,
                "source_path": rel_path,
                "chunk_id": cid,
                "title": title,
                "text": raw_text,
            }
            if page:
                payload["page"] = page

            vec_list = _vec_to_float_list(vec)
            points.append(qm.PointStruct(id=pid, vector=vec_list, payload=payload))

        for j in range(0, len(points), QDRANT_UPSERT_BATCH):
            client.upsert(collection_name=QDRANT_COLLECTION, points=points[j:j + QDRANT_UPSERT_BATCH])

        total_upserted += len(points)

    return total_upserted


def embed_batch(conn: sqlite3.Connection, client: QdrantClient, emb: TextEmbedding) -> dict:
    stats = {"done": 0, "failed_embed": 0, "failed_qdrant": 0}
    batch = fetch_batch(conn, "CHUNKED", 5)
    if not batch:
        return stats

    for row in batch:
        rel, sha = row["relative_path"], row["sha256"]
        try:
            chunks_path = CHUNKS_DIR / f"{sha}.json"
            if not chunks_path.exists():
                set_status(conn, rel, "FAILED_EMBED", "missing chunks json")
                stats["failed_embed"] += 1
                continue

            upserted = embed_and_upsert_doc(client, emb, rel, sha)
            if upserted <= 0:
                set_status(conn, rel, "FAILED_EMBED", "no valid chunks to embed")
                stats["failed_embed"] += 1
                continue

            set_status(conn, rel, "DONE", None)
            stats["done"] += 1

        except Exception as e:
            msg = repr(e)
            if "qdrant" in msg.lower() or "connection" in msg.lower():
                set_status(conn, rel, "FAILED_QDRANT", msg)
                stats["failed_qdrant"] += 1
            else:
                set_status(conn, rel, "FAILED_EMBED", msg)
                stats["failed_embed"] += 1

    conn.commit()
    return stats


# ---------------- Admin command actions ----------------
def cmd_reindex_all(conn: sqlite3.Connection) -> str:
    conn.execute("UPDATE documents SET status='NEW', error=NULL, updated_at=?", (utc_now_iso(),))
    conn.commit()
    return "OK: all documents set to NEW"


def cmd_reindex_path(conn: sqlite3.Connection, rel_path: str) -> str:
    if not rel_path:
        raise ValueError("rel_path is required")
    row = conn.execute("SELECT relative_path FROM documents WHERE relative_path=?", (rel_path,)).fetchone()
    if not row:
        raise ValueError(f"document not found: {rel_path}")
    conn.execute("UPDATE documents SET status='NEW', error=NULL, updated_at=? WHERE relative_path=?", (utc_now_iso(), rel_path))
    conn.commit()
    return f"OK: {rel_path} set to NEW"


def cmd_pause_worker() -> str:
    global WORKER_PAUSED
    WORKER_PAUSED = True
    return "OK: worker paused"


def cmd_resume_worker() -> str:
    global WORKER_PAUSED
    WORKER_PAUSED = False
    return "OK: worker resumed"


def cmd_clear_qdrant(client: QdrantClient) -> str:
    cols = client.get_collections().collections
    if any(c.name == QDRANT_COLLECTION for c in cols):
        client.delete_collection(collection_name=QDRANT_COLLECTION)
    return f"OK: qdrant collection '{QDRANT_COLLECTION}' deleted"


def run_command(conn: sqlite3.Connection, client: QdrantClient, row: sqlite3.Row) -> str:
    cmd_id = int(row["id"])
    cmd = (row["command"] or "").strip().lower()
    args = parse_args(row)

    _cmd_set(conn, cmd_id, "RUNNING", None)
    conn.commit()

    try:
        if cmd == "reindex_all":
            res = cmd_reindex_all(conn)
        elif cmd == "reindex_path":
            res = cmd_reindex_path(conn, str(args.get("relative_path") or ""))
        elif cmd == "pause":
            res = cmd_pause_worker()
        elif cmd == "resume":
            res = cmd_resume_worker()
        elif cmd == "clear_qdrant":
            res = cmd_clear_qdrant(client)
        else:
            raise ValueError(f"unknown command: {cmd}")

        _cmd_set(conn, cmd_id, "DONE", res)
        conn.commit()
        return res

    except Exception as e:
        _cmd_set(conn, cmd_id, "FAILED", repr(e))
        conn.commit()
        raise


# ---------------- Summary ----------------
def print_summary(conn: sqlite3.Connection, scan_stats: dict, parse_stats: dict, chunk_stats: dict, embed_stats: dict):
    rows = conn.execute(
        "SELECT status, COUNT(*) as cnt FROM documents GROUP BY status ORDER BY cnt DESC"
    ).fetchall()

    print("\n=== ingest worker v5 (admin commands + scan/parse/dedup + chunk(page) + embed + qdrant) ===")
    print("time:", utc_now_iso())
    print("mode:", WORKER_MODE, "paused:", WORKER_PAUSED)
    print("chunker:", CHUNKER_MODE, "simple_size:", SIMPLE_CHUNK_SIZE, "overlap:", SIMPLE_CHUNK_OVERLAP)
    print("llama:", LLAMA_BASE_URL)
    print("llama_model:", LLAMA_MODEL)
    print("qdrant:", QDRANT_URL)
    print("collection:", QDRANT_COLLECTION)
    print("embed_model:", EMBED_MODEL_NAME)
    print("embed_cache:", str(EMBED_CACHE_DIR))
    print("dedup:", {"min_repeat": DEDUP_MIN_REPEAT, "max_line_len": DEDUP_MAX_LINE_LEN, "pdf_page_fraction": DEDUP_PDF_MIN_PAGE_FRACTION})
    print("last scan:", scan_stats)
    print("last parse:", parse_stats)
    print("last chunk:", chunk_stats)
    print("last embed:", embed_stats)
    print("totals by status:")
    for r in rows:
        print(f"  {r['status']}: {r['cnt']}")
    print("==========================================================\n", flush=True)


# ---------------- Main loop ----------------
def main():
    ensure_dirs()
    conn = connect_db()
    ensure_schema(conn)

    print("worker: ingest worker v5 started", flush=True)
    print("INBOUND_ROOT=", INBOUND_ROOT, flush=True)
    print("SQLITE_PATH=", SQLITE_PATH, flush=True)
    print("PROCESSED_TEXT_DIR=", PROCESSED_TEXT_DIR, flush=True)
    print("CHUNKS_DIR=", CHUNKS_DIR, flush=True)
    print("WORKER_MODE=", WORKER_MODE, flush=True)
    print("WORKER_PAUSED=", WORKER_PAUSED, flush=True)
    print("CHUNKER_MODE=", CHUNKER_MODE, flush=True)
    print("LLAMA_BASE_URL=", LLAMA_BASE_URL, flush=True)
    print("LLAMA_MODEL=", LLAMA_MODEL, flush=True)
    print("QDRANT_URL=", QDRANT_URL, flush=True)
    print("QDRANT_COLLECTION=", QDRANT_COLLECTION, flush=True)
    print("EMBED_MODEL_NAME=", EMBED_MODEL_NAME, flush=True)
    print("EMBED_CACHE_DIR=", EMBED_CACHE_DIR, flush=True)

    emb = embedder()
    client = get_qdrant()

    import asyncio

    def one_iteration() -> Tuple[dict, dict, dict, dict]:
        scan_stats = {"seen": 0, "supported": 0, "new_or_updated": 0, "skipped_unsupported": 0, "skipped_too_large": 0, "failed": 0}
        parse_stats = {"parsed": 0, "failed_parse": 0, "empty": 0}
        chunk_stats = {"chunked": 0, "failed_chunk": 0}
        embed_stats = {"done": 0, "failed_embed": 0, "failed_qdrant": 0}

        # 1) run one admin command if exists
        cmd_row = fetch_next_command(conn)
        if cmd_row is not None:
            try:
                res = run_command(conn, client, cmd_row)
                print("worker: command executed:", cmd_row["command"], "->", res, flush=True)
            except Exception as e:
                print("worker: command failed:", cmd_row["command"], repr(e), flush=True)

        # 2) if paused: do nothing else
        if WORKER_PAUSED:
            return scan_stats, parse_stats, chunk_stats, embed_stats

        # 3) normal pipeline
        try:
            scan_stats = scan_once(conn)
        except Exception as e:
            print("worker: scan error:", repr(e), flush=True)

        try:
            parse_stats = parse_batch(conn)
        except Exception as e:
            print("worker: parse error:", repr(e), flush=True)

        try:
            chunk_stats = asyncio.run(chunk_batch(conn))
        except Exception as e:
            print("worker: chunk error:", repr(e), flush=True)

        try:
            embed_stats = embed_batch(conn, client, emb)
        except Exception as e:
            print("worker: embed error:", repr(e), flush=True)

        return scan_stats, parse_stats, chunk_stats, embed_stats

    if WORKER_MODE == "once":
        scan_stats, parse_stats, chunk_stats, embed_stats = one_iteration()
        print_summary(conn, scan_stats, parse_stats, chunk_stats, embed_stats)
        return

    while True:
        scan_stats, parse_stats, chunk_stats, embed_stats = one_iteration()
        try:
            print_summary(conn, scan_stats, parse_stats, chunk_stats, embed_stats)
        except Exception:
            pass
        time.sleep(SCAN_INTERVAL_SEC)


if __name__ == "__main__":
    main()
