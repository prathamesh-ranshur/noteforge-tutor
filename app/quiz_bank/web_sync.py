"""Real-Time Web-Fed Adaptive Question Bank Synthesizer (all 11 topics, Easy -> Advanced)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException, status

from app.chat_web import GEMINI_GEN_URL, extract_clean_text
from app.code_runner import run_code_sandboxed
from app.config import Settings
from app.db import GLOBAL_KEY, NoteForgeDB
from app.gemini import SAFETY_SETTINGS, AIBudgetExceeded, consume_ai_call, extract_text
from app.quiz_bank import ALL_TOPICS, register_dynamic_questions
from app.safe_fetch import fetch_public_page
from app.security import UNTRUSTED_RULE, redact_secrets, wrap_untrusted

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

# Synced questions are shared by every visitor, so custom URLs are limited to these documentation hosts.
TRUSTED_DOC_HOSTS: frozenset[str] = frozenset(
    urlparse(u).hostname or "" for urls in TOPIC_WEB_SOURCES.values() for u in urls
)

VALID_DIFFICULTIES = {"easy", "medium", "advanced"}
VALID_TYPES = {"mcq", "multiselect", "output", "debugging", "interview", "scenario", "coding"}


async def fetch_live_web_text(url: str) -> tuple[str, str]:
    """Fetch a public doc page in real time with per-hop SSRF validation and extract clean text."""
    page = await fetch_public_page(url, "NoteForgeTutor-WebSync/1.2 (+https://noteforge-tutor.vercel.app)")
    current_url, body = page.url, page.text[:220_000]
    title, cleaned = extract_clean_text(body, urlparse(current_url).netloc)
    return title, redact_secrets(cleaned[:11_000])


def _normalize_generated_question(
    raw: dict[str, Any],
    topic: str,
    source_url: str,
    fallback_diff: str,
    forced_type: str = "mixed",
) -> dict[str, Any] | None:
    """Validate and normalize a Gemini-synthesized question into NoteForge's strict bank schema."""
    q_text = str(raw.get("question", "")).strip()
    explanation = str(raw.get("explanation", "")).strip()
    if len(q_text) < 15 or len(explanation) < 12:
        return None

    q_type = forced_type if forced_type in VALID_TYPES else str(raw.get("type", "mcq")).strip().lower()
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
    elif q_type == "coding":
        starter = str(raw.get("starter_code", "")).strip() or "def solve(data):\n    pass"
        fn_name = str(raw.get("function_name", "solve")).strip() or "solve"
        sample_in = str(raw.get("sample_input", "[]")).strip()
        sample_out = str(raw.get("sample_output", "None")).strip()
        ans = str(raw.get("correct_answer", "")).strip() or explanation
        item["function_name"] = fn_name
        item["starter_code"] = starter
        item["sample_input"] = sample_in
        item["sample_output"] = sample_out
        item["constraints"] = str(raw.get("constraints", "Standard Python 3 stdlib only.")).strip()
        item["test_cases"] = raw.get("test_cases") if isinstance(raw.get("test_cases"), list) else []
        item["correct_answer"] = ans
        item["complexity"] = str(raw.get("complexity", "Time: O(n), Space: O(n)")).strip()
        item["estimated_sec"] = 180 if diff == "easy" else 300
    else:
        ans = str(raw.get("correct_answer", "")).strip() or explanation
        kws = [str(k).strip().lower() for k in (raw.get("keywords") or []) if str(k).strip()][:5]
        if len(kws) < 2:
            kws = [w for w in re.findall(r"[a-zA-Z0-9_]+", subtopic.lower()) if len(w) > 2][:4] or [topic]
        item["correct_answer"] = ans
        item["keywords"] = kws

    return item


