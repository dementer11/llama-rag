from __future__ import annotations

import logging
from functools import cached_property

import numpy as np

logger = logging.getLogger(__name__)


class EmbeddingModel:
    def __init__(self, model_name: str, device: str = "cuda", batch_size: int = 16):
        self.model_name = model_name
        self.device = device
        self.batch_size = batch_size

    @cached_property
    def model(self):
        from sentence_transformers import SentenceTransformer

        logger.info("Loading embedding model %s on %s", self.model_name, self.device)
        return SentenceTransformer(self.model_name, device=self.device)

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        vectors = self.model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)

