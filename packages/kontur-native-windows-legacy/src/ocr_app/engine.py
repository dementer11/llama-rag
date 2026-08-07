from __future__ import annotations

import ast
import html
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .config import (
    BASE_SIZE,
    CUDA_MEMORY_LIMIT_MB,
    CROP_MODE,
    DEVICE,
    ENGINE_NAME,
    IMAGE_SIZE,
    MAX_LENGTH,
    MODEL_DTYPE,
    MODEL_PATH,
    MODEL_REVISION,
    PADDLE_DEVICE,
    PADDLE_LAYOUT_MODEL_PATH,
    PADDLE_MODEL_PATH,
    PADDLE_MODEL_REVISION,
    PADDLE_PIPELINE_VERSION,
)


@dataclass
class OCRResult:
    blocks: list[dict[str, Any]]
    markdown: str


_MARKER_RE = re.compile(
    r"<\|ref\|>(?P<ref_label>.*?)<\|/ref\|>\s*"
    r"<\|det\|>(?P<ref_boxes>.*?)<\|/det\|>"
    r"|<\|det\|>\s*(?P<det_label>[A-Za-z_][\w -]*?)\s+"
    r"(?P<det_boxes>\[.*?)<\|/det\|>",
    re.DOTALL,
)
_ANY_MARKER_RE = re.compile(r"<\|(?:ref|det)\|>.*?<\|/(?:ref|det)\|>", re.DOTALL)
_LABELS = {
    "title": "doc_title",
    "sub_title": "paragraph_title",
    "subtitle": "paragraph_title",
    "paragraph": "text",
    "plain_text": "text",
    "list": "text",
    "header": "text",
    "footer": "text",
    "figure": "image",
}


