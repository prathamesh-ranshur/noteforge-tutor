"""Shared Gemini guardrails: call budget, safety settings, and safe response parsing."""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Protocol

from app.security import redact_sensitive

# Set per request by the session middleware; background tasks inherit it.
current_client: ContextVar[str] = ContextVar("current_client", default="system")

SAFETY_SETTINGS: list[dict[str, str]] = [
    {"category": category, "threshold": "BLOCK_MEDIUM_AND_ABOVE"}
    for category in (
        "HARM_CATEGORY_HARASSMENT",
        "HARM_CATEGORY_HATE_SPEECH",
        "HARM_CATEGORY_SEXUALLY_EXPLICIT",
        "HARM_CATEGORY_DANGEROUS_CONTENT",
    )
]


class AIBudgetExceeded(RuntimeError):
    """The app-wide or per-client daily Gemini call limit has been reached."""


class ModelResponseBlocked(RuntimeError):
    """Gemini returned no usable text (safety block or empty response)."""


class _BudgetStore(Protocol):
    def try_consume_ai_call(self, client: str, daily_limit: int, client_limit: int) -> bool: ...


_store: _BudgetStore | None = None
_daily_limit = 0
_client_limit = 0


def configure_budget(store: _BudgetStore | None, daily_limit: int, client_limit: int) -> None:
    global _store, _daily_limit, _client_limit
    _store, _daily_limit, _client_limit = store, daily_limit, client_limit


def consume_ai_call() -> None:
    """Count one outbound Gemini request. Call immediately before every request, retries included."""
    if _store is None:
        return
    if not _store.try_consume_ai_call(current_client.get(), _daily_limit, _client_limit):
        raise AIBudgetExceeded("The daily AI limit has been reached. Please try again tomorrow.")


def extract_text(body: dict[str, Any]) -> str:
    """Return the model's visible text with secrets redacted, or raise if it was blocked or empty."""
    candidates = body.get("candidates") or []
    if not candidates:
        reason = (body.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise ModelResponseBlocked(f"Gemini returned no answer ({reason}).")
    first = candidates[0]
    parts = (first.get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text", "")) for p in parts if not p.get("thought")).strip()
    if not text:
        raise ModelResponseBlocked(f"Gemini returned no text ({first.get('finishReason', 'unknown')}).")
    return redact_sensitive(text, include_pii=False)


def user_message_for(exc: Exception) -> str:
    """Friendly error text that never exposes internal exception details."""
    if isinstance(exc, (AIBudgetExceeded, ModelResponseBlocked)):
        return str(exc)
    return "The AI service is temporarily unavailable. Please retry in a moment."
