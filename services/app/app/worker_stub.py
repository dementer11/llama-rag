import os
import time
import json
import hashlib
import sqlite3
from pathlib import Path
from datetime import datetime
from uuid import uuid5, UUID

import httpx
from docx import Document as DocxDocument
from pypdf import PdfReader

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from fastembed import TextEmbedding

INBOUND_ROOT = Path(os.getenv("INBOUND_ROOT", "/data/inbound"))
SQLITE_PATH = Path(os.getenv("METADATA_DB_PATH", "/state/metadata/metadata.sqlite"))

PROCESSED_TEXT_DIR = Path(os.getenv("PROCESSED_TEXT_DIR", "/state/processed_text"))
CHUNKS_DIR = Path(os.getenv("CHUNKS_DIR", "/state/chunks"))

ALLOW_EXT = {".pdf", ".docx", ".txt", ".md"}

MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(200 * 1024 * 1024)))
SCAN_INTERVAL_SEC = int(os.getenv("SCAN_INTERVAL_SEC", "2"))

PARSE_BATCH_SIZE = int(os.getenv("PARSE_BATCH_SIZE", "25"))
CHUNK_BATCH_SIZE = int(os.getenv("CHUNK_BATCH_SIZE", "5"))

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

# Для стабильных UUID
NAMESPACE_UUID = UUID("12345678-1234-5678-1234-567812345678")


def utc_now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


def ensure_dirs():
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    INBOUND_ROOT.mkdir(parents=True, exist_ok=True)
    PROCESSED_TEXT_DIR.mkdir(parents=True, exist_ok=True)
    CHUNKS_DIR.mkdir(parents=True, exist_ok=True)
    EMBED_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(SQLITE_PATH))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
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
            old_sha, old_status = row
            if old_sha == digest and old_status in ("PARSED", "CHUNKED", "DONE"):
                continue

        upsert_doc(conn, rel, filename, ext, size_bytes, digest, "NEW", None)
        stats["new_or_updated"] += 1

    conn.commit()
    return stats


def normalize_text(t: str) -> str:
    t = t.replace("\x00", "")
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    while "\n\n\n" in t:
        t = t.replace("\n\n\n", "\n\n")
    return t.strip()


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


def parse_pdf(path: Path) -> str:
    reader = PdfReader(str(path))
    parts = []
    for page in reader.pages:
        txt = page.extract_text() or ""
        if txt.strip():
            parts.append(txt)
    return "\n\n".join(parts)


def parse_file(full_path: Path, ext: str) -> str:
    if ext in (".txt", ".md"):
        return parse_txt(full_path)
    if ext == ".docx":
        return parse_docx(full_path)
    if ext == ".pdf":
        return parse_pdf(full_path)
    raise ValueError(f"unsupported ext for parse: {ext}")


def save_parsed_text(sha256_hex: str, text: str) -> Path:
    out = PROCESSED_TEXT_DIR / f"{sha256_hex}.txt"
    out.write_text(text, encoding="utf-8", errors="replace")
    return out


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

    for rel, ext, sha in batch:
        full_path = INBOUND_ROOT / rel
        if not full_path.exists():
            set_status(conn, rel, "FAILED_MISSING", "file missing")
            stats["failed_parse"] += 1
            continue

        try:
            raw = parse_file(full_path, ext)
            text = normalize_text(raw)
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
    s = s.strip()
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


def save_chunks(sha256_hex: str, obj: dict) -> Path:
    out = CHUNKS_DIR / f"{sha256_hex}.json"
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


async def chunk_batch(conn: sqlite3.Connection) -> dict:
    stats = {"chunked": 0, "failed_chunk": 0}
    batch = fetch_batch(conn, "PARSED", CHUNK_BATCH_SIZE)
    if not batch:
        return stats

    for rel, _ext, sha in batch:
        text_path = PROCESSED_TEXT_DIR / f"{sha}.txt"
        if not text_path.exists():
            set_status(conn, rel, "FAILED_CHUNKING", "missing processed text")
            stats["failed_chunk"] += 1
            continue

        text = text_path.read_text(encoding="utf-8", errors="replace")
        last_err = None

        for attempt in range(LLM_MAX_RETRIES + 1):
            try:
                obj = await llama_chunk(text, rel)
                if "chunks" not in obj or not isinstance(obj["chunks"], list):
                    raise ValueError("Invalid schema: missing chunks[]")
                save_chunks(sha, obj)
                set_status(conn, rel, "CHUNKED", None)
                stats["chunked"] += 1
                last_err = None
                break
            except Exception as e:
                last_err = repr(e)
                if attempt < LLM_MAX_RETRIES:
                    continue

        if last_err:
            set_status(conn, rel, "FAILED_CHUNKING", last_err)
            stats["failed_chunk"] += 1

    conn.commit()
    return stats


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
    # fastembed сам кладёт модели в cache_dir (мы примонтировали ./models -> /models)
    return TextEmbedding(model_name=EMBED_MODEL_NAME, cache_dir=str(EMBED_CACHE_DIR))


