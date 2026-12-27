"""Intelligent Quiz Generator, Scoring Engine, Hint Tracker, and Performance Analyzer (Zero External AI APIs)."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any

from app.code_runner import run_code_sandboxed
from app.quiz_bank import ALL_TOPICS, get_question_bank, get_question_by_id

DIFFICULTY_MIX = {"easy": 0.35, "medium": 0.35, "advanced": 0.30}


def get_bank_metadata() -> dict[str, Any]:
    bank = get_question_bank()
    by_topic: dict[str, int] = defaultdict(int)
    by_diff: dict[str, int] = defaultdict(int)
    by_type: dict[str, int] = defaultdict(int)
    for q in bank:
        by_topic[q["topic"]] += 1
        by_diff[q["difficulty"]] += 1
        by_type[q["type"]] += 1
    return {
        "total_questions": len(bank),
        "topics": [{**t, "count": by_topic[t["id"]]} for t in ALL_TOPICS],
        "difficulties": dict(by_diff),
        "types": dict(by_type),
    }


def _strip_answers(q: dict[str, Any]) -> dict[str, Any]:
    """Return client-safe question payload without leaking answers until submission."""
    return {
        "id": q["id"],
        "topic": q["topic"],
        "topic_name": q["topic_name"],
        "subtopic": q["subtopic"],
        "difficulty": q["difficulty"],
        "type": q["type"],
        "question": q["question"],
        "options": q.get("options"),
        "starter_code": q.get("starter_code"),
        "function_name": q.get("function_name"),
        "sample_input": q.get("sample_input"),
        "sample_output": q.get("sample_output"),
        "constraints": q.get("constraints"),
        "hints": q.get("hints", []),
        "tags": q.get("tags", []),
        "estimated_sec": q.get("estimated_sec", 60),
    }


def _matches_query(q: dict[str, Any], query: str) -> bool:
    tokens = [tok for tok in query.lower().replace(",", " ").split() if len(tok) >= 2]
    if not tokens:
        return True
    haystack = " ".join(
        [
            q["topic"],
            q["topic_name"],
            q["subtopic"],
            q["question"],
            " ".join(q.get("tags", [])),
        ]
    ).lower()
    return any(tok in haystack for tok in tokens)


def generate_bank_quiz(
    topic: str = "all",
    difficulty: str = "mixed",
    question_type: str = "mixed",
    count: int = 10,
    query: str = "",
    interview_mode: bool = False,
) -> dict[str, Any]:
    """Select non-repeating questions dynamically with 35/35/30 mixed difficulty & type diversity."""
    pool = list(get_question_bank())

    if topic and topic != "all":
        pool = [q for q in pool if q["topic"] == topic]
    if query.strip():
        matched = [q for q in pool if _matches_query(q, query)]
        pool = matched
    if interview_mode:
        interview_types = {"interview", "scenario", "coding", "debugging"}
        filtered = [q for q in pool if q["type"] in interview_types]
        if filtered:
            pool = filtered
    elif question_type and question_type != "mixed":
        pool = [q for q in pool if q["type"] == question_type]

    if difficulty and difficulty != "mixed":
        pool = [q for q in pool if q["difficulty"] == difficulty]

    random.shuffle(pool)
    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if difficulty == "mixed" and pool:
        buckets = {
            "easy": [q for q in pool if q["difficulty"] == "easy"],
            "medium": [q for q in pool if q["difficulty"] == "medium"],
            "advanced": [q for q in pool if q["difficulty"] == "advanced"],
        }
        targets = {
            "easy": max(1, math.floor(count * DIFFICULTY_MIX["easy"])),
            "medium": max(1, math.floor(count * DIFFICULTY_MIX["medium"])),
            "advanced": max(1, count - math.floor(count * DIFFICULTY_MIX["easy"]) - math.floor(count * DIFFICULTY_MIX["medium"])),
        }
        for diff_key in ("easy", "medium", "advanced"):
            for q in buckets[diff_key][: targets[diff_key]]:
                if q["id"] not in seen_ids and len(selected) < count:
                    selected.append(q)
                    seen_ids.add(q["id"])

    for q in pool:
        if len(selected) >= count:
            break
        if q["id"] not in seen_ids:
            selected.append(q)
            seen_ids.add(q["id"])

    notice = None
    if len(selected) == 0:
        notice = "No questions matched your exact filters/query. Try broadening the topic, difficulty, or keyword."
    elif len(selected) < count:
        notice = f"Found {len(selected)} unique matching question(s) out of {count} requested (duplicates are never repeated)."

    return {
        "requested_count": count,
        "returned_count": len(selected),
        "interview_mode": interview_mode,
        "notice": notice,
        "questions": [_strip_answers(q) for q in selected],
    }


def run_bank_coding_question(
    question_id: str,
    code: str,
    timeout_sec: float = 2.0,
    max_output_bytes: int = 8192,
) -> dict[str, Any]:
    """Validate a built-in coding question against its predefined test cases inside the sandboxed runner."""
    q = get_question_by_id(question_id)
    if not q or q["type"] != "coding":
        return {"error": "Coding question not found.", "all_passed": False, "results": []}

    problem_spec = {
        "id": q["id"],
        "function_name": q["function_name"],
        "sample_tests": q.get("test_cases", []),
        "hidden_tests": [],
    }
    res = run_code_sandboxed(
        problem=problem_spec,
        code=code,
        mode="samples",
        timeout_sec=timeout_sec,
        max_output_bytes=max_output_bytes,
    )
    return res.model_dump()


def grade_and_analyze_quiz(
    answers: dict[str, Any],
    question_ids: list[str],
    hints_used_by_q: dict[str, int],
    elapsed_sec: int,
    coding_passed_ids: list[str],
) -> dict[str, Any]:
    """Grade all question formats, apply optional hint penalty, and produce full performance analytics."""
    total = len(question_ids)
    correct = 0
    incorrect = 0
    unattempted = 0
    total_hints = sum(int(v) for v in hints_used_by_q.values())
    coding_passed_set = set(coding_passed_ids)

    topic_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    diff_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    type_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    review: list[dict[str, Any]] = []

    raw_points = 0.0

    for qid in question_ids:
        q = get_question_by_id(qid)
        if not q:
            continue
        user_ans = answers.get(qid)
        hints_used = int(hints_used_by_q.get(qid, 0))
        q_type = q["type"]
        is_attempted = user_ans not in (None, "", [])
        is_correct = False

        if is_attempted:
            if q_type == "mcq":
                is_correct = int(user_ans) == int(q["correct_answer"])
            elif q_type == "multiselect":
                expected_set = sorted(int(x) for x in q["correct_answer"])
                got_set = sorted(int(x) for x in (user_ans if isinstance(user_ans, list) else []))
                is_correct = got_set == expected_set
            elif q_type == "output":
                norm = str(user_ans).strip().replace(" ", "")
                accepted = [str(a).strip().replace(" ", "") for a in q.get("accepted_answers", [q["correct_answer"]])]
                is_correct = norm in accepted
            elif q_type == "coding":
                is_correct = qid in coding_passed_set
            else:
                # Interview, debugging, scenario: keyword coverage rubric
                text_low = str(user_ans).lower()
                kws = [k.lower() for k in q.get("keywords", [])]
                hits = sum(1 for k in kws if k in text_low)
                is_correct = hits >= max(1, math.ceil(len(kws) * 0.4)) if kws else len(text_low) >= 20

        if not is_attempted:
            unattempted += 1
            status_label = "unattempted"
        elif is_correct:
            correct += 1
            # Small 5% penalty per hint used (max 15% per question)
            raw_points += max(0.85, 1.0 - 0.05 * hints_used)
            status_label = "correct"
        else:
            incorrect += 1
            status_label = "incorrect"

        t_name = q["topic_name"]
        topic_stats[t_name]["total"] += 1
        diff_stats[q["difficulty"]]["total"] += 1
        type_stats[q_type]["total"] += 1
        if is_correct:
            topic_stats[t_name]["correct"] += 1
            diff_stats[q["difficulty"]]["correct"] += 1
            type_stats[q_type]["correct"] += 1

        # Format human-readable correct answer for review
        if q_type == "mcq" and q.get("options"):
            correct_display = q["options"][q["correct_answer"]]
        elif q_type == "multiselect" and q.get("options"):
            correct_display = " | ".join(q["options"][i] for i in q["correct_answer"])
        else:
            correct_display = str(q["correct_answer"])

        review.append(
            {
                "id": qid,
                "topic_name": t_name,
                "subtopic": q["subtopic"],
                "difficulty": q["difficulty"],
                "type": q_type,
                "question": q["question"],
                "status": status_label,
                "user_answer": user_ans,
                "correct_answer": correct_display,
                "explanation": q["explanation"],
                "distractor_notes": q.get("distractor_notes"),
                "complexity": q.get("complexity"),
                "hints": q.get("hints", []),
                "hints_used": hints_used,
                "tags": q.get("tags", []),
            }
        )

    pct = round((raw_points / total) * 100, 1) if total else 0.0
    if pct >= 90:
        assessment = "Excellent"
    elif pct >= 75:
        assessment = "Good"
    elif pct >= 50:
        assessment = "Needs Improvement"
    else:
        assessment = "More Practice Required"

    weak_topics = [
        name
        for name, st in topic_stats.items()
        if st["total"] > 0 and (st["correct"] / st["total"]) < 0.7
    ]
    recommendations = (
        [f"Practice more Easy -> Medium questions in: {', '.join(weak_topics)}."]
        if weak_topics
        else ["Great mastery across all attempted topics! Try Advanced or Technical Interview Mode next."]
    )

    return {
        "total_questions": total,
        "correct": correct,
        "incorrect": incorrect,
        "unattempted": unattempted,
        "percentage": pct,
        "assessment": assessment,
        "elapsed_sec": elapsed_sec,
        "hints_used": total_hints,
        "coding_passed": len(coding_passed_set.intersection(question_ids)),
        "topic_performance": dict(topic_stats),
        "difficulty_performance": dict(diff_stats),
        "type_performance": dict(type_stats),
        "weak_areas": weak_topics,
        "recommendations": recommendations,
        "review": review,
    }
