from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Local RAG"
    data_dir: Path = Field(default=Path("data"))
    database_path: Path = Field(default=Path("data/rag.sqlite3"))
    vector_backend: str = Field(default="sqlite", pattern="^(sqlite|qdrant)$")

    embedding_model: str = "models/bge-m3"
    embedding_device: str = "cuda"
    embedding_batch_size: int = 16
    embedding_dimension: int | None = None

    qdrant_url: str = "http://qdrant:6333"
    qdrant_collection: str = "rag_chunks"

    reranker_model: str = "models/bge-reranker-v2-m3"
    reranker_device: str = "cuda"
    enable_reranker: bool = False

    llm_base_url: str = "http://vllm:8000/v1"
    llm_api_key: str = "local"
    llm_model: str = "Qwen/Qwen2.5-7B-Instruct-AWQ"
    enable_llm: bool = True
    llm_timeout_seconds: int = 120

    chunk_chars: int = 2800
    chunk_overlap: int = 350
    max_context_chars: int = 10000
    max_upload_mb: int = 200

    model_config = SettingsConfigDict(env_file=".env", env_prefix="RAG_", extra="ignore")

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.documents_dir.mkdir(parents=True, exist_ok=True)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    return settings