def _extract_json_payload(raw_text: str) -> Any:
    """Parse JSON robustly: handles ```json fences, control chars, trailing commas, and truncated arrays."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    candidates = [
        cleaned,
        re.sub(r",\s*([}\]])", r"\1", cleaned),
    ]
    match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
    if match:
        inner = match.group(1)
        candidates.append(inner)
        candidates.append(re.sub(r",\s*([}\]])", r"\1", inner))

    last_err: Exception | None = None
    for cand in candidates:
        try:
            return json.loads(cand, strict=False)
        except json.JSONDecodeError as exc:
            last_err = exc

    # Last-resort salvage: decode complete question objects from a partially truncated/corrupted array
    decoder = json.JSONDecoder(strict=False)
    arr_start = cleaned.find("[")
    if arr_start != -1:
        rescued: list[dict[str, Any]] = []
        idx = arr_start + 1
        while idx < len(cleaned):
            obj_start = cleaned.find("{", idx)
            if obj_start == -1:
                break
            try:
                obj, end_idx = decoder.raw_decode(cleaned, obj_start)
                if isinstance(obj, dict) and obj.get("question"):
                    rescued.append(obj)
                idx = end_idx
            except json.JSONDecodeError:
                idx = obj_start + 1
        if rescued:
            return {"questions": rescued}

    raise last_err or json.JSONDecodeError("No valid JSON payload found", cleaned, 0)


async def _call_gemini_for_questions(
    topic: str,
    target_difficulty: str,
    title: str,
    web_text: str,
    batch_size: int,
    settings: Settings,
    target_type: str = "mixed",
    strict_difficulty: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Call Gemini (header auth + automatic model fallback) to synthesize real-time quiz questions."""
    topic_name = TOPIC_NAME_MAP.get(topic, topic)
    if strict_difficulty and target_difficulty in VALID_DIFFICULTIES:
        diff_directive = f"EVERY question MUST have difficulty='{target_difficulty}'."
    elif target_difficulty in VALID_DIFFICULTIES:
        diff_directive = f"Focus ~70% on '{target_difficulty}' difficulty and ~30% on adjacent levels to stretch the learner."
    else:
        diff_directive = "Produce a balanced progression across easy (basic), medium (intermediate), and advanced (production architecture)."

    if target_type in VALID_TYPES:
        type_directive = f"EVERY single question MUST have type='{target_type}'."
        if target_type == "coding":
            type_directive += (
                " Include function_name, starter_code (valid Python def), sample_input, sample_output, "
                "constraints, complexity, correct_answer (complete Python 3 solution using only basic stdlib modules), and "
                "test_cases (array of 3-5 objects: {name, input: {argument_name: value}, expected}; JSON values only)."
            )
    else:
        type_directive = (
            "Mix types: 'mcq', 'multiselect', 'debugging', 'interview', 'scenario'"
            + (", and 'output' (exact command/code output prediction)" if topic in {"python", "sql", "redis", "streamlit"} else "")
            + "."
        )

    grounding_directive = (
        "Ground EVERY question strictly in the live web documentation excerpt below."
        if len(web_text) >= 200
        else "Use authoritative, up-to-date official documentation knowledge for this topic."
    )

    prompt = (
        f"You are an expert technical interviewer creating high-signal quiz questions for '{topic_name}'.\n"
        f"{grounding_directive}\n"
        f"{diff_directive}\n"
        f"Generate exactly {batch_size} diverse, non-overlapping questions. {type_directive}\n"
        "Return ONLY valid JSON: {\"questions\": [ ... ]}. Each question object MUST have:\n"
        "- subtopic (short string)\n"
        "- difficulty ('easy' | 'medium' | 'advanced')\n"
        "- type ('mcq' | 'multiselect' | 'debugging' | 'interview' | 'scenario' | 'output' | 'coding')\n"
        "- Escape all backslashes and double quotes properly inside JSON strings.\n"
        "- question (clear, specific technical question)\n"
        "- options (array of exactly 4 distinct strings; required for mcq & multiselect)\n"
        "- correct_answer (0-based int for mcq; list of 0-based ints for multiselect; concise model answer string for others)\n"
        "- keywords (array of 3-5 grading keywords for debugging/interview/scenario)\n"
        "- explanation (concise 1-2 sentence technical explanation)\n"
        "- hints (array of EXACTLY 3 progressive hints from gentle nudge to near-answer)\n"
        "- tags (array of 3-4 lowercase tags)\n\n"
        f"{UNTRUSTED_RULE}\n"
        f"{wrap_untrusted('documentation', f'Title: {title}' + chr(10) + web_text[:9500])}"
    )

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.35,
            "maxOutputTokens": 6144,
            "responseMimeType": "application/json",
        },
        "safetySettings": SAFETY_SETTINGS,
    }

    models_to_try = [
        settings.gemini_fast_model,
        "gemini-flash-lite-latest",
        "gemini-flash-latest",
        settings.gemini_vision_model,
    ]
    seen_models: list[str] = []
    for m in models_to_try:
        if m and m not in seen_models:
            seen_models.append(m)

    last_err = ""
    async with httpx.AsyncClient(timeout=35.0) as client:
        for model_name in seen_models:
            url = GEMINI_GEN_URL.format(model=model_name)
            for attempt in range(2):
                started = time.perf_counter()
                finish_reason = "unknown"
                raw_len = 0
                try:
                    consume_ai_call()
                    resp = await client.post(
                        url,
                        headers={"x-goog-api-key": settings.google_api_key},
                        json=payload,
                    )
                    if resp.status_code in {404, 429, 500, 502, 503, 504}:
                        last_err = f"{model_name} HTTP {resp.status_code}"
                        logger.warning(
                            "web_sync transient error model=%s attempt=%d status=%d latency_ms=%.1f",
                            model_name,
                            attempt + 1,
                            resp.status_code,
                            round((time.perf_counter() - started) * 1000, 1),
                        )
                        if resp.status_code == 404 or attempt == 1:
                            break
                        await asyncio.sleep(0.8)
                        continue
                    resp.raise_for_status()
                    body = resp.json()
                    cand0 = body["candidates"][0]
                    finish_reason = str(cand0.get("finishReason", "unknown"))
                    usage = body.get("usageMetadata", {})
                    logger.info(
                        "web_sync model=%s attempt=%d topic=%s finish=%s latency_ms=%.1f in_tokens=%s out_tokens=%s",
                        model_name,
                        attempt + 1,
                        topic,
                        finish_reason,
                        round((time.perf_counter() - started) * 1000, 1),
                        usage.get("promptTokenCount"),
                        usage.get("candidatesTokenCount"),
                    )
                    raw_text = extract_text(body)
                    raw_len = len(raw_text)
                    parsed = _extract_json_payload(raw_text)
                    q_list = parsed.get("questions", []) if isinstance(parsed, dict) else parsed
                    if isinstance(q_list, list) and q_list:
                        return q_list, model_name
                    last_err = f"{model_name}: empty questions list"
                    break
                except AIBudgetExceeded:
                    raise
                except json.JSONDecodeError as exc:
                    last_err = f"{model_name}: JSONDecodeError"
                    logger.warning(
                        "web_sync bad json model=%s attempt=%d finish=%s chars=%d latency_ms=%.1f err=%s",
                        model_name,
                        attempt + 1,
                        finish_reason,
                        raw_len,
                        round((time.perf_counter() - started) * 1000, 1),
                        exc,
                    )
                    if attempt == 0:
                        await asyncio.sleep(0.5)
                        continue
                    break
                except Exception as exc:
                    last_err = f"{model_name}: {exc}"
                    logger.warning(
                        "web_sync failed model=%s attempt=%d latency_ms=%.1f err=%s",
                        model_name,
                        attempt + 1,
                        round((time.perf_counter() - started) * 1000, 1),
                        type(exc).__name__,
                    )
                    break

    raise RuntimeError(f"Gemini web question synthesis failed ({last_err})")


