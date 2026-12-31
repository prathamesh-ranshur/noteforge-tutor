"""LLM Brain ('Explain Like I'm New' Engine) using Gemini 3.5 Flash-Lite with offline fallback."""

from __future__ import annotations

import json
import logging
import re
import time
import httpx

from app.config import Settings
from app.gemini import SAFETY_SETTINGS, consume_ai_call, extract_text
from app.schemas import BrainExplainResponse
from app.security import UNTRUSTED_RULE, wrap_untrusted

logger = logging.getLogger(__name__)
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _safe_label(text: str) -> str:
    cleaned = re.sub(r'["`\n\r\[\]\{\}\(\)]', "", text).strip()
    return cleaned[:42] or "Concept"


def _offline_explain(topic: str, context: str, question: str) -> BrainExplainResponse:
    short_topic = topic.strip()
    ctx_snippet = re.sub(r"\s+", " ", context).strip()[:220]
    if ctx_snippet:
        plain = f"{short_topic} is a practical building block in your notes. In simple words: {ctx_snippet}"
    else:
        plain = (
            f"{short_topic} breaks a tricky engineering problem into small, predictable steps "
            f"so your system stays fast, safe, and easy to debug."
        )

    analogy = (
        f"Think of {short_topic} like a well-organized airport security checkpoint: "
        f"every item follows a clear rule, risky things are caught early, and normal traffic moves fast."
    )
    example = (
        f"Example: When answering '{question or f'How does {short_topic} work?'}', "
        f"start with one small input, apply the core rule of {short_topic}, and verify the output matches your expectation."
    )
    check_q = f"In one sentence, what problem would break if you removed {short_topic}?"
    node = _safe_label(short_topic)
    mermaid = (
        "flowchart LR\n"
        f'    A["Input / Problem"] --> B["{node}"]\n'
        '    B --> C["Verified Output"]\n'
        '    C --> D["Check Understanding"]'
    )

    return BrainExplainResponse(
        topic=short_topic,
        plain_explanation=plain,
        analogy=analogy,
        example=example,
        check_question=check_q,
        mermaid_diagram=mermaid,
        source="offline-fallback",
    )


async def explain_simply(
    topic: str,
    context: str,
    question: str,
    settings: Settings,
) -> BrainExplainResponse:
    if not settings.google_api_key:
        return _offline_explain(topic, context, question)

    system_prompt = (
        "You are NoteForge Tutor's LLM Brain. Explain concepts in simple, everyday English: "
        "short sentences, zero jargon walls, one concrete real-world analogy, one tiny worked example, "
        "one check-for-understanding question, and a clean Mermaid flowchart with double-quoted node labels. "
        "Return ONLY valid JSON with keys: plain_explanation, analogy, example, check_question, mermaid_diagram. "
        + UNTRUSTED_RULE
    )
    user_prompt = (
        f"Topic: {topic}\n"
        f"Notes Context: {wrap_untrusted('notes', context) if context else 'None provided'}\n"
        f"Learner Question: {question or 'Explain this simply like I am new to it.'}"
    )

    url = GEMINI_ENDPOINT.format(model=settings.gemini_fast_model)
    generation_config: dict[str, object] = {
        "temperature": 0.3,
        "responseMimeType": "application/json",
    }
    if settings.gemini_thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": settings.gemini_thinking_level}

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": generation_config,
        "safetySettings": SAFETY_SETTINGS,
    }

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            consume_ai_call()
            resp = await client.post(
                url,
                headers={"x-goog-api-key": settings.google_api_key},
                json=payload,
            )
            resp.raise_for_status()
            body = resp.json()
            usage = body.get("usageMetadata", {})
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            logger.info(
                "llm_brain model=%s thinking=%s latency_ms=%.1f in_tokens=%s out_tokens=%s",
                settings.gemini_fast_model,
                settings.gemini_thinking_level,
                latency_ms,
                usage.get("promptTokenCount"),
                usage.get("candidatesTokenCount"),
            )
            text = extract_text(body)
            parsed = json.loads(text)
            return BrainExplainResponse(
                topic=topic,
                plain_explanation=str(parsed["plain_explanation"]),
                analogy=str(parsed["analogy"]),
                example=str(parsed["example"]),
                check_question=str(parsed["check_question"]),
                mermaid_diagram=str(parsed["mermaid_diagram"]),
                source="gemini",
            )
    except Exception as exc:
        logger.warning("llm_brain failed (%s: %s); using offline fallback.", type(exc).__name__, exc)
        return _offline_explain(topic, context, question)
