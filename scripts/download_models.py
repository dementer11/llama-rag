from __future__ import annotations

import argparse
from pathlib import Path

from huggingface_hub import snapshot_download


DEFAULT_EMBEDDING = "BAAI/bge-m3"
DEFAULT_RERANKER = "BAAI/bge-reranker-v2-m3"
DEFAULT_LLM = "Qwen/Qwen2.5-7B-Instruct-AWQ"


def download(repo_id: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=repo_id, local_dir=target, local_dir_use_symlinks=False)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--embeddings", action="store_true", help="Download bge-m3 embeddings")
    parser.add_argument("--reranker", action="store_true", help="Download bge-reranker-v2-m3")
    parser.add_argument("--llm", action="store_true", help="Download Qwen2.5 7B AWQ")
    parser.add_argument("--all", action="store_true", help="Download all default models")
    parser.add_argument("--models-dir", default="models")
    args = parser.parse_args()

    models_dir = Path(args.models_dir)
    if args.all or args.embeddings:
        download(DEFAULT_EMBEDDING, models_dir / "bge-m3")
    if args.all or args.reranker:
        download(DEFAULT_RERANKER, models_dir / "bge-reranker-v2-m3")
    if args.all or args.llm:
        download(DEFAULT_LLM, models_dir / "qwen2.5-7b-instruct-awq")


if __name__ == "__main__":
    main()