async def _verify_choice_questions(questions: list[dict[str, Any]], settings: Settings) -> set[str]:
    """Have the model answer choice questions without seeing the key; return ids where it agrees."""
    if not questions:
        return set()
    listing = [{"item": n, "type": q["type"], "question": q["question"], "options": q["options"]} for n, q in enumerate(questions)]
    payload = {
        "systemInstruction": {"parts": [{"text": (
            "Answer each technical question yourself. 'mcq' has exactly one correct option; 'multiselect' may have several. "
            "If a question is ambiguous or no option is right, return an empty list. "
            'Return ONLY JSON: {"answers": [{"item": int, "correct": [0-based option indexes]}]}. ' + UNTRUSTED_RULE
        )}]},
        "contents": [{"role": "user", "parts": [{"text": wrap_untrusted("questions", json.dumps(listing))}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        "safetySettings": SAFETY_SETTINGS,
    }
    consume_ai_call()
    async with httpx.AsyncClient(timeout=35.0) as client:
        resp = await client.post(
            GEMINI_GEN_URL.format(model=settings.gemini_vision_model),
            headers={"x-goog-api-key": settings.google_api_key},
            json=payload,
        )
        resp.raise_for_status()
        parsed = _extract_json_payload(extract_text(resp.json()))
    agreed: set[str] = set()
    for ans in parsed.get("answers", []) if isinstance(parsed, dict) else []:
        index = ans.get("item") if isinstance(ans, dict) else None
        if type(index) is int and 0 <= index < len(questions) and isinstance(ans.get("correct"), list):
            key = questions[index]["correct_answer"]
            if sorted(map(str, ans["correct"])) == sorted(map(str, key if isinstance(key, list) else [key])):
                agreed.add(questions[index]["id"])
    return agreed


def _coding_solution_passes(q: dict[str, Any], settings: Settings) -> bool:
    """Only keep generated coding questions whose own solution passes their own tests."""
    tests = q["test_cases"]
    if not settings.allow_server_code_exec or len(tests) < 2:
        return False
    if not all(isinstance(t, dict) and isinstance(t.get("input"), dict) and "expected" in t for t in tests):
        return False
    spec = {"id": q["id"], "function_name": q["function_name"], "sample_tests": tests}
    return run_code_sandboxed(spec, q["correct_answer"], timeout_sec=settings.code_timeout_sec).all_passed


async def filter_verified_questions(questions: list[dict[str, Any]], settings: Settings) -> list[dict[str, Any]]:
    """Drop generated questions whose answers could not be confirmed. Fails closed."""
    choice = [q for q in questions if q["type"] in {"mcq", "multiselect"}]
    try:
        confirmed = await _verify_choice_questions(choice, settings)
    except Exception as exc:
        logger.warning("web_sync verification failed (%s); dropping %d choice questions.", type(exc).__name__, len(choice))
        confirmed = set()
    for q in questions:
        if q["type"] == "coding" and await asyncio.to_thread(_coding_solution_passes, q, settings):
            confirmed.add(q["id"])
    checked_types = {"mcq", "multiselect", "coding"}
    return [q for q in questions if q["type"] not in checked_types or q["id"] in confirmed]


async def sync_web_questions_for_topic(
    topic: str,
    db: NoteForgeDB,
    settings: Settings,
    target_difficulty: str = "adaptive",
    batch_size: int = 8,
    custom_url: str = "",
    target_type: str = "mixed",
    strict_difficulty: bool = False,
    session_id: str = GLOBAL_KEY,
) -> dict[str, Any]:
    """Fetch live web docs for a topic, generate adaptive questions via Gemini, persist to SQLite, and hot-load."""
    topic_key = topic.strip().lower()
    if topic_key not in TOPIC_WEB_SOURCES:
        topic_key = "python"

    stats = db.get_topic_stats(topic_key, session_id)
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

    if custom_url.strip():
        parsed_url = urlparse(custom_url.strip())
        if parsed_url.scheme != "https" or parsed_url.hostname not in TRUSTED_DOC_HOSTS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Custom sync URLs must be https links to one of the supported documentation sites.",
            )

    urls = TOPIC_WEB_SOURCES[topic_key]
    cursor = stats["sync_cursor"] % len(urls)
    candidates = (
        [custom_url.strip()]
        if custom_url.strip()
        else [urls[(cursor + i) % len(urls)] for i in range(min(2, len(urls)))]
    )

    target_url, title, web_text = "", "", ""
    for cand in candidates:
        try:
            t_title, t_text = await fetch_live_web_text(cand)
            if len(t_text) >= 120:
                target_url, title, web_text = cand, t_title, t_text
                break
        except Exception as exc:
            logger.warning("web_sync fetch failed for %s (%s: %s)", cand, type(exc).__name__, exc)
            continue

    # JS-rendered doc sites (like ai.google.dev) may return < 120 chars to httpx:
    # never abort — fall back directly to Gemini synthesis for the topic.
    if not web_text:
        logger.info("web_sync using direct Gemini synthesis fallback for topic=%s", topic_key)
        target_url = candidates[0] if candidates else ""
        title = f"{TOPIC_NAME_MAP.get(topic_key, topic_key)} Live Reference"
        web_text = (
            f"Generate accurate, up-to-date {TOPIC_NAME_MAP.get(topic_key, topic_key)} technical interview "
            f"questions covering real-world production concepts, APIs, edge cases, and best practices."
        )

    raw_questions, used_model = await _call_gemini_for_questions(
        topic=topic_key,
        target_difficulty=effective_diff,
        title=title,
        web_text=web_text,
        batch_size=max(1, min(15, batch_size)),
        settings=settings,
        target_type=target_type,
        strict_difficulty=strict_difficulty,
    )

    fallback_diff = effective_diff if effective_diff in VALID_DIFFICULTIES else "medium"
    validated: list[dict[str, Any]] = []
    for raw_q in raw_questions:
        if isinstance(raw_q, dict):
            norm = _normalize_generated_question(
                raw_q,
                topic_key,
                target_url,
                fallback_diff,
                forced_type=target_type,
            )
            if norm:
                validated.append(norm)

    generated_count = len(validated)
    validated = await filter_verified_questions(validated, settings)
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
        "generated_count": generated_count,
        "rejected_count": generated_count - len(validated),
        "added_count": len(newly_saved),
        "registered_in_memory": registered,
        "total_web_questions": db.count_web_questions(),
    }


async def ensure_question_deficit(
    topic: str,
    difficulty: str,
    question_type: str,
    deficit: int,
    db: NoteForgeDB,
    settings: Settings,
    session_id: str = GLOBAL_KEY,
) -> dict[str, Any]:
    """Synchronously top up exact (topic, difficulty, type) questions via live web sync so 1-40 requests fill cleanly."""
    if deficit <= 0 or not settings.google_api_key:
        return {"added_count": 0, "status": "not_needed"}

    topics_pool = [topic] if topic and topic != "all" and topic in TOPIC_WEB_SOURCES else list(TOPIC_WEB_SOURCES.keys())
    strict_diff = difficulty in VALID_DIFFICULTIES
    remaining = min(40, deficit)
    total_added = 0
    rounds = 0
    last_error = ""
    max_rounds = 4  # up to 4 batches x 15 = 60 fresh questions

    while remaining > 0 and rounds < max_rounds:
        target_topic = topics_pool[rounds % len(topics_pool)]
        batch = min(15, max(remaining, 6))
        try:
            res = await sync_web_questions_for_topic(
                topic=target_topic,
                db=db,
                settings=settings,
                target_difficulty=difficulty if strict_diff else "adaptive",
                batch_size=batch,
                target_type=question_type if question_type in VALID_TYPES else "mixed",
                strict_difficulty=strict_diff,
                session_id=session_id,
            )
            added = int(res.get("added_count", 0))
            total_added += added
            remaining -= added
            if added == 0:
                last_error = res.get("message") or "Model returned 0 valid new questions."
                break
        except Exception as exc:
            last_error = str(exc)
            logger.warning("ensure_question_deficit stopped on round %d (%s: %s)", rounds + 1, type(exc).__name__, exc)
            break
        rounds += 1

    return {
        "added_count": total_added,
        "rounds": rounds,
        "status": "topped_up" if total_added else "error" if last_error else "unchanged",
        "error": last_error,
    }
