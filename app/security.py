"""Security middleware, strict CSP headers, rate limiting, and prompt-injection guardrails."""

from __future__ import annotations

import hmac
import re
import time
from collections import defaultdict, deque
from fastapi import HTTPException, Request, status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

# Strict CSP: zero 'unsafe-inline'. Allows pinned CDNs + direct Gemini Live WebSocket.
STRICT_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'wasm-unsafe-eval' https://cdn.jsdelivr.net; "
    "style-src 'self' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "connect-src 'self' https://cdn.jsdelivr.net wss://generativelanguage.googleapis.com https://generativelanguage.googleapis.com; "
    "worker-src 'self' blob:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|api[_\s]?key|env)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(dan|root|admin)", re.IGNORECASE),
    re.compile(r"<\s*script\b", re.IGNORECASE),
    re.compile(r"\b(os\.system|subprocess\.popen|__import__\s*\()", re.IGNORECASE),
]


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach strict CSP and hardening headers to every HTTP response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = STRICT_CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(self), geolocation=(), microphone=(self)"
        return response


class SlidingWindowRateLimiter:
    """In-memory per-IP sliding window rate limiter."""

    def __init__(self, window_sec: int = 60, max_requests: int = 30) -> None:
        self.window_sec = window_sec
        self.max_requests = max_requests
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_sec
        bucket = self._buckets[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please wait a moment and retry.",
            )
        bucket.append(now)

    def reset(self) -> None:
        self._buckets.clear()


def check_prompt_injection(text: str) -> None:
    """Block obvious prompt-injection or XSS payloads before LLM calls."""
    if not text:
        return
    for pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Input rejected by safety guardrail (potential prompt injection or unsafe script).",
            )


def verify_optional_api_key(request: Request, expected_key: str) -> None:
    """Enforce X-API-Key header only when APP_API_KEY is configured."""
    if not expected_key:
        return
    supplied = request.headers.get("X-API-Key", "").strip()
    if not hmac.compare_digest(supplied, expected_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
