"""Visual Drawer Mini-Agent: generates safe Mermaid diagrams and interactive 3-5 step guides."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Literal
import httpx

from app.config import Settings
from app.gemini import SAFETY_SETTINGS, consume_ai_call, extract_text
from app.schemas import VisualGuideResponse, VisualStep
from app.security import UNTRUSTED_RULE, redact_secrets, wrap_untrusted

logger = logging.getLogger(__name__)
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _quote_safe(label: str) -> str:
    cleaned = re.sub(r'["`\n\r\[\]\{\}\(\)]', "", label).strip()
    return cleaned[:40] or "Step"


def _offline_visual_guide(
    topic: str,
    context: str,
    diagram_type: Literal["flowchart", "sequenceDiagram", "stateDiagram-v2"],
) -> VisualGuideResponse:
    safe_topic = _quote_safe(topic)
    summary_hint = re.sub(r"\s+", " ", context).strip()[:150]

    steps = [
        VisualStep(step_number=1, title="Capture the Input", note=f"Start with the raw request, note, or problem statement related to {topic}.", node_id="S1"),
        VisualStep(step_number=2, title="Apply Core Rule", note=summary_hint or f"Run the core logic of {topic} deterministically with clear guardrails.", node_id="S2"),
        VisualStep(step_number=3, title="Validate Edge Cases", note="Check timeouts, malformed inputs, or boundary conditions before trusting the result.", node_id="S3"),
        VisualStep(step_number=4, title="Emit Verified Output", note=f"Return a clean, structured answer and record mastery progress for {topic}.", node_id="S4"),
    ]

    if diagram_type == "sequenceDiagram":
        mermaid = (
            "sequenceDiagram\n"
            "    participant L as Learner\n"
            f'    participant M as "{safe_topic}"\n'
            "    participant V as Verifier\n"
            "    L->>M: 1. Send Input\n"
            "    M->>M: 2. Apply Core Rule\n"
            "    M->>V: 3. Check Edge Cases\n"
            "    V-->>L: 4. Verified Output"
        )
    elif diagram_type == "stateDiagram-v2":
        mermaid = (
            "stateDiagram-v2\n"
            "    [*] --> Input\n"
            f"    Input --> Process: {safe_topic}\n"
            "    Process --> Validate\n"
            "    Validate --> Verified\n"
            "    Verified --> [*]"
        )
    else:
        mermaid = (
            "flowchart TB\n"
            '    S1["1. Capture Input"] --> S2["2. ' + safe_topic + '"]\n'
            '    S2 --> S3["3. Validate Edge Cases"]\n'
            '    S3 --> S4["4. Verified Output"]'
        )

    return VisualGuideResponse(
        topic=topic,
        diagram_type=diagram_type,
        mermaid_diagram=mermaid,
        steps=steps,
        source="offline-fallback",
    )


async def build_visual_guide(
    topic: str,
    context: str,
    diagram_type: Literal["flowchart", "sequenceDiagram", "stateDiagram-v2"],
    settings: Settings,
) -> VisualGuideResponse:
    if not settings.google_api_key:
        return _offline_visual_guide(topic, context, diagram_type)

    system_prompt = (
        f"You are NoteForge Tutor's Visual Drawer Mini-Agent. Produce a clean Mermaid {diagram_type} "
        "using double-quoted labels for flowchart nodes (e.g., S1[\"Step 1\"]) so parsing never breaks, "
        "plus 3 to 5 simple-English numbered steps. Return ONLY JSON with keys: "
        "mermaid_diagram (string) and steps (list of {step_number, title, note, node_id}). "
        + UNTRUSTED_RULE
    )
    safe_context = wrap_untrusted("notes", context) if context else "General explanation"
    user_prompt = f"Topic: {redact_secrets(topic)}\nContext: {safe_context}"

    url = GEMINI_ENDPOINT.format(model=settings.gemini_fast_model)
    generation_config: dict[str, object] = {
        "temperature": 0.25,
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
                "visual_agent model=%s thinking=%s latency_ms=%.1f in_tokens=%s out_tokens=%s",
                settings.gemini_fast_model,
                settings.gemini_thinking_level,
                latency_ms,
                usage.get("promptTokenCount"),
                usage.get("candidatesTokenCount"),
            )
            text = extract_text(body)
            parsed = json.loads(text)
            steps = [VisualStep(**item) for item in parsed["steps"][:5]]
            if not steps:
                return _offline_visual_guide(topic, context, diagram_type)
            return VisualGuideResponse(
                topic=topic,
                diagram_type=diagram_type,
                mermaid_diagram=str(parsed["mermaid_diagram"]),
                steps=steps,
                source="gemini",
            )
    except Exception as exc:
        logger.warning("visual_agent failed (%s: %s); using offline fallback.", type(exc).__name__, exc)
        return _offline_visual_guide(topic, context, diagram_type)
