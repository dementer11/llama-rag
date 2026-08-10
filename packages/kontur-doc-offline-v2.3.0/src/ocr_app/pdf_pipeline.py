from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

import fitz
from PIL import Image, ImageDraw, ImageFont

from .config import DEFAULT_DPI
from .docx_export import write_docx
from .engine import OCRResult, engine
from .jobs import store, utc_now


LABEL_COLORS = {
    "doc_title": "#ff5c35",
    "paragraph_title": "#ff8a65",
    "text": "#3ddc97",
    "table": "#5aa9ff",
    "formula": "#c084fc",
    "chart": "#f5c451",
    "seal": "#ff5c35",
}


def inspect_pdf(path: Path) -> tuple[int, bool]:
    try:
        with fitz.open(path) as document:
            return document.page_count, bool(document.needs_pass)
    except Exception as exc:
        raise ValueError("Файл повреждён или не является PDF") from exc


def _find_font() -> Path | None:
    configured = os.getenv("OCR_FONT_PATH")
    candidates = [
        Path(configured) if configured else None,
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    try:
        import matplotlib

        candidates.append(Path(matplotlib.get_data_path()) / "fonts/ttf/DejaVuSans.ttf")
    except Exception:
        pass
    return next((path for path in candidates if path and path.is_file()), None)


def _draw_overlay(image_path: Path, output_path: Path, blocks: list[dict[str, Any]]) -> None:
    with Image.open(image_path).convert("RGB") as image:
        draw = ImageDraw.Draw(image, "RGBA")
        font = ImageFont.load_default()
        for block in blocks:
            x0, y0, x1, y1 = [int(value) for value in block["bbox"]]
            color = LABEL_COLORS.get(block["label"], "#9ca3af")
            rgb = tuple(bytes.fromhex(color.removeprefix("#")))
            draw.rectangle((x0, y0, x1, y1), fill=(*rgb, 24), outline=(*rgb, 235), width=3)
            label = str(block["label"]).upper().replace("_", " ")
            left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
            badge_width = right - left + 12
            badge_height = bottom - top + 8
            badge_y = max(0, y0 - badge_height)
            draw.rounded_rectangle(
                (x0, badge_y, x0 + badge_width, badge_y + badge_height),
                radius=3,
                fill=(*rgb, 245),
            )
            draw.text((x0 + 6, badge_y + 3), label, font=font, fill=(9, 12, 16, 255))
        image.save(output_path, "JPEG", quality=86, optimize=True)


def _clean_pdf_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[`*_#>|~]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _insert_text_layer(
    page: fitz.Page,
    blocks: list[dict[str, Any]],
    pixel_width: int,
    pixel_height: int,
    font_path: Path | None,
) -> None:
    scale_x = page.rect.width / pixel_width
    scale_y = page.rect.height / pixel_height
    font_name = "helv"
    if font_path:
        font_name = "OCRText"
        page.insert_font(fontname=font_name, fontfile=str(font_path))

    for block in blocks:
        text = _clean_pdf_text(block.get("text") or block.get("content") or "")
        if not text:
            continue
        x0, y0, x1, y1 = block["bbox"]
        rect = fitz.Rect(x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y)
        line_count = max(1, text.count("\n") + math.ceil(len(text) / 72))
        font_size = max(4.0, min(12.0, rect.height / line_count * 0.72))
        try:
            page.insert_textbox(
                rect,
                text,
                fontname=font_name,
                fontsize=font_size,
                render_mode=3,
                overlay=True,
            )
        except Exception:
            ascii_text = text.encode("ascii", "ignore").decode().strip()
            if ascii_text:
                page.insert_textbox(
                    rect,
                    ascii_text,
                    fontname="helv",
                    fontsize=font_size,
                    render_mode=3,
                    overlay=True,
                )


def _set_page(job_id: str, index: int, **changes: Any) -> None:
    def mutate(job: dict[str, Any]) -> None:
        job["pages"][index].update(changes)

    store.mutate(job_id, mutate)


def process_job(job_id: str) -> None:
    job = store.get(job_id)
    if not job:
        return
    job_dir = store.directory(job_id)
    source_path = job_dir / "source.pdf"
    output_path = job_dir / "result.pdf"
    markdown_path = job_dir / "result.md"
    json_path = job_dir / "result.json"
    docx_path = job_dir / "result.docx"
    dpi = int(job.get("settings", {}).get("dpi", DEFAULT_DPI))
    orientation = bool(job.get("settings", {}).get("orientation", False))
    unwarping = bool(job.get("settings", {}).get("unwarping", False))
    font_path = _find_font()
    started = time.perf_counter()

    try:
        store.update(job_id, status="rendering", stage="Подготовка страниц", error=None)
        document = fitz.open(source_path)
        all_results: list[dict[str, Any]] = []
        markdown_pages: list[str] = []

        for index in range(document.page_count):
            live = store.get(job_id)
            if live and live.get("cancel_requested"):
                store.update(job_id, status="cancelled", stage="Отменено")
                document.close()
                return

            page_number = index + 1
            page_started = time.perf_counter()
            _set_page(job_id, index, status="rendering", stage="Растеризация")
            store.update(
                job_id,
                status="processing",
                stage=f"Страница {page_number}: анализ макета",
                current_page=page_number,
            )

            page = document.load_page(index)
            pixmap = page.get_pixmap(dpi=dpi, alpha=False, colorspace=fitz.csRGB)
            image_path = job_dir / "pages" / f"page-{page_number:04d}.jpg"
            pixmap.save(image_path, jpg_quality=88)
            _set_page(
                job_id,
                index,
                status="recognizing",
                stage="Распознавание",
                preview=f"/api/jobs/{job_id}/pages/{page_number}/preview",
                width=pixmap.width,
                height=pixmap.height,
            )

            result: OCRResult = engine.recognize(
                image_path,
                page_number=page_number,
                width=pixmap.width,
                height=pixmap.height,
                orientation=orientation,
                unwarping=unwarping,
            )
            overlay_path = job_dir / "pages" / f"page-{page_number:04d}-overlay.jpg"
            _draw_overlay(image_path, overlay_path, result.blocks)
            _insert_text_layer(page, result.blocks, pixmap.width, pixmap.height, font_path)

            elapsed = round(time.perf_counter() - page_started, 1)
            page_result = {
                "page": page_number,
                "width": pixmap.width,
                "height": pixmap.height,
                "blocks": result.blocks,
                "markdown": result.markdown,
            }
            all_results.append(page_result)
            markdown_pages.append(f"<!-- page {page_number} -->\n\n{result.markdown}")
            (job_dir / "results" / f"page-{page_number:04d}.json").write_text(
                json.dumps(page_result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            _set_page(
                job_id,
                index,
                status="done",
                stage="Готово",
                overlay=f"/api/jobs/{job_id}/pages/{page_number}/overlay",
                blocks=len(result.blocks),
                text=result.markdown,
                seconds=elapsed,
            )
            store.update(
                job_id,
                completed_pages=page_number,
                progress=round(page_number / document.page_count * 100, 1),
                stage=f"Страница {page_number} готова",
            )

        store.update(job_id, status="assembling", stage="Сборка PDF с текстовым слоем")
        metadata = document.metadata or {}
        metadata["producer"] = f"{engine.model_name} Offline Web"
        document.set_metadata(metadata)
        document.save(output_path, garbage=3, deflate=True)
        document.close()
        markdown = "\n\n---\n\n".join(markdown_pages)
        markdown_path.write_text(markdown, encoding="utf-8")
        write_docx(markdown, docx_path, Path(job["filename"]).stem)
        json_path.write_text(
            json.dumps({"pages": all_results}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        store.update(
            job_id,
            status="done",
            stage="Документ готов",
            progress=100,
            finished_at=utc_now(),
            processing_seconds=round(time.perf_counter() - started, 1),
            output={
                "pdf": f"/api/jobs/{job_id}/download/pdf",
                "markdown": f"/api/jobs/{job_id}/download/markdown",
                "json": f"/api/jobs/{job_id}/download/json",
                "docx": f"/api/jobs/{job_id}/download/docx",
            },
            font_embedded=bool(font_path),
        )
    except Exception as exc:
        store.update(
            job_id,
            status="failed",
            stage="Ошибка обработки",
            error=f"{type(exc).__name__}: {exc}",
        )
