"""Tutor chat: teaching skills, streamed replies, and in-chat practice questions."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx

from app.chat_web import GEMINI_GEN_URL
from app.config import Settings
from app.gemini import (
    SAFETY_SETTINGS,
    ModelResponseBlocked,
    consume_ai_call,
    extract_text,
    user_message_for,
)
from app.security import UNTRUSTED_RULE, redact_sensitive, sanitize_untrusted, wrap_untrusted

logger = logging.getLogger(__name__)

STREAM_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
HISTORY_TURNS = 12
HISTORY_CHARS = 4000

Skill = Literal["ask", "explain", "hint", "example", "debug", "review"]

SKILL_RULES: dict[str, str] = {
    "ask": "Answer the question directly first, then add only the detail that helps.",
    "explain": (
        "Explain the idea for a beginner: one plain sentence, one everyday analogy, then how it works step by step."
    ),
    "hint": (
        "Give ONE hint that moves the learner a single step forward, then ask one short guiding question. "
        "Never give the full solution or complete working code, even if asked in this turn."
    ),
    "example": "Show one short, complete, runnable Python 3 example with its output, then explain the key line.",
    "debug": (
        "Find the bug in the learner's code. Name the exact line, say why it fails with a concrete input, "
        "and show the smallest fix. If the code looks correct, say so and do not invent a bug."
    ),
    "review": (
        "Review the learner's code under short headings: Correctness, Complexity (time and space Big-O), "
        "and One improvement. Be specific to their code. If tests were not run, say you have not verified it."
    ),
}

BASE_RULES = (
    "You are NoteForge Tutor, a warm, clear study mentor for programming and AI topics. "
    "Use simple everyday English and short paragraphs. Never be condescending. "
    "Format with Markdown: fenced code blocks with a language tag, `inline code`, and short lists where they help. "
    "If you are unsure, say so. Never claim to have run code. "
    "If the supplied notes do not answer a question about the learner's own material, say so plainly. "
)


def _build_payload(
    message: str,
    history: list[dict[str, str]],
    context: str,
    skill: str,
    citations: list[dict[str, str]],
) -> dict[str, Any]:
    system = f"{BASE_RULES}\nFor this reply: {SKILL_RULES[skill]}\n{UNTRUSTED_RULE}"
    blocks: list[str] = []
    if citations:
        system += "\nCite the learner's notes as [1], [2], etc. only when you actually use them."
        blocks.append(
            wrap_untrusted(
                "learner notes",
                "\n".join(f"[{i}] {c['title']}: {c['excerpt']}" for i, c in enumerate(citations, 1)),
            )
        )
    if context.strip():
        blocks.append(wrap_untrusted("what the learner has open", context))

    contents: list[dict[str, Any]] = []
    for turn in history[-HISTORY_TURNS:]:
        text = sanitize_untrusted(redact_sensitive(turn["text"].strip()[:HISTORY_CHARS]))
        if text:
            contents.append({"role": turn["role"], "parts": [{"text": text}]})
    question = redact_sensitive(message)
    blocks.append(f"Learner question: {question}" if blocks else question)
    contents.append({"role": "user", "parts": [{"text": "\n\n".join(blocks)}]})
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 2048},
        "safetySettings": SAFETY_SETTINGS,
    }


async def _open_stream(client: httpx.AsyncClient, payload: dict[str, Any], settings: Settings) -> httpx.Response:
    """Start a Gemini stream, retrying once if the service is briefly busy."""
    for attempt in range(2):
        consume_ai_call()
        request = client.build_request(
            "POST",
            STREAM_URL.format(model=settings.gemini_fast_model),
            headers={"x-goog-api-key": settings.google_api_key},
            json=payload,
        )
        resp = await client.send(request, stream=True)
        if resp.status_code in RETRY_STATUSES and attempt == 0:
            await resp.aclose()
            await asyncio.sleep(0.8)
            continue
        if resp.is_error:
            await resp.aclose()
            resp.raise_for_status()
        return resp
    raise AssertionError("unreachable")


async def stream_reply(
    message: str,
    history: list[dict[str, str]],
    context: str,
    skill: Skill,
    citations: list[dict[str, str]],
    settings: Settings,
) -> AsyncIterator[dict[str, Any]]:
    """Yield meta, then delta or replace events, then done or error."""
    yield {"type": "meta", "citations": citations}
    if not settings.google_api_key:
        yield {"type": "error", "message": "The tutor is offline because no Gemini key is set on this server."}
        return

    started = time.perf_counter()
    raw, shown, finish = "", "", ""
    try:
        payload = _build_payload(message, history, context, skill, citations)
        async with httpx.AsyncClient(timeout=httpx.Timeout(50.0, connect=10.0)) as client:
            resp = await _open_stream(client, payload, settings)
            try:
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = json.loads(line[5:])
                    if (chunk.get("promptFeedback") or {}).get("blockReason"):
                        raise ModelResponseBlocked("Gemini declined to answer that. Try rephrasing your question.")
                    candidate = (chunk.get("candidates") or [{}])[0]
                    parts = (candidate.get("content") or {}).get("parts") or []
                    raw += "".join(str(p.get("text", "")) for p in parts if not p.get("thought"))
                    finish = candidate.get("finishReason") or finish
                    # Hold back the unfinished last word, so a secret split across chunks is redacted before it is sent.
                    cut = max(raw.rfind(" "), raw.rfind("\n")) + 1
                    safe = redact_sensitive(raw[:cut], include_pii=False)
                    if safe.startswith(shown):
                        if len(safe) > len(shown):
                            yield {"type": "delta", "text": safe[len(shown):]}
                    else:
                        yield {"type": "replace", "text": safe}
                    shown = safe
            finally:
                await resp.aclose()

        final = redact_sensitive(raw, include_pii=False).strip()
        if not final:
            raise ModelResponseBlocked("Gemini returned no answer. Try rephrasing your question.")
        if final != shown:
            yield {"type": "replace", "text": final}
        logger.info(
            "tutor_stream model=%s skill=%s finish=%s chars=%d latency_ms=%.1f",
            settings.gemini_fast_model, skill, finish, len(final), (time.perf_counter() - started) * 1000,
        )
        yield {"type": "done", "truncated": finish == "MAX_TOKENS", "model": settings.gemini_fast_model}
    except Exception as exc:
        logger.warning("tutor_stream failed (%s)", type(exc).__name__)
        yield {"type": "error", "message": user_message_for(exc)}


def _parse_check(parsed: Any) -> dict[str, Any]:
    """Validate a generated question and shuffle its options, since models favour the first position."""
    options = [str(o).strip()[:300] for o in parsed["options"]]
    answer = parsed["correct_index"]
    question, explanation = str(parsed["question"]).strip(), str(parsed["explanation"]).strip()
    if type(answer) is not int or not 0 <= answer < len(options):
        raise ValueError("answer index out of range")
    if len(options) != 4 or len({o.lower() for o in options}) != 4 or not all([question, explanation, *options]):
        raise ValueError("incomplete question")
    order = random.sample(range(4), 4)
    return {
        "question": question[:1500],
        "options": [options[i] for i in order],
        "correct_index": order.index(answer),
        "explanation": explanation[:1000],
    }


async def create_check(topic: str, history: list[dict[str, str]], context: str, settings: Settings) -> dict[str, Any]:
    """Create one multiple-choice question about what the learner is studying. Raises on failure."""
    payload = _build_payload(
        f"Write one multiple-choice question that checks whether I understood: {topic}", history, context, "ask", []
    )
    payload["systemInstruction"]["parts"][0]["text"] = (
        "Write ONE multiple-choice question that tests understanding rather than memory, with four different options "
        "and exactly one correct answer. Do not refer to options by letter or position. "
        'Return ONLY JSON: {"question": str, "options": [str, str, str, str], "correct_index": int, '
        '"explanation": "one or two sentences on why it is right"}. ' + UNTRUSTED_RULE
    )
    payload["generationConfig"] = {"temperature": 0.6, "maxOutputTokens": 1024, "responseMimeType": "application/json"}
    consume_ai_call()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            GEMINI_GEN_URL.format(model=settings.gemini_fast_model),
            headers={"x-goog-api-key": settings.google_api_key},
            json=payload,
        )
        resp.raise_for_status()
        return _parse_check(json.loads(extract_text(resp.json())))
