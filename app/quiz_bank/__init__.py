"""Question Bank registry with built-in seed + 40 GfG Python problems + live SQLite web-synced questions."""

from __future__ import annotations

from typing import Any

from app.gfg_bank import GFG_PROBLEMS
from app.quiz_bank.data_ai_cloud import AI_CLOUD_QUESTIONS
from app.quiz_bank.data_core import CORE_QUESTIONS
from app.quiz_bank.data_expansion import EXPANSION_QUESTIONS
from app.quiz_bank.data_topics import build_topic_questions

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


def _bridge_gfg_coding_questions() -> list[dict[str, Any]]:
    """Expose all 40 verified GeeksforGeeks Python problems inside the Quiz Arena."""
    bridged: list[dict[str, Any]] = []
    for p in GFG_PROBLEMS:
        sample = p["sample_tests"][0]
        raw_constraints = p["constraints"]
        constraints_text = "; ".join(raw_constraints) if isinstance(raw_constraints, list) else str(raw_constraints)
        bridged.append({
            "id": f"quiz_{p['id']}",
            "topic": "python",
            "topic_name": "Python Docs & Core Python",
            "subtopic": f"GfG · {p['category']}",
            "difficulty": p["difficulty"],
            "type": "coding",
            "question": f"**{p['title']}**: {p['description']}",
            "function_name": p["function_name"],
            "starter_code": p["starter_code"],
            "sample_input": str(sample["input"]),
            "sample_output": str(sample["expected"]),
            "constraints": constraints_text,
            "test_cases": p["sample_tests"] + p["hidden_tests"],
            "correct_answer": p["solution_code"],
            "explanation": f"{p['hint']} ({p['complexity']})",
            "complexity": p["complexity"],
            "hints": [
                f"Category: {p['category']} — identify the right data structure or pointer pattern first.",
                p["hint"],
                f"Target complexity: {p['complexity']}. Check edge cases like empty/single-item inputs.",
            ],
            "tags": ["python", "coding", "gfg", p["category"].lower()],
            "estimated_sec": 180 if p["difficulty"] == "easy" else 300,
        })
    return bridged


QUESTION_BANK: list[dict[str, Any]] = (
    CORE_QUESTIONS
    + AI_CLOUD_QUESTIONS
    + EXPANSION_QUESTIONS
    + _bridge_gfg_coding_questions()
    + build_topic_questions({t["id"]: t["name"] for t in ALL_TOPICS})
)

_QUESTION_BY_ID: dict[str, dict[str, Any]] = {}


def _validate_bank() -> None:
    seen: set[str] = set()
    for q in QUESTION_BANK:
        qid = q["id"]
        if qid in seen:
            raise ValueError(f"Duplicate question ID detected in built-in bank: {qid}")
        seen.add(qid)
        assert len(q.get("hints", [])) == 3, f"Question {qid} must have exactly 3 progressive hints."
        _QUESTION_BY_ID[qid] = q


_validate_bank()


def register_dynamic_questions(questions: list[dict[str, Any]]) -> int:
    """Hot-load real-time web-synced questions into the live in-memory bank without duplicates."""
    added = 0
    for q in questions:
        qid = q.get("id")
        if not qid or qid in _QUESTION_BY_ID:
            continue
        if len(q.get("hints", [])) != 3:
            continue
        QUESTION_BANK.append(q)
        _QUESTION_BY_ID[qid] = q
        added += 1
    return added


def get_web_synced_count() -> int:
    return sum(1 for q in QUESTION_BANK if q.get("web_synced"))


def get_question_bank() -> list[dict[str, Any]]:
    return QUESTION_BANK


def get_question_by_id(qid: str) -> dict[str, Any] | None:
    return _QUESTION_BY_ID.get(qid)
