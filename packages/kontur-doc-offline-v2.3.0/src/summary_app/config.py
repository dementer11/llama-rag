from __future__ import annotations

import os
from pathlib import Path


DATA_DIR = Path(os.getenv("SUMMARY_DATA_DIR", "/data")).resolve()
LLM_URL = os.getenv("SUMMARY_LLM_URL", "http://summary-llm:8000").rstrip("/")
LLM_MODEL = os.getenv("SUMMARY_LLM_MODEL", "Qwen_Qwen3.5-4B-Q5_K_M.gguf")
LLM_DEVICE = os.getenv("SUMMARY_LLM_DEVICE", "cuda:0")
LLM_PHYSICAL_GPU_INDEX = os.getenv("SUMMARY_LLM_PHYSICAL_GPU_INDEX", "unknown")
LLM_TIMEOUT = int(os.getenv("SUMMARY_LLM_TIMEOUT", "900"))
CHUNK_CHARS = int(os.getenv("SUMMARY_CHUNK_CHARS", "8000"))
CHUNK_NOTE_TOKENS = int(os.getenv("SUMMARY_CHUNK_NOTE_TOKENS", "2200"))
EXECUTIVE_INPUT_CHARS = int(os.getenv("SUMMARY_EXECUTIVE_INPUT_CHARS", "24000"))
EXECUTIVE_TOKENS = int(os.getenv("SUMMARY_EXECUTIVE_TOKENS", "1200"))
MAX_SOURCE_CHARS = int(os.getenv("SUMMARY_MAX_SOURCE_CHARS", "3000000"))
LANGUAGE = os.getenv("SUMMARY_LANGUAGE", "ru")
FONT_PATH = Path(os.getenv("SUMMARY_FONT_PATH", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
BOLD_FONT_PATH = Path(os.getenv("SUMMARY_BOLD_FONT_PATH", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
