"""Multi-turn Gemini AI Tutor Chatbot and Real-Time Web URL Content Analyzer (with SSRF protection)."""

from __future__ import annotations

import json
import logging
import re
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException, status

from app.config import Settings
from app.gemini import SAFETY_SETTINGS, consume_ai_call, extract_text, user_message_for
from app.safe_fetch import fetch_public_page
from app.security import UNTRUSTED_RULE, sanitize_untrusted, wrap_untrusted

logger = logging.getLogger(__name__)
GEMINI_GEN_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class _CleanTextHTMLParser(HTMLParser):
    """Lightweight stdlib HTML-to-text extractor skipping script/style/nav boilerplate."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "iframe"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t in {"h1", "h2", "h3", "p", "li", "br"} and self._skip_depth == 0:
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text:
            return
        if self._in_title:
            self.title_parts.append(text)
        if self._skip_depth == 0:
            self.chunks.append(text + " ")


def extract_clean_text(html: str, fallback_title: str) -> tuple[str, str]:
    """Strip HTML tags and collapse whitespace into clean readable study notes."""
    parser = _CleanTextHTMLParser()
    parser.feed(html)
    title = " ".join(parser.title_parts).strip() or fallback_title
    raw_text = "".join(parser.chunks)
    lines = [re.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines()]
    cleaned = "\n\n".join(line for line in lines if len(line) > 25)
    return title[:120], cleaned[:14000]


async def fetch_and_explain_url(
    url: str,
    settings: Settings,
    question: str = "",
) -> dict[str, Any]:
    """Fetch a public webpage in real time (validating every redirect hop), extract text, and explain via Gemini."""
    try:
        page = await fetch_public_page(url, "NoteForgeTutor/1.1 (+https://vercel.app)")
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("web_fetch failed (%s: %s)", type(exc).__name__, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch that page. Check the link or try another one.",
        ) from exc

    safe_url, content_type, raw_body = page.url, page.content_type, page.text[:250_000]
    if "html" in content_type.lower() or "<html" in raw_body[:500].lower():
        title, extracted_text = extract_clean_text(raw_body, urlparse(safe_url).netloc)
    else:
        title = urlparse(safe_url).netloc
        extracted_text = raw_body[:14000].strip()

    if len(extracted_text) < 40:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not extract enough readable text from that page (it may require login or JavaScript rendering).",
        )

    explanation = await _summarize_web_content(title, extracted_text, question, settings)
    return {
        "url": safe_url,
        "title": title,
        "extracted_text": extracted_text,
        "summary": explanation["summary"],
        "key_takeaways": explanation["key_takeaways"],
        "analogy": explanation["analogy"],
        "source": explanation["source"],
        "model": settings.gemini_fast_model,
    }


async def _summarize_web_content(
    title: str,
    text: str,
    question: str,
    settings: Settings,
) -> dict[str, Any]:
    if not settings.google_api_key:
        first_para = text.split("\n\n")[0][:320]
        return {
            "source": "offline-fallback",
            "summary": f"Loaded '{title}' from the web. {first_para}",
            "key_takeaways": [
                "Content was extracted in real time and forged into flashcards.",
                "Set GOOGLE_API_KEY in .env to enable full Gemini simple-English synthesis.",
            ],
            "analogy": "Think of this like highlighting the key paragraphs of a textbook chapter before studying.",
        }

    url = GEMINI_GEN_URL.format(model=settings.gemini_fast_model)
    prompt = (
        "You are NoteForge Tutor. Explain the following live webpage content in simple, beginner-friendly English. "
        "Return ONLY valid JSON with keys: summary (string, 3-4 simple sentences), "
        "key_takeaways (list of 4 concise bullet strings), analogy (1 everyday real-world analogy).\n"
        f"User Focus Question: {question or 'Explain the core concepts from basics to advanced.'}\n"
        f"{UNTRUSTED_RULE}\n"
        f"{wrap_untrusted('web page', f'Title: {title}' + chr(10) + text[:9000])}"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.25, "responseMimeType": "application/json"},
        "safetySettings": SAFETY_SETTINGS,
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            consume_ai_call()
            resp = await client.post(
                url,
                headers={"x-goog-api-key": settings.google_api_key},
                json=payload,
            )
            resp.raise_for_status()
            body = resp.json()
            usage = body.get("usageMetadata", {})
            logger.info(
                "web_summarize model=%s latency_ms=%.1f in_tokens=%s out_tokens=%s",
                settings.gemini_fast_model,
                round((time.perf_counter() - started) * 1000, 1),
                usage.get("promptTokenCount"),
                usage.get("candidatesTokenCount"),
            )
            raw = extract_text(body)
            parsed = json.loads(raw)
            return {
                "source": "gemini",
                "summary": str(parsed.get("summary", "")),
                "key_takeaways": list(parsed.get("key_takeaways", []))[:6],
                "analogy": str(parsed.get("analogy", "")),
            }
    except Exception as exc:
        logger.warning("web_summarize failed (%s: %s); using offline fallback.", type(exc).__name__, exc)
        first_para = text.split("\n\n")[0][:320]
        return {
            "source": "offline-fallback",
            "summary": f"Loaded '{title}'. {first_para}",
            "key_takeaways": ["Web content extracted and ready for study & Q&A."],
            "analogy": "Like turning a long web article into a compact study sheet.",
        }


async def chat_with_tutor(
    message: str,
    history: list[dict[str, str]],
    active_context: str,
    settings: Settings,
    citations: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Multi-turn Gemini AI Tutor chatbot that clears doubts using active notes, RAG citations, or code context."""
    safe_citations = citations or []
    if not settings.google_api_key:
        ctx_hint = f" (Context: {active_context[:100]}...)" if active_context else ""
        cite_hint = f" Grounded in {len(safe_citations)} note(s)." if safe_citations else ""
        return {
            "reply": (
                f'Great question about "{message}"!{ctx_hint}{cite_hint} '
                "Add your free GOOGLE_API_KEY in .env to unlock live multi-turn Gemini answers. "
                "Meanwhile, break the concept into: (1) Input, (2) Core rule/transform, and (3) Output."
            ),
            "source": "offline-fallback",
            "model": settings.gemini_fast_model,
            "citations": safe_citations,
        }

    contents: list[dict[str, Any]] = []
    for turn in history[-10:]:
        role = "model" if turn.get("role") == "model" else "user"
        txt = str(turn.get("text", "")).strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": sanitize_untrusted(txt[:2000])}]})

    system_text = (
        "You are NoteForge Tutor, a warm, crystal-clear AI study mentor. "
        "Clear the learner's doubts in simple everyday English using short paragraphs, concrete analogies, "
        "and tiny Python/code examples whenever helpful. Never be condescending. "
        "If the supplied notes do not answer a question about the learner's own material, say so plainly. "
        + UNTRUSTED_RULE
    )
    # Notes and page text go in the user turn, never the system prompt, so they carry no authority.
    reference_blocks: list[str] = []
    if safe_citations:
        system_text += " Cite the learner's notes as [1], [2], etc. when you use them."
        rag_block = "\n".join(
            f"[{i}] {c.get('title', 'Note')} ({c.get('source', 'note')}): {c.get('excerpt', '')}"
            for i, c in enumerate(safe_citations, 1)
        )
        reference_blocks.append(wrap_untrusted("learner notes", rag_block))
    if active_context.strip():
        reference_blocks.append(wrap_untrusted("current page", active_context[:6000]))
    question = f"Learner question: {message}" if reference_blocks else message
    contents.append({"role": "user", "parts": [{"text": "\n\n".join([*reference_blocks, question])}]})

    url = GEMINI_GEN_URL.format(model=settings.gemini_fast_model)
    payload = {
        "systemInstruction": {"parts": [{"text": system_text}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 900},
        "safetySettings": SAFETY_SETTINGS,
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            consume_ai_call()
            resp = await client.post(
                url,
                headers={"x-goog-api-key": settings.google_api_key},
                json=payload,
            )
            resp.raise_for_status()
            body = resp.json()
            usage = body.get("usageMetadata", {})
            logger.info(
                "chat_tutor model=%s latency_ms=%.1f in_tokens=%s out_tokens=%s",
                settings.gemini_fast_model,
                round((time.perf_counter() - started) * 1000, 1),
                usage.get("promptTokenCount"),
                usage.get("candidatesTokenCount"),
            )
            reply_text = extract_text(body)
            return {
                "reply": reply_text,
                "source": "gemini",
                "model": settings.gemini_fast_model,
                "citations": safe_citations,
            }
    except Exception as exc:
        logger.warning("chat_tutor failed (%s: %s); using offline fallback.", type(exc).__name__, exc)
        return {
            "reply": user_message_for(exc),
            "source": "offline-fallback",
            "model": settings.gemini_fast_model,
            "citations": safe_citations,
        }
