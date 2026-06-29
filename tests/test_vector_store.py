import uuid

import numpy as np

from app.db import Database
from app.vector_store import SqliteVectorStore


def test_sqlite_vector_store_returns_best_match(tmp_path):
    db = Database(tmp_path / "rag.sqlite3")
    document_id = str(uuid.uuid4())
    db.create_document(document_id, "notes.txt", tmp_path / "notes.txt", "text/plain", 20)
    chunks = [
        {
            "id": str(uuid.uuid4()),
            "document_id": document_id,
            "chunk_index": 0,
            "text": "alpha topic",
            "metadata": {"section": 1},
        },
        {
            "id": str(uuid.uuid4()),
            "document_id": document_id,
            "chunk_index": 1,
            "text": "beta topic",
            "metadata": {"section": 1},
        },
    ]
    db.add_chunks(chunks)
    store = SqliteVectorStore(db)
    vectors = np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    store.upsert(chunks, vectors)

    results = store.search(np.asarray([0.9, 0.1], dtype=np.float32), top_k=1)

    assert results[0]["text"] == "alpha topic"
    assert results[0]["filename"] == "notes.txt"
