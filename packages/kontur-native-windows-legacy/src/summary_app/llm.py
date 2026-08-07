from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from .config import LLM_MODEL, LLM_TIMEOUT, LLM_URL


SYSTEM_PROMPT = """Ты анализируешь распознанные PDF-документы полностью локально.
Пиши по-русски, точно и без домыслов. Сохраняй числа, даты, названия, решения,
риски и обязательства. Если OCR-фрагмент неясен, прямо помечай неопределённость.
Не добавляй сведения, которых нет в документе."""


def _post(path: str, payload: dict[str, Any], timeout: int = LLM_TIMEOUT) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{LLM_URL}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1000]
        raise RuntimeError(f"llama.cpp HTTP {exc.code}: {detail}") from exc
    except (OSError, urllib.error.URLError) as exc:
        raise RuntimeError(f"llama.cpp недоступен: {exc}") from exc


def health() -> dict[str, Any]:
    try:
        with urllib.request.urlopen(f"{LLM_URL}/health", timeout=3) as response:
            body = json.loads(response.read().decode("utf-8"))
        return {"status": "ready" if response.status == 200 else "loading", "llm": body}
    except Exception as exc:
        return {"status": "unavailable", "error": str(exc)}


def complete(prompt: str, max_tokens: int) -> str:
    response = _post(
        "/v1/chat/completions",
        {
            "model": LLM_MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"/no_think\n{prompt}"},
            ],
            "temperature": 0.15,
            "top_p": 0.85,
            "max_tokens": max_tokens,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        },
    )
    content = response["choices"][0]["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()


def extract_json(text: str) -> dict[str, Any]:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("Модель не вернула итоговое JSON-саммари")
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("Итоговое саммари имеет неверный формат")
    return value
