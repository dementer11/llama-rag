from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

from .config import BOLD_FONT_PATH, FONT_PATH

AI_WATERMARK = "АНАЛИТИЧЕСКИЙ ОБЗОР • ТРЕБУЕТ ПРОВЕРКИ ПО ИСХОДНОМУ ДОКУМЕНТУ"


@lru_cache(maxsize=4)
def _watermark_png(font_path: str) -> bytes:
    """Render the warning as an image so it never enters the PDF text layer."""
    width, height = 2000, 300
    image = Image.new("RGBA", (width, height), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    heading_font = ImageFont.truetype(font_path, 82)
    note_font = ImageFont.truetype(font_path, 43)
    heading, note = AI_WATERMARK.split(" • ", 1)

    def centered(text: str, y: int, font: ImageFont.FreeTypeFont, fill: tuple[int, int, int, int]) -> None:
        box = draw.textbbox((0, 0), text, font=font)
        draw.text(((width - (box[2] - box[0])) / 2, y), text, font=font, fill=fill)

    centered(heading, 62, heading_font, (70, 76, 72, 17))
    centered(note, 172, note_font, (70, 76, 72, 14))
    resampling = getattr(Image, "Resampling", Image).BICUBIC
    image = image.rotate(32, expand=True, resample=resampling)
    stream = BytesIO()
    image.save(stream, format="PNG", optimize=True)
    return stream.getvalue()


def _text(value: Any) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or "")).strip()


