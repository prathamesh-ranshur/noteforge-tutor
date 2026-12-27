"""Multi-turn Gemini AI Tutor Chatbot and Real-Time Web URL Content Analyzer (with SSRF protection)."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import HTTPException, status

from app.config import Settings

logger = logging.getLogger(__name__)
GEMINI_GEN_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MAX_REDIRECTS = 3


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


def validate_public_url(raw_url: str) -> str:
    """Block SSRF attempts targeting localhost, private LANs, or cloud metadata endpoints."""
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide a valid http:// or https:// URL.",
        )

    host = (parsed.hostname or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith(".local"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Private or local URLs are blocked by security policy.",
        )

    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Private or internal IP addresses are blocked.",
            )
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                resolved_ip = ipaddress.ip_address(info[4][0])
                if (
                    resolved_ip.is_private
                    or resolved_ip.is_loopback
                    or resolved_ip.is_link_local
                    or resolved_ip.is_reserved
                    or resolved_ip.is_multicast
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="URL resolves to a blocked private network address.",
                    )
        except socket.gaierror:
            pass

    return url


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
    current_url = validate_public_url(url)
    headers = {"User-Agent": "NoteForgeTutor/1.1 (+https://vercel.app)"}
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                resp = await client.get(current_url, headers=headers)
                if resp.is_redirect and "location" in resp.headers:
                    current_url = validate_public_url(urljoin(current_url, resp.headers["location"]))
                    continue
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "")
                raw_body = resp.text[:250_000]
                break
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Too many redirects while fetching URL.",
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not fetch URL in real time: {exc}",
        ) from exc

    safe_url = current_url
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
        f"Page Title: {title}\n"
        f"User Focus Question: {question or 'Explain the core concepts from basics to advanced.'}\n"
        f"Web Content:\n{text[:9000]}"
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.25, "responseMimeType": "application/json"},
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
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
            raw = body["candidates"][0]["content"]["parts"][0]["text"]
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
            contents.append({"role": role, "parts": [{"text": txt[:2000]}]})
    contents.append({"role": "user", "parts": [{"text": message}]})

    system_text = (
        "You are NoteForge Tutor, a warm, crystal-clear AI study mentor. "
        "Clear the learner's doubts in simple everyday English using short paragraphs, concrete analogies, "
        "and tiny Python/code examples whenever helpful. Never be condescending."
    )
    if safe_citations:
        rag_block = "\n".join(
            f"[{i}] {c.get('title', 'Note')} ({c.get('source', 'note')}): {c.get('excerpt', '')}"
            for i, c in enumerate(safe_citations, 1)
        )
        system_text += (
            "\n\nGrounded User Notes (ChromaDB RAG — cite as [1], [2], etc. when relevant):\n"
            f"{rag_block}"
        )
    if active_context.strip():
        system_text += f"\n\nActive Study / Webpage Context:\n{active_context[:6000]}"

    url = GEMINI_GEN_URL.format(model=settings.gemini_fast_model)
    payload = {
        "systemInstruction": {"parts": [{"text": system_text}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 900},
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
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
            reply_text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            return {
                "reply": reply_text,
                "source": "gemini",
                "model": settings.gemini_fast_model,
                "citations": safe_citations,
            }
    except Exception as exc:
        logger.warning("chat_tutor failed (%s: %s); using offline fallback.", type(exc).__name__, exc)
        return {
            "reply": f"Gemini chatbot temporarily fell back ({type(exc).__name__}: {exc}). Check your GOOGLE_API_KEY or retry in a moment.",
            "source": "offline-fallback",
            "model": settings.gemini_fast_model,
            "citations": safe_citations,
        }
