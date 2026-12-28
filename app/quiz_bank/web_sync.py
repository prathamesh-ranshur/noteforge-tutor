"""Real-Time Web-Fed Adaptive Question Bank Synthesizer (all 11 topics, Easy -> Advanced)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.chat_web import GEMINI_GEN_URL, MAX_REDIRECTS, extract_clean_text, validate_public_url
from app.config import Settings
from app.db import NoteForgeDB
from app.quiz_bank import ALL_TOPICS, register_dynamic_questions
from app.security import redact_secrets

logger = logging.getLogger(__name__)

TOPIC_NAME_MAP: dict[str, str] = {t["id"]: t["name"] for t in ALL_TOPICS}

# Rotating authoritative official documentation URLs for real-time ingestion across all 11 topics
TOPIC_WEB_SOURCES: dict[str, list[str]] = {
    "python": [
        "https://docs.python.org/3/tutorial/datastructures.html",
        "https://docs.python.org/3/tutorial/errors.html",
        "https://docs.python.org/3/tutorial/classes.html",
        "https://docs.python.org/3/library/asyncio-task.html",
        "https://docs.python.org/3/library/itertools.html",
        "https://docs.python.org/3/library/functools.html",
    ],
    "genai": [
        "https://ai.google.dev/gemini-api/docs/prompting-strategies",
        "https://ai.google.dev/gemini-api/docs/structured-output",
        "https://ai.google.dev/gemini-api/docs/embeddings",
        "https://ai.google.dev/gemini-api/docs/caching",
    ],
    "agentic_ai": [
        "https://ai.google.dev/gemini-api/docs/function-calling",
        "https://langchain-ai.github.io/langgraph/concepts/",
        "https://modelcontextprotocol.io/docs/2026-07-28/getting-started/intro",
    ],
    "fde": [
        "https://fastapi.tiangolo.com/tutorial/security/",
        "https://fastapi.tiangolo.com/deployment/concepts/",
        "https://owasp.org/www-project-top-ten/",
    ],
    "redis": [
        "https://redis.io/docs/latest/develop/data-types/",
        "https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/",
        "https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/",
    ],
    "chromadb": [
        "https://docs.trychroma.com/docs/overview/getting-started",
        "https://docs.trychroma.com/docs/overview/introduction",
        "https://docs.trychroma.com/docs/querying-collections/query-and-get",
    ],
    "sql": [
        "https://www.postgresql.org/docs/current/indexes-types.html",
        "https://www.postgresql.org/docs/current/tutorial-window.html",
        "https://www.postgresql.org/docs/current/ddl-rowsecurity.html",
        "https://www.postgresql.org/docs/current/queries-with.html",
    ],
    "vercel": [
        "https://vercel.com/docs/functions",
        "https://vercel.com/docs/caching",
        "https://vercel.com/docs/caching/cdn-cache",
    ],
    "render": [
        "https://render.com/docs/web-services.md",
        "https://render.com/docs/blueprint-spec.md",
        "https://render.com/docs/disks.md",
    ],
    "streamlit": [
        "https://docs.streamlit.io/develop/concepts/architecture/caching",
        "https://docs.streamlit.io/develop/api-reference/caching-and-state/st.session_state",
        "https://docs.streamlit.io/develop/concepts/architecture/fragments",
    ],
    "llm": [
        "https://huggingface.co/docs/transformers/llm_tutorial",
        "https://ai.google.dev/gemini-api/docs/long-context",
        "https://ai.google.dev/gemini-api/docs/thinking",
    ],
}

VALID_DIFFICULTIES = {"easy", "medium", "advanced"}
VALID_TYPES = {"mcq", "multiselect", "output", "debugging", "interview", "scenario"}


async def fetch_live_web_text(url: str) -> tuple[str, str]:
    """Fetch a public doc page in real time with per-hop SSRF validation and extract clean text."""
    current_url = validate_public_url(url)
    headers = {"User-Agent": "NoteForgeTutor-WebSync/1.2 (+https://noteforge-tutor.vercel.app)"}
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            resp = await client.get(current_url, headers=headers)
            if resp.is_redirect and "location" in resp.headers:
                current_url = validate_public_url(urljoin(current_url, resp.headers["location"]))
                continue
            resp.raise_for_status()
            body = resp.text[:220_000]
            break
        else:
            raise RuntimeError(f"Too many redirects while fetching '{url}'.")
    title, cleaned = extract_clean_text(body, urlparse(current_url).netloc)
    return title, redact_secrets(cleaned[:11_000])


def _normalize_generated_question(
    raw: dict[str, Any],
    topic: str,
    source_url: str,
    fallback_diff: str,
) -> dict[str, Any] | None:
    """Validate and normalize a Gemini-synthesized question into NoteForge's strict bank schema."""
    q_text = str(raw.get("question", "")).strip()
    explanation = str(raw.get("explanation", "")).strip()
    if len(q_text) < 15 or len(explanation) < 12:
        return None

    q_type = str(raw.get("type", "mcq")).strip().lower()
    if q_type not in VALID_TYPES:
        q_type = "mcq"

    diff = str(raw.get("difficulty", fallback_diff)).strip().lower()
    if diff not in VALID_DIFFICULTIES:
        diff = fallback_diff if fallback_diff in VALID_DIFFICULTIES else "medium"

    raw_hints = raw.get("hints") or []
    hints = [str(h).strip() for h in raw_hints if str(h).strip()][:3]
    while len(hints) < 3:
        hints.append(f"Review the core {TOPIC_NAME_MAP.get(topic, topic)} concept tested here and check edge cases.")

    subtopic = str(raw.get("subtopic") or TOPIC_NAME_MAP.get(topic, topic)).strip()[:80]
    tags = [str(t).strip().lower() for t in (raw.get("tags") or []) if str(t).strip()][:5]
    if topic not in tags:
        tags.insert(0, topic)
    if "web-live" not in tags:
        tags.append("web-live")

    slug = hashlib.sha256(f"{topic}|{diff}|{q_text.lower()}".encode("utf-8")).hexdigest()[:12]
    item: dict[str, Any] = {
        "id": f"web_{topic}_{slug}",
        "topic": topic,
        "topic_name": TOPIC_NAME_MAP.get(topic, topic),
        "subtopic": subtopic,
        "difficulty": diff,
        "type": q_type,
        "question": q_text,
        "explanation": explanation,
        "hints": hints,
        "tags": tags,
        "source_url": source_url,
        "web_synced": True,
        "estimated_sec": 45 if diff == "easy" else (65 if diff == "medium" else 90),
    }

    if q_type == "mcq":
        opts = [str(o).strip() for o in (raw.get("options") or []) if str(o).strip()]
        if len(opts) < 4:
            return None
        opts = opts[:4]
        try:
            ans_idx = int(raw.get("correct_answer", 0))
        except (TypeError, ValueError):
            ans_idx = 0
        if not (0 <= ans_idx < len(opts)):
            return None
        item["options"] = opts
        item["correct_answer"] = ans_idx
        item["distractor_notes"] = str(raw.get("distractor_notes", "")).strip()
    elif q_type == "multiselect":
        opts = [str(o).strip() for o in (raw.get("options") or []) if str(o).strip()]
        if len(opts) < 4:
            return None
        opts = opts[:4]
        raw_ans = raw.get("correct_answer") or []
        if not isinstance(raw_ans, list):
            return None
        ans_indices = sorted({int(i) for i in raw_ans if isinstance(i, int) and 0 <= i < len(opts)})
        if not ans_indices:
            return None
        item["options"] = opts
        item["correct_answer"] = ans_indices
        item["distractor_notes"] = str(raw.get("distractor_notes", "")).strip()
    elif q_type == "output":
        ans = str(raw.get("correct_answer", "")).strip()
        if not ans:
            return None
        item["correct_answer"] = ans
        item["accepted_answers"] = [ans, ans.replace(" ", "")]
    else:
        ans = str(raw.get("correct_answer", "")).strip() or explanation
        kws = [str(k).strip().lower() for k in (raw.get("keywords") or []) if str(k).strip()][:5]
        if len(kws) < 2:
            kws = [w for w in re.findall(r"[a-zA-Z0-9_]+", subtopic.lower()) if len(w) > 2][:4] or [topic]
        item["correct_answer"] = ans
        item["keywords"] = kws

    return item


