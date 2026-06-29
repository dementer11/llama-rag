from app.rag import build_prompt, ensure_citations


def test_build_prompt_respects_context_limit():
    chunks = [
        {
            "filename": "a.txt",
            "metadata": {},
            "text": "alpha " * 200,
        },
        {
            "filename": "b.txt",
            "metadata": {},
            "text": "beta " * 200,
        },
    ]

    prompt = build_prompt("question", chunks, max_context_chars=220)

    assert "alpha" in prompt
    assert "beta" not in prompt
    assert len(prompt) < 700


def test_ensure_citations_appends_sources_when_missing():
    chunks = [{"filename": "source.pdf", "metadata": {"page": 2}, "text": "text"}]

    answer = ensure_citations("Answer without citation.", chunks)

    assert "Источники:" in answer
    assert "[1] source.pdf, стр. 2" in answer


def test_ensure_citations_keeps_existing_citation():
    chunks = [{"filename": "source.pdf", "metadata": {}, "text": "text"}]

    answer = ensure_citations("Answer [1].", chunks)

    assert answer == "Answer [1]."