def _plain_text(value: str) -> str:
    value = html.unescape(value or "")
    value = _ANY_MARKER_RE.sub(" ", value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"!\[[^]]*]\([^)]*\)", " ", value)
    value = re.sub(r"\[([^]]+)]\([^)]*\)", r"\1", value)
    value = re.sub(r"[`*_#>|~]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _boxes(value: str) -> list[list[float]]:
    try:
        parsed = ast.literal_eval(value.strip())
    except (ValueError, SyntaxError):
        return []
    if isinstance(parsed, (list, tuple)) and len(parsed) >= 4 and all(
        isinstance(point, (int, float)) for point in parsed[:4]
    ):
        parsed = [parsed]
    if not isinstance(parsed, (list, tuple)):
        return []
    result = []
    for box in parsed:
        if not isinstance(box, (list, tuple)) or len(box) < 4:
            continue
        if not all(isinstance(point, (int, float)) for point in box[:4]):
            continue
        x0, y0, x1, y1 = (max(0.0, min(999.0, float(point))) for point in box[:4])
        if x1 > x0 and y1 > y0:
            result.append([x0, y0, x1, y1])
    return result


def parse_unlimited_output(raw: str, width: int, height: int) -> OCRResult:
    """Convert Unlimited-OCR's 0..999 grounding markers to page pixel boxes."""
    matches = list(_MARKER_RE.finditer(raw or ""))
    blocks: list[dict[str, Any]] = []
    for marker_index, match in enumerate(matches):
        label = (match.group("ref_label") or match.group("det_label") or "text").strip()
        box_source = match.group("ref_boxes") or match.group("det_boxes") or ""
        next_start = matches[marker_index + 1].start() if marker_index + 1 < len(matches) else len(raw)
        content = raw[match.end() : next_start].strip()
        content = _ANY_MARKER_RE.sub("", content).strip()
        text = _plain_text(content)
        normalized_label = _LABELS.get(label.lower().replace("-", "_"), label.lower())
        for box in _boxes(box_source):
            x0, y0, x1, y1 = box
            blocks.append(
                {
                    "id": len(blocks),
                    "order": len(blocks) + 1,
                    "label": normalized_label or "text",
                    "bbox": [
                        round(x0 / 999 * width, 2),
                        round(y0 / 999 * height, 2),
                        round(x1 / 999 * width, 2),
                        round(y1 / 999 * height, 2),
                    ],
                    "content": content,
                    "text": text,
                }
            )

    markdown = _ANY_MARKER_RE.sub("", raw or "").strip()
    if markdown and not any(block.get("text") for block in blocks):
        blocks.append(
            {
                "id": len(blocks),
                "order": len(blocks) + 1,
                "label": "text",
                "bbox": [0.0, 0.0, float(width), float(height)],
                "content": markdown,
                "text": _plain_text(markdown),
            }
        )
    return OCRResult(blocks=blocks, markdown=markdown)


class UnlimitedOCREngine:
    model_name = "baidu/Unlimited-OCR"
    model_revision = MODEL_REVISION
    dtype = MODEL_DTYPE
    device = DEVICE
    pipeline = "document parsing"

    def __init__(self) -> None:
        self._model = None
        self._tokenizer = None
        self._torch = None
        self._lock = threading.Lock()
        self.state = "cold"
        self.error: str | None = None
        self.peak_gpu_mb: float | None = None

    def _load(self):
        with self._lock:
            if self._model is not None:
                return self._model, self._tokenizer, self._torch
            self.state = "loading"
            try:
                import torch
                from transformers import AutoModel, AutoTokenizer

                if not torch.cuda.is_available():
                    raise RuntimeError("CUDA недоступна: Unlimited-OCR требует NVIDIA GPU")
                if not MODEL_PATH.is_dir():
                    raise RuntimeError(f"Локальные веса не найдены: {MODEL_PATH}")
                dtype_by_name = {
                    "float16": torch.float16,
                    "fp16": torch.float16,
                    "bfloat16": torch.bfloat16,
                    "bf16": torch.bfloat16,
                }
                if MODEL_DTYPE not in dtype_by_name:
                    raise ValueError(f"Неподдерживаемый OCR_MODEL_DTYPE: {MODEL_DTYPE}")
                dtype = dtype_by_name[MODEL_DTYPE]
                _apply_cuda_limit(torch, DEVICE)
                major, _minor = torch.cuda.get_device_capability(DEVICE)
                if dtype is torch.bfloat16 and major < 8:
                    raise RuntimeError("BF16 не поддерживается этой GPU; для Tesla T4 используйте float16")

                tokenizer = AutoTokenizer.from_pretrained(
                    str(MODEL_PATH), trust_remote_code=True, local_files_only=True
                )
                model = AutoModel.from_pretrained(
                    str(MODEL_PATH),
                    trust_remote_code=True,
                    local_files_only=True,
                    use_safetensors=True,
                    dtype=dtype,
                    low_cpu_mem_usage=True,
                )
                model.eval().to(DEVICE)
                self._model = model
                self._tokenizer = tokenizer
                self._torch = torch
                self.state = "ready"
                return model, tokenizer, torch
            except Exception as exc:
                self.state = "error"
                self.error = f"{type(exc).__name__}: {exc}"
                raise

    def load(self) -> None:
        self._load()

    def recognize(
        self,
        image_path: Path,
        *,
        page_number: int,
        width: int,
        height: int,
        orientation: bool,
        unwarping: bool,
    ) -> OCRResult:
        del page_number, orientation, unwarping
        model, tokenizer, torch = self._load()
        with self._lock:
            torch.cuda.reset_peak_memory_stats(DEVICE)
            raw = model.infer(
                tokenizer,
                prompt="<image>document parsing.",
                image_file=str(image_path),
                output_path=str(image_path.parent),
                base_size=BASE_SIZE,
                image_size=IMAGE_SIZE,
                crop_mode=CROP_MODE,
                save_results=False,
                eval_mode=True,
                max_length=MAX_LENGTH,
                no_repeat_ngram_size=35,
                ngram_window=128,
                temperature=0.0,
            )
            torch.cuda.synchronize(DEVICE)
            self.peak_gpu_mb = round(torch.cuda.max_memory_allocated(DEVICE) / 1024**2, 1)
        if not isinstance(raw, str) or not raw.strip():
            raise RuntimeError("Unlimited-OCR не вернул текст")
        return parse_unlimited_output(raw, width, height)


def _apply_cuda_limit(torch: Any, device: str) -> None:
    if CUDA_MEMORY_LIMIT_MB <= 0:
        return
    total_mb = torch.cuda.get_device_properties(device).total_memory / 1024**2
    fraction = min(1.0, CUDA_MEMORY_LIMIT_MB / total_mb)
    torch.cuda.set_per_process_memory_fraction(fraction, device=device)


def _native(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_native(item) for item in value]
    if hasattr(value, "tolist"):
        return _native(value.tolist())
    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, TypeError):
            pass
    return value


