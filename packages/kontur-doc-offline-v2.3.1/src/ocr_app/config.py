from __future__ import annotations

import os
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("OCR_DATA_DIR", APP_ROOT / "data")).resolve()
WEB_DIR = APP_ROOT / "web"

MAX_UPLOAD_MB = int(os.getenv("OCR_MAX_UPLOAD_MB", "200"))
MAX_PAGES = int(os.getenv("OCR_MAX_PAGES", "500"))
DEFAULT_DPI = int(os.getenv("OCR_DPI", "144"))
ENGINE_NAME = os.getenv("OCR_ENGINE", "unlimited").strip().lower()
MODEL_PATH = Path(os.getenv("OCR_MODEL_PATH", "/models/Unlimited-OCR")).resolve()
MODEL_REVISION = os.getenv(
    "OCR_MODEL_REVISION", "07dea832e22aefee32ad281d4b80551282e1c168"
).strip()
DEVICE = os.getenv("OCR_DEVICE", "cuda:0").strip()
PHYSICAL_GPU_INDEX = os.getenv("OCR_PHYSICAL_GPU_INDEX", "0").strip()
MODEL_DTYPE = os.getenv("OCR_MODEL_DTYPE", "float16").strip().lower()
CUDA_MEMORY_LIMIT_MB = int(os.getenv("OCR_CUDA_MEMORY_LIMIT_MB", "0"))
MAX_LENGTH = int(os.getenv("OCR_MAX_LENGTH", "8192"))
BASE_SIZE = int(os.getenv("OCR_BASE_SIZE", "1024"))
IMAGE_SIZE = int(os.getenv("OCR_IMAGE_SIZE", "1024"))
CROP_MODE = os.getenv("OCR_CROP_MODE", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
PRELOAD_MODEL = os.getenv("OCR_PRELOAD_MODEL", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
SUMMARY_ENABLED = os.getenv("SUMMARY_ENABLED", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
SUMMARY_SERVICE_URL = os.getenv(
    "SUMMARY_SERVICE_URL", "http://summary-api:8090"
).strip().rstrip("/")
SUMMARY_REQUEST_TIMEOUT = int(os.getenv("SUMMARY_REQUEST_TIMEOUT", "15"))

PADDLE_PIPELINE_VERSION = os.getenv("PADDLE_PIPELINE_VERSION", "v1.6").strip()
PADDLE_DEVICE = os.getenv("PADDLE_DEVICE", "gpu:0").strip()
PADDLE_MODEL_PATH = Path(
    os.getenv("PADDLE_MODEL_PATH", "/models/PaddleOCR-VL-1.6")
).resolve()
PADDLE_LAYOUT_MODEL_PATH = Path(
    os.getenv("PADDLE_LAYOUT_MODEL_PATH", "/models/PP-DocLayoutV3_safetensors")
).resolve()
PADDLE_MODEL_REVISION = os.getenv(
    "PADDLE_MODEL_REVISION", "cdc88f5feff0e4079e75863205053a68358e52f7"
).strip()
PADDLE_LAYOUT_MODEL_REVISION = os.getenv(
    "PADDLE_LAYOUT_MODEL_REVISION", "97d101e6db2642e162a1d05392d1b0231c91033e"
).strip()


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