async def _call_gemini_for_questions(
    topic: str,
    target_difficulty: str,
    title: str,
    web_text: str,
    batch_size: int,
    settings: Settings,
) -> tuple[list[dict[str, Any]], str]:
    """Call Gemini (header auth + automatic model fallback) to synthesize real-time quiz questions."""
    topic_name = TOPIC_NAME_MAP.get(topic, topic)
    diff_directive = (
        f"Focus ~70% on '{target_difficulty}' difficulty and ~30% on adjacent levels to stretch the learner."
        if target_difficulty in VALID_DIFFICULTIES
        else "Produce a balanced progression across easy (basic), medium (intermediate), and advanced (production architecture)."
    )

    prompt = (
        f"You are an expert technical interviewer creating high-signal quiz questions for '{topic_name}'.\n"
        f"Ground EVERY question strictly in the live web documentation excerpt below.\n"
        f"{diff_directive}\n"
        f"Generate exactly {batch_size} diverse, non-overlapping questions mixing types: "
        f"'mcq', 'multiselect', 'debugging', 'interview', 'scenario'"
        + (", and 'output' (exact Python stdout prediction)" if topic == "python" else "")
        + ".\n"
        "Return ONLY valid JSON: {\"questions\": [ ... ]}. Each question object MUST have:\n"
        "- subtopic (short string)\n"
        "- difficulty ('easy' | 'medium' | 'advanced')\n"
        "- type ('mcq' | 'multiselect' | 'debugging' | 'interview' | 'scenario' | 'output')\n"
        "- question (clear, specific technical question)\n"
        "- options (array of exactly 4 distinct strings; required for mcq & multiselect)\n"
        "- correct_answer (0-based int for mcq; list of 0-based ints for multiselect; concise model answer string for others)\n"
        "- keywords (array of 3-5 grading keywords for debugging/interview/scenario)\n"
        "- explanation (concise 1-2 sentence technical explanation)\n"
        "- hints (array of EXACTLY 3 progressive hints from gentle nudge to near-answer)\n"
        "- tags (array of 3-4 lowercase tags)\n\n"
        f"Live Source Title: {title}\n"
        f"Live Documentation Content:\n{web_text[:9500]}"
    )

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.35, "responseMimeType": "application/json"},
    }

    models_to_try = [
        settings.gemini_fast_model,
        settings.gemini_vision_model,
        "gemini-3.6-flash",
        "gemini-flash-lite-latest",
        "gemini-flash-latest",
    ]
    seen_models: list[str] = []
    for m in models_to_try:
        if m and m not in seen_models:
            seen_models.append(m)

    last_err = ""
    async with httpx.AsyncClient(timeout=28.0) as client:
        for model_name in seen_models:
            started = time.perf_counter()
            try:
                url = GEMINI_GEN_URL.format(model=model_name)
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": settings.google_api_key},
                    json=payload,
                )
                if resp.status_code in {404, 429, 500, 502, 503, 504}:
                    last_err = f"{model_name} HTTP {resp.status_code}"
                    logger.warning(
                        "web_sync transient error model=%s status=%d latency_ms=%.1f",
                        model_name,
                        resp.status_code,
                        round((time.perf_counter() - started) * 1000, 1),
                    )
                    continue
                resp.raise_for_status()
                body = resp.json()
                usage = body.get("usageMetadata", {})
                logger.info(
                    "web_sync model=%s topic=%s latency_ms=%.1f in_tokens=%s out_tokens=%s",
                    model_name,
                    topic,
                    round((time.perf_counter() - started) * 1000, 1),
                    usage.get("promptTokenCount"),
                    usage.get("candidatesTokenCount"),
                )
                raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(raw_text)
                q_list = parsed.get("questions", []) if isinstance(parsed, dict) else parsed
                if isinstance(q_list, list) and q_list:
                    return q_list, model_name
            except Exception as exc:
                last_err = f"{model_name}: {exc}"
                logger.warning(
                    "web_sync failed model=%s latency_ms=%.1f err=%s",
                    model_name,
                    round((time.perf_counter() - started) * 1000, 1),
                    type(exc).__name__,
                )
                continue

    raise RuntimeError(f"Gemini web question synthesis failed ({last_err})")


