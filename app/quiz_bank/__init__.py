"""Built-in Question Bank registry with automatic unique-ID validation."""

from __future__ import annotations

from typing import Any

from app.quiz_bank.data_ai_cloud import AI_CLOUD_QUESTIONS
from app.quiz_bank.data_core import CORE_QUESTIONS
from app.quiz_bank.data_expansion import EXPANSION_QUESTIONS

ALL_TOPICS: list[dict[str, str]] = [
    {"id": "python", "name": "Python Docs & Core Python"},
    {"id": "genai", "name": "Generative AI"},
    {"id": "agentic_ai", "name": "Agentic AI"},
    {"id": "fde", "name": "Forward Deployed Engineering (FDE)"},
    {"id": "redis", "name": "Redis"},
    {"id": "chromadb", "name": "ChromaDB"},
    {"id": "sql", "name": "SQL & Database Concepts"},
    {"id": "vercel", "name": "Vercel"},
    {"id": "render", "name": "Render"},
    {"id": "streamlit", "name": "Streamlit"},
    {"id": "llm", "name": "LLMs (Large Language Models)"},
]

QUESTION_BANK: list[dict[str, Any]] = CORE_QUESTIONS + AI_CLOUD_QUESTIONS + EXPANSION_QUESTIONS


def _validate_bank() -> None:
    seen: set[str] = set()
    for q in QUESTION_BANK:
        qid = q["id"]
        if qid in seen:
            raise ValueError(f"Duplicate question ID detected in built-in bank: {qid}")
        seen.add(qid)
        assert len(q.get("hints", [])) == 3, f"Question {qid} must have exactly 3 progressive hints."


_validate_bank()


def get_question_bank() -> list[dict[str, Any]]:
    return QUESTION_BANK


def get_question_by_id(qid: str) -> dict[str, Any] | None:
    for q in QUESTION_BANK:
        if q["id"] == qid:
            return q
    return None
