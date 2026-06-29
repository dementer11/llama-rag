from __future__ import annotations

import struct
from abc import ABC, abstractmethod
from typing import Any

import numpy as np

from app.config import Settings
from app.db import Database


def vector_to_blob(vector: np.ndarray) -> bytes:
    vector = np.asarray(vector, dtype=np.float32)
    return struct.pack(f"{len(vector)}f", *vector)


def blob_to_vector(blob: bytes) -> np.ndarray:
    count = len(blob) // 4
    return np.asarray(struct.unpack(f"{count}f", blob), dtype=np.float32)


class VectorStore(ABC):
    @abstractmethod
    def upsert(self, chunks: list[dict[str, Any]], vectors: np.ndarray) -> None:
        raise NotImplementedError

    @abstractmethod
    def search(self, query_vector: np.ndarray, top_k: int) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def delete_document(self, document_id: str) -> None:
        raise NotImplementedError


class SqliteVectorStore(VectorStore):
    def __init__(self, db: Database):
        self.db = db

    def upsert(self, chunks: list[dict[str, Any]], vectors: np.ndarray) -> None:
        blobs = {chunk["id"]: vector_to_blob(vector) for chunk, vector in zip(chunks, vectors)}
        self.db.update_chunk_vectors(blobs)

    def search(self, query_vector: np.ndarray, top_k: int) -> list[dict[str, Any]]:
        query = np.asarray(query_vector, dtype=np.float32)
        scored: list[tuple[float, dict[str, Any]]] = []
        for chunk in self.db.iter_vectors():
            vector = blob_to_vector(chunk["vector_blob"])
            score = float(np.dot(query, vector))
            chunk.pop("vector_blob", None)
            scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [{**chunk, "score": score} for score, chunk in scored[:top_k]]

    def delete_document(self, document_id: str) -> None:
        return None


class QdrantVectorStore(VectorStore):
    def __init__(self, settings: Settings, db: Database, vector_size: int):
        from qdrant_client import QdrantClient
        from qdrant_client.models import Distance, VectorParams

        self.settings = settings
        self.db = db
        self.client = QdrantClient(url=settings.qdrant_url)
        collections = {item.name for item in self.client.get_collections().collections}
        if settings.qdrant_collection not in collections:
            self.client.create_collection(
                collection_name=settings.qdrant_collection,
                vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
            )

    def upsert(self, chunks: list[dict[str, Any]], vectors: np.ndarray) -> None:
        from qdrant_client.models import PointStruct

        points = [
            PointStruct(
                id=chunk["id"],
                vector=vector.tolist(),
                payload={
                    "document_id": chunk["document_id"],
                    "chunk_id": chunk["id"],
                    "chunk_index": chunk["chunk_index"],
                },
            )
            for chunk, vector in zip(chunks, vectors)
        ]
        self.client.upsert(collection_name=self.settings.qdrant_collection, points=points)

    def search(self, query_vector: np.ndarray, top_k: int) -> list[dict[str, Any]]:
        response = self.client.search(
            collection_name=self.settings.qdrant_collection,
            query_vector=query_vector.tolist(),
            limit=top_k,
        )
        chunk_ids = [str(point.payload["chunk_id"]) for point in response]
        chunks = self.db.get_chunks_by_ids(chunk_ids)
        score_by_id = {str(point.payload["chunk_id"]): float(point.score) for point in response}
        return [{**chunk, "score": score_by_id[chunk["id"]]} for chunk in chunks]

    def delete_document(self, document_id: str) -> None:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        self.client.delete(
            collection_name=self.settings.qdrant_collection,
            points_selector=Filter(
                must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))]
            ),
        )