def _result_mapping(result: Any) -> dict[str, Any]:
    candidates: list[Any] = []
    for attribute in ("json", "res"):
        if hasattr(result, attribute):
            candidate = getattr(result, attribute)
            try:
                candidate = candidate() if callable(candidate) else candidate
            except TypeError:
                continue
            candidates.append(candidate)
    if isinstance(result, Mapping):
        candidates.append(result)
    try:
        candidates.append(result["res"])
    except (KeyError, TypeError, AttributeError):
        pass

    for candidate in candidates:
        candidate = _native(candidate)
        if not isinstance(candidate, dict):
            continue
        if isinstance(candidate.get("res"), dict):
            candidate = candidate["res"]
        if "parsing_res_list" in candidate or "layout_det_res" in candidate:
            return candidate
    raise RuntimeError("PaddleOCR-VL вернул результат неизвестного формата")


class PaddleEngine:
    model_name = "PaddlePaddle/PaddleOCR-VL-1.6"
    model_revision = PADDLE_MODEL_REVISION
    dtype = MODEL_DTYPE
    device = PADDLE_DEVICE
    pipeline = PADDLE_PIPELINE_VERSION

    def __init__(self) -> None:
        self._pipeline = None
        self._torch = None
        self._lock = threading.Lock()
        self.state = "cold"
        self.error: str | None = None
        self.peak_gpu_mb: float | None = None

    def _load(self):
        with self._lock:
            if self._pipeline is not None:
                return self._pipeline, self._torch
            self.state = "loading"
            try:
                import torch
                from paddleocr import PaddleOCRVL

                use_cuda = PADDLE_DEVICE.lower().startswith(("gpu", "cuda"))
                if use_cuda and not torch.cuda.is_available():
                    raise RuntimeError("CUDA недоступна: PaddleOCR-VL требует NVIDIA GPU")
                for model_path in (PADDLE_MODEL_PATH, PADDLE_LAYOUT_MODEL_PATH):
                    if not model_path.is_dir():
                        raise RuntimeError(f"Локальные веса не найдены: {model_path}")
                if use_cuda:
                    _apply_cuda_limit(torch, "cuda:0")
                self._pipeline = PaddleOCRVL(
                    pipeline_version=PADDLE_PIPELINE_VERSION,
                    layout_detection_model_dir=str(PADDLE_LAYOUT_MODEL_PATH),
                    vl_rec_model_dir=str(PADDLE_MODEL_PATH),
                    device=PADDLE_DEVICE,
                    engine="transformers",
                    engine_config={
                        "dtype": MODEL_DTYPE if use_cuda else "float32",
                        "device_type": "cuda" if use_cuda else "cpu",
                        "device_id": 0,
                        # Transformers 5 has native PaddleOCR-VL support. The model
                        # snapshot also carries legacy remote code; enabling it would
                        # mix the old config class with the new native model class.
                        "trust_remote_code": False,
                        "attn_implementation": "eager",
                    },
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_queues=False,
                )
                self._torch = torch
                self.state = "ready"
                return self._pipeline, torch
            except Exception as exc:
                self.state = "error"
                self.error = f"{type(exc).__name__}: {exc}"
                raise

    def load(self) -> None:
        self._load()

    def recognize(
        self,
        image_path: Path,
        *,
        page_number: int,
        width: int,
        height: int,
        orientation: bool,
        unwarping: bool,
    ) -> OCRResult:
        del page_number, width, height
        pipeline, torch = self._load()
        use_cuda = PADDLE_DEVICE.lower().startswith(("gpu", "cuda"))
        with self._lock:
            if use_cuda:
                torch.cuda.reset_peak_memory_stats("cuda:0")
            output = pipeline.predict(
                str(image_path),
                use_doc_orientation_classify=orientation,
                use_doc_unwarping=unwarping,
            )
            try:
                result = next(iter(output))
            except StopIteration as exc:
                raise RuntimeError("PaddleOCR-VL не вернул результат") from exc
            if use_cuda:
                torch.cuda.synchronize("cuda:0")
                self.peak_gpu_mb = round(
                    torch.cuda.max_memory_allocated("cuda:0") / 1024**2, 1
                )
            else:
                self.peak_gpu_mb = 0.0

        mapping = _result_mapping(result)
        blocks: list[dict[str, Any]] = []
        markdown_parts: list[str] = []
        for index, raw in enumerate(mapping.get("parsing_res_list", [])):
            item = _native(raw)
            if not isinstance(item, dict):
                continue
            bbox = item.get("block_bbox") or item.get("coordinate")
            content = str(item.get("block_content") or "").strip()
            if not bbox or len(bbox) < 4 or not content:
                continue
            blocks.append(
                {
                    "id": int(item.get("block_id", index)),
                    "order": item.get("block_order", index + 1),
                    "label": str(item.get("block_label") or "text"),
                    "bbox": [round(float(point), 2) for point in bbox[:4]],
                    "content": content,
                    "text": _plain_text(content),
                }
            )
            markdown_parts.append(content)

        if not blocks:
            raise RuntimeError("PaddleOCR-VL не вернул распознанных блоков")
        return OCRResult(blocks=blocks, markdown="\n\n".join(markdown_parts))