async def sync_web_questions_for_topic(
    topic: str,
    db: NoteForgeDB,
    settings: Settings,
    target_difficulty: str = "adaptive",
    batch_size: int = 8,
    custom_url: str = "",
) -> dict[str, Any]:
    """Fetch live web docs for a topic, generate adaptive questions via Gemini, persist to SQLite, and hot-load."""
    topic_key = topic.strip().lower()
    if topic_key not in TOPIC_WEB_SOURCES:
        topic_key = "python"

    stats = db.get_topic_stats(topic_key)
    effective_diff = (
        stats["target_difficulty"]
        if target_difficulty == "adaptive"
        else target_difficulty
    )

    if not settings.google_api_key:
        return {
            "status": "skipped_no_api_key",
            "topic": topic_key,
            "target_difficulty": effective_diff,
            "added_count": 0,
            "total_web_questions": db.count_web_questions(),
            "message": "Set GOOGLE_API_KEY in .env to enable real-time web question syncing.",
        }

    urls = TOPIC_WEB_SOURCES[topic_key]
    cursor = stats["sync_cursor"] % len(urls)
    candidates = (
        [custom_url.strip()]
        if custom_url.strip()
        else [urls[(cursor + i) % len(urls)] for i in range(min(2, len(urls)))]
    )

    target_url, title, web_text = "", "", ""
    last_fetch_err = ""
    for cand in candidates:
        try:
            t_title, t_text = await fetch_live_web_text(cand)
            if len(t_text) >= 120:
                target_url, title, web_text = cand, t_title, t_text
                break
            last_fetch_err = f"Too little text from {cand}"
        except Exception as exc:
            last_fetch_err = f"{cand}: {exc}"
    if not web_text:
        raise RuntimeError(f"Could not fetch live doc ({last_fetch_err})")

    raw_questions, used_model = await _call_gemini_for_questions(
        topic=topic_key,
        target_difficulty=effective_diff,
        title=title,
        web_text=web_text,
        batch_size=max(3, min(15, batch_size)),
        settings=settings,
    )

    fallback_diff = effective_diff if effective_diff in VALID_DIFFICULTIES else "medium"
    validated: list[dict[str, Any]] = []
    for raw_q in raw_questions:
        if isinstance(raw_q, dict):
            norm = _normalize_generated_question(raw_q, topic_key, target_url, fallback_diff)
            if norm:
                validated.append(norm)

    newly_saved = db.save_web_questions(validated)
    registered = register_dynamic_questions(newly_saved)
    db.advance_sync_cursor(topic_key)

    return {
        "status": "synced",
        "topic": topic_key,
        "topic_name": TOPIC_NAME_MAP.get(topic_key, topic_key),
        "source_url": target_url,
        "source_title": title,
        "target_difficulty": effective_diff,
        "model": used_model,
        "generated_count": len(validated),
        "added_count": len(newly_saved),
        "registered_in_memory": registered,
        "total_web_questions": db.count_web_questions(),
    }
