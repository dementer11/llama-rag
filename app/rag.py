from __future__ import annotations

import logging
import re
from functools import cached_property
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class Reranker:
    def __init__(self, settings: Settings):
        self.settings = settings

    @cached_property
    def model(self):
        from sentence_transformers import CrossEncoder

        logger.info("Loading reranker model %s", self.settings.reranker_model)
        return CrossEncoder(self.settings.reranker_model, device=self.settings.reranker_device)

    def rerank(self, query: str, chunks: list[dict[str, Any]], top_k: int) -> list[dict[str, Any]]:
        if not chunks:
            return []
        pairs = [(query, chunk["text"]) for chunk in chunks]
        scores = self.model.predict(pairs)
        for chunk, score in zip(chunks, scores):
            chunk["rerank_score"] = float(score)
        chunks.sort(key=lambda item: item["rerank_score"], reverse=True)
        return chunks[:top_k]


def build_prompt(question: str, chunks: list[dict[str, Any]], max_context_chars: int = 10000) -> str:
    context_blocks = []
    used_chars = 0
    for index, chunk in enumerate(chunks, start=1):
        source = format_source(chunk)
        block = f"[{index}] {source}\n{chunk['text']}"
        if context_blocks and used_chars + len(block) > max_context_chars:
            break
        if len(block) > max_context_chars:
            block = block[:max_context_chars].rsplit(" ", 1)[0].strip()
        context_blocks.append(block)
        used_chars += len(block)
    context = "\n\n".join(context_blocks)
    return (
        "Ты локальный RAG-ассистент. Отвечай только по контексту ниже. "
        "Если в контексте нет ответа, скажи, что в загруженных документах этого не найдено. "
        "В конце добавь источники в формате [1], [2].\n\n"
        f"Контекст:\n{context}\n\n"
        f"Вопрос: {question}\n\n"
        "Ответ:"
    )


def format_source(chunk: dict[str, Any]) -> str:
    metadata = chunk.get("metadata", {})
    parts = [chunk.get("filename", "document")]
    if "page" in metadata:
        parts.append(f"стр. {metadata['page']}")
    if "slide" in metadata:
        parts.append(f"слайд {metadata['slide']}")
    return ", ".join(parts)


async def call_llm(settings: Settings, prompt: str) -> str:
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 900,
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        response = await client.post(url, json=payload, headers=headers)
        response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"].strip()


def extractive_answer(chunks: list[dict[str, Any]]) -> str:
    if not chunks:
        return "В загруженных документах ничего не найдено."
    lines = ["LLM сейчас недоступна, поэтому показываю самые релевантные фрагменты:"]
    for index, chunk in enumerate(chunks, start=1):
        snippet = chunk["text"].replace("\n", " ")
        if len(snippet) > 650:
            snippet = snippet[:650].rsplit(" ", 1)[0] + "..."
        lines.append(f"[{index}] {format_source(chunk)}: {snippet}")
    return "\n\n".join(lines)


def ensure_citations(answer: str, chunks: list[dict[str, Any]]) -> str:
    if not chunks or re.search(r"\[\d+\]", answer):
        return answer
    source_parts = [f"[{index}] {format_source(chunk)}" for index, chunk in enumerate(chunks, start=1)]
    return answer.rstrip() + "\n\nИсточники: " + "; ".join(source_parts)
