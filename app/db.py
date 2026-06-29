from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    mime_type TEXT,
                    size_bytes INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    vector_blob BLOB,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_document_id ON chunks(document_id)")

    def create_document(
        self,
        document_id: str,
        filename: str,
        stored_path: Path,
        mime_type: str | None,
        size_bytes: int,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO documents
                (id, filename, stored_path, mime_type, size_bytes, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (document_id, filename, str(stored_path), mime_type, size_bytes, "processing", utc_now()),
            )

    def set_document_status(
        self,
        document_id: str,
        status: str,
        chunk_count: int = 0,
        error: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE documents
                SET status = ?, chunk_count = ?, error = ?
                WHERE id = ?
                """,
                (status, chunk_count, error, document_id),
            )

    def add_chunks(self, chunks: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO chunks
                (id, document_id, chunk_index, text, metadata_json, vector_blob, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        chunk["id"],
                        chunk["document_id"],
                        chunk["chunk_index"],
                        chunk["text"],
                        json.dumps(chunk["metadata"], ensure_ascii=False),
                        chunk.get("vector_blob"),
                        utc_now(),
                    )
                    for chunk in chunks
                ],
            )

    def update_chunk_vectors(self, vectors: dict[str, bytes]) -> None:
        with self.connect() as conn:
            conn.executemany(
                "UPDATE chunks SET vector_blob = ? WHERE id = ?",
                [(blob, chunk_id) for chunk_id, blob in vectors.items()],
            )

    def list_documents(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, filename, mime_type, size_bytes, status, chunk_count, error, created_at
                FROM documents
                ORDER BY created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        return dict(row) if row else None

    def delete_document(self, document_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))

    def get_chunks_by_ids(self, chunk_ids: list[str]) -> list[dict[str, Any]]:
        if not chunk_ids:
            return []
        placeholders = ",".join("?" for _ in chunk_ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.id, c.document_id, c.chunk_index, c.text, c.metadata_json, d.filename
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.id IN ({placeholders})
                """,
                chunk_ids,
            ).fetchall()
        by_id = {row["id"]: self._chunk_row_to_dict(row) for row in rows}
        return [by_id[chunk_id] for chunk_id in chunk_ids if chunk_id in by_id]

    def iter_vectors(self) -> Iterator[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.document_id, c.chunk_index, c.text, c.metadata_json, c.vector_blob, d.filename
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.vector_blob IS NOT NULL
                """
            ).fetchall()
        for row in rows:
            yield self._chunk_row_to_dict(row)

    @staticmethod
    def _chunk_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json"))
        return item