class MockEngine:
    model_name = "mock"
    model_revision = "local"
    dtype = "none"
    device = "cpu"
    pipeline = "demo"
    state = "ready"
    error = None
    peak_gpu_mb = None

    def load(self) -> None:
        return None

    def recognize(
        self,
        image_path: Path,
        *,
        page_number: int,
        width: int,
        height: int,
        orientation: bool,
        unwarping: bool,
    ) -> OCRResult:
        del image_path, orientation, unwarping
        margin = max(24, int(width * 0.07))
        title = f"Демонстрационная страница {page_number}"
        body = (
            "Режим проверки интерфейса активен. В рабочем Docker-образе этот текст "
            "заменяется результатом Baidu Unlimited-OCR, работающим полностью локально."
        )
        blocks = [
            {
                "id": 0,
                "order": 1,
                "label": "doc_title",
                "bbox": [margin, margin, width - margin, margin + height * 0.09],
                "content": title,
                "text": title,
            },
            {
                "id": 1,
                "order": 2,
                "label": "text",
                "bbox": [margin, margin + height * 0.13, width - margin, height * 0.46],
                "content": body,
                "text": body,
            },
            {
                "id": 2,
                "order": 3,
                "label": "table",
                "bbox": [margin, height * 0.56, width - margin, height * 0.82],
                "content": "| Компонент | Статус |\n|---|---|\n| OCR | Готово |\n| PDF-слой | Готово |",
                "text": "Компонент Статус OCR Готово PDF-слой Готово",
            },
        ]
        markdown = f"# {title}\n\n{body}\n\n{blocks[2]['content']}"
        return OCRResult(blocks=blocks, markdown=markdown)


if ENGINE_NAME == "mock":
    engine = MockEngine()
elif ENGINE_NAME == "paddle":
    engine = PaddleEngine()
else:
    engine = UnlimitedOCREngine()