def embed_and_upsert_doc(client: QdrantClient, emb: TextEmbedding, rel_path: str, sha256_hex: str) -> int:
    obj = load_chunks(sha256_hex)
    chunks = obj.get("chunks", [])
    if not chunks:
        return 0

    # готовим тексты
    texts = []
    metas = []
    for c in chunks:
        cid = int(c.get("chunk_id", 0) or 0)
        text = (c.get("text") or "").strip()
        title = (c.get("title") or "").strip()
        if cid <= 0 or not text:
            continue

        # Для e5 часто помогает префикс "passage: " (не обязательно, но полезно)
        # Оставим так, чтобы работало на RU/EN нормально:
        texts.append(f"passage: {text}")
        metas.append((cid, title, text))

    if not texts:
        return 0

    # посчитаем один embedding, чтобы узнать размер и создать коллекцию
    vec0 = next(emb.embed(["passage: test"]))
    vector_size = len(vec0)
    ensure_collection(client, vector_size)

    total_upserted = 0

    # эмбеддим батчами
    for i in range(0, len(texts), EMBED_CHUNK_BATCH):
        t_batch = texts[i:i + EMBED_CHUNK_BATCH]
        m_batch = metas[i:i + EMBED_CHUNK_BATCH]

        vectors = list(emb.embed(t_batch))  # list of lists[float]

        points = []
        for (cid, title, raw_text), vec in zip(m_batch, vectors):
            pid = point_id(sha256_hex, cid)
            payload = {
                "sha256": sha256_hex,
                "source_path": rel_path,
                "chunk_id": cid,
                "title": title,
                "text": raw_text,
            }
            points.append(qm.PointStruct(id=pid, vector=vec, payload=payload))

        # аплоад в qdrant батчами
        for j in range(0, len(points), QDRANT_UPSERT_BATCH):
            client.upsert(collection_name=QDRANT_COLLECTION, points=points[j:j + QDRANT_UPSERT_BATCH])

        total_upserted += len(points)

    return total_upserted


def embed_batch(conn: sqlite3.Connection, client: QdrantClient, emb: TextEmbedding) -> dict:
    stats = {"done": 0, "failed_embed": 0, "failed_qdrant": 0}
    batch = fetch_batch(conn, "CHUNKED", 5)  # по 5 документов за цикл, внутри документы батчатся
    if not batch:
        return stats

    for rel, _ext, sha in batch:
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
            # отличим qdrant ошибки от эмбеддинга грубо, по месту возникновения сложно — но для MVP ок
            msg = repr(e)
            if "qdrant" in msg.lower() or "connection" in msg.lower():
                set_status(conn, rel, "FAILED_QDRANT", msg)
                stats["failed_qdrant"] += 1
            else:
                set_status(conn, rel, "FAILED_EMBED", msg)
                stats["failed_embed"] += 1

    conn.commit()
    return stats


def print_summary(conn: sqlite3.Connection, scan_stats: dict, parse_stats: dict, chunk_stats: dict, embed_stats: dict):
    rows = conn.execute(
        "SELECT status, COUNT(*) FROM documents GROUP BY status ORDER BY COUNT(*) DESC"
    ).fetchall()

    print("\n=== ingest worker v4 (scan+parse+llm_chunk+embed+qdrant) ===")
    print("time:", utc_now_iso())
    print("llama:", LLAMA_BASE_URL)
    print("llama_model:", LLAMA_MODEL)
    print("qdrant:", QDRANT_URL)
    print("collection:", QDRANT_COLLECTION)
    print("embed_model:", EMBED_MODEL_NAME)
    print("embed_cache:", str(EMBED_CACHE_DIR))
    print("last scan:", scan_stats)
    print("last parse:", parse_stats)
    print("last chunk:", chunk_stats)
    print("last embed:", embed_stats)
    print("totals by status:")
    for status, cnt in rows:
        print(f"  {status}: {cnt}")
    print("==========================================================\n", flush=True)


def main():
    ensure_dirs()
    conn = connect_db()
    ensure_schema(conn)

    print("worker: ingest worker v4 started", flush=True)
    print("INBOUND_ROOT=", INBOUND_ROOT, flush=True)
    print("SQLITE_PATH=", SQLITE_PATH, flush=True)
    print("PROCESSED_TEXT_DIR=", PROCESSED_TEXT_DIR, flush=True)
    print("CHUNKS_DIR=", CHUNKS_DIR, flush=True)
    print("LLAMA_BASE_URL=", LLAMA_BASE_URL, flush=True)
    print("LLAMA_MODEL=", LLAMA_MODEL, flush=True)
    print("QDRANT_URL=", QDRANT_URL, flush=True)
    print("QDRANT_COLLECTION=", QDRANT_COLLECTION, flush=True)
    print("EMBED_MODEL_NAME=", EMBED_MODEL_NAME, flush=True)
    print("EMBED_CACHE_DIR=", EMBED_CACHE_DIR, flush=True)

    # инициализация эмбеддера + qdrant один раз
    emb = embedder()
    client = get_qdrant()

    import asyncio
    while True:
        scan_stats = {"seen": 0, "supported": 0, "new_or_updated": 0, "skipped_unsupported": 0, "skipped_too_large": 0, "failed": 0}
        parse_stats = {"parsed": 0, "failed_parse": 0, "empty": 0}
        chunk_stats = {"chunked": 0, "failed_chunk": 0}
        embed_stats = {"done": 0, "failed_embed": 0, "failed_qdrant": 0}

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

        try:
            print_summary(conn, scan_stats, parse_stats, chunk_stats, embed_stats)
        except Exception:
            pass

        time.sleep(SCAN_INTERVAL_SEC)


if __name__ == "__main__":
    main()