def _items(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [_text(item) for item in value if _text(item)]
    return [_text(value)]


def normalize_summary(data: dict[str, Any], filename: str) -> dict[str, Any]:
    result = {
        "title": _text(data.get("title")) or Path(filename).stem,
        "executive_summary": _text(data.get("executive_summary") or data.get("summary")),
        "key_points": _items(data.get("key_points")),
        "sections": [],
        "decisions": _items(data.get("decisions")),
        "risks": _items(data.get("risks")),
        "actions": _items(data.get("actions")),
        "facts": _items(data.get("facts")),
    }
    for section in data.get("sections") or []:
        if isinstance(section, dict):
            title = _text(section.get("title"))
            content = _text(section.get("summary") or section.get("content"))
        else:
            title, content = "Раздел", _text(section)
        if title or content:
            result["sections"].append({"title": title or "Раздел", "summary": content})
    if not result["executive_summary"]:
        result["executive_summary"] = "Автоматическое резюме документа."
    return result


def write_markdown(summary: dict[str, Any], path: Path, filename: str) -> None:
    lines = [f"# {summary['title']}", "", f"Источник: `{filename}`", "", "## Краткое содержание", "", summary["executive_summary"]]
    groups = [
        ("Ключевые тезисы", summary["key_points"]),
        ("Решения", summary["decisions"]),
        ("Риски", summary["risks"]),
        ("Действия", summary["actions"]),
        ("Факты и цифры", summary["facts"]),
    ]
    for heading, items in groups:
        if items:
            lines.extend(["", f"## {heading}", ""] + [f"- {item}" for item in items])
    if summary["sections"]:
        lines.extend(["", "## По разделам", ""])
        for section in summary["sections"]:
            lines.extend([f"### {section['title']}", "", section["summary"], ""])
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def write_json(summary: dict[str, Any], path: Path, filename: str, meta: dict[str, Any]) -> None:
    path.write_text(
        json.dumps({"source": filename, "summary": summary, "meta": meta}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def write_pdf(summary: dict[str, Any], path: Path, filename: str) -> None:
    pdfmetrics.registerFont(TTFont("SummarySans", str(FONT_PATH)))
    pdfmetrics.registerFont(TTFont("SummarySansBold", str(BOLD_FONT_PATH)))
    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=22 * mm,
        rightMargin=22 * mm,
        topMargin=24 * mm,
        bottomMargin=22 * mm,
        title=summary["title"],
        author="Контур.DOC · локальная обработка документов",
        subject=f"Обзор документа {filename}",
    )
    base = getSampleStyleSheet()
    title = ParagraphStyle("TitleRu", parent=base["Title"], fontName="SummarySansBold", fontSize=25, leading=29, textColor=colors.HexColor("#10100f"), alignment=TA_LEFT, spaceAfter=8 * mm)
    source = ParagraphStyle("SourceRu", parent=base["Normal"], fontName="SummarySans", fontSize=8, leading=11, textColor=colors.HexColor("#77746d"), spaceAfter=8 * mm)
    heading = ParagraphStyle("HeadingRu", parent=base["Heading2"], fontName="SummarySansBold", fontSize=14, leading=18, textColor=colors.HexColor("#ff5c35"), spaceBefore=6 * mm, spaceAfter=3 * mm)
    subheading = ParagraphStyle("SubheadingRu", parent=heading, fontSize=11, leading=14, textColor=colors.HexColor("#10100f"), spaceBefore=4 * mm, spaceAfter=2 * mm)
    body = ParagraphStyle("BodyRu", parent=base["BodyText"], fontName="SummarySans", fontSize=9.5, leading=14, textColor=colors.HexColor("#2c2b28"), spaceAfter=2.5 * mm)
    bullet = ParagraphStyle("BulletRu", parent=body, leftIndent=5 * mm, firstLineIndent=-4 * mm, bulletIndent=0, spaceAfter=1.8 * mm)

    def p(value: Any, style: ParagraphStyle) -> Paragraph:
        return Paragraph(html.escape(_text(value)).replace("\n", "<br/>") or "-", style)

    def page(canvas, doc):
        canvas.saveState()
        watermark = Image.open(BytesIO(_watermark_png(str(BOLD_FONT_PATH))))
        watermark_width = 176 * mm
        watermark_height = watermark_width * watermark.height / watermark.width
        canvas.drawImage(
            ImageReader(watermark),
            (A4[0] - watermark_width) / 2,
            (A4[1] - watermark_height) / 2,
            width=watermark_width,
            height=watermark_height,
            preserveAspectRatio=True,
            mask="auto",
        )
        canvas.restoreState()

        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#d8d4ca"))
        canvas.line(22 * mm, 16 * mm, A4[0] - 22 * mm, 16 * mm)
        canvas.setFont("SummarySans", 7)
        canvas.setFillColor(colors.HexColor("#77746d"))
        canvas.drawString(22 * mm, 10 * mm, "КОНТУР.DOC · ОБЗОР ДОКУМЕНТА")
        canvas.drawRightString(A4[0] - 22 * mm, 10 * mm, f"{doc.page}")
        canvas.restoreState()

    story = [p(summary["title"], title), p(f"Источник: {filename}", source), p("Краткое содержание", heading), p(summary["executive_summary"], body)]
    groups = [
        ("Ключевые тезисы", summary["key_points"]),
        ("Решения", summary["decisions"]),
        ("Риски", summary["risks"]),
        ("Действия", summary["actions"]),
        ("Факты и цифры", summary["facts"]),
    ]
    for label, items in groups:
        if items:
            item_flowables = [p(f"• {item}", bullet) for item in items]
            # A section heading must never be stranded at a page boundary.
            story.append(KeepTogether([p(label, heading), item_flowables[0]]))
            story.extend(item_flowables[1:])
    if summary["sections"]:
        first, *remaining = summary["sections"]
        story.append(
            KeepTogether(
                [
                    p("По разделам", heading),
                    p(first["title"], subheading),
                    p(first["summary"], body),
                    Spacer(1, 1.5 * mm),
                ]
            )
        )
        for section in remaining:
            story.append(KeepTogether([p(section["title"], subheading), p(section["summary"], body), Spacer(1, 1.5 * mm)]))
    document.build(story, onFirstPage=page, onLaterPages=page)
