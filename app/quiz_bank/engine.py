"""Intelligent Adaptive Quiz Generator, Scoring Engine, Hint Tracker, and Performance Analyzer (Zero External AI APIs)."""

from __future__ import annotations

import hashlib
import math
import random
from collections import OrderedDict, defaultdict
from typing import Any

from app.answer_grader import OPEN_TYPES, OpenGrade, keyword_estimate
from app.code_runner import run_code_sandboxed
from app.quiz_bank import ALL_TOPICS, get_question_bank, get_question_by_id, get_web_synced_count

DEFAULT_DIFFICULTY_MIX = {"easy": 0.35, "medium": 0.35, "advanced": 0.30}


class AdaptiveQuizTracker:
    """Dynamically adapts difficulty weights & question priority from user quiz performance."""

    def __init__(self) -> None:
        self.topic_correct: dict[str, int] = defaultdict(int)
        self.topic_total: dict[str, int] = defaultdict(int)
        self.missed_ids: set[str] = set()
        self.seen_ids: set[str] = set()

    def record_result(self, topic_id: str, qid: str, is_correct: bool) -> None:
        self.topic_total[topic_id] += 1
        self.seen_ids.add(qid)
        if is_correct:
            self.topic_correct[topic_id] += 1
            self.missed_ids.discard(qid)
        else:
            self.missed_ids.add(qid)

    def get_topic_accuracy(self, topic_id: str) -> float | None:
        if topic_id == "all":
            tot = sum(self.topic_total.values())
            if tot == 0:
                return None
            return sum(self.topic_correct.values()) / tot
        tot = self.topic_total.get(topic_id, 0)
        if tot == 0:
            return None
        return self.topic_correct.get(topic_id, 0) / tot

    def compute_adaptive_mix(self, topic_id: str) -> tuple[dict[str, float], str]:
        acc = self.get_topic_accuracy(topic_id)
        if acc is None:
            return DEFAULT_DIFFICULTY_MIX, "Baseline Adaptive Mix (35% Easy / 35% Medium / 30% Advanced)"
        pct = round(acc * 100)
        if acc < 0.55:
            return (
                {"easy": 0.60, "medium": 0.35, "advanced": 0.05},
                f"Adaptive Rebuilding ({pct}% accuracy -> 60% Easy / 35% Medium / 5% Advanced)",
            )
        if acc <= 0.80:
            return (
                {"easy": 0.25, "medium": 0.55, "advanced": 0.20},
                f"Adaptive Growth ({pct}% accuracy -> 25% Easy / 55% Medium / 20% Advanced)",
            )
        return (
            {"easy": 0.10, "medium": 0.30, "advanced": 0.60},
            f"Adaptive Mastery ({pct}% accuracy -> 10% Easy / 30% Medium / 60% Advanced)",
        )

    def reset(self) -> None:
        self.topic_correct.clear()
        self.topic_total.clear()
        self.missed_ids.clear()
        self.seen_ids.clear()


MAX_TRACKERS = 1000
_TRACKERS: OrderedDict[str, AdaptiveQuizTracker] = OrderedDict()


def get_tracker(session_id: str) -> AdaptiveQuizTracker:
    """Return one visitor's tracker, dropping the least recently used beyond the cap."""
    tracker = _TRACKERS.setdefault(session_id, AdaptiveQuizTracker())
    _TRACKERS.move_to_end(session_id)
    while len(_TRACKERS) > MAX_TRACKERS:
        _TRACKERS.popitem(last=False)
    return tracker


def option_order(session_id: str, qid: str, count: int) -> list[int]:
    """Stable per-visitor option order: position shown -> index in the stored question."""
    seed = hashlib.sha256(f"{session_id}|{qid}".encode("utf-8")).digest()
    order = list(range(count))
    random.Random(seed).shuffle(order)
    return order


def _stored_index(shown: Any, order: list[int]) -> int | None:
    """Map a submitted option position back to the stored index, or None if it is not valid."""
    if isinstance(shown, bool):
        return None
    try:
        position = int(shown)
    except (TypeError, ValueError, OverflowError):
        return None
    return order[position] if 0 <= position < len(order) else None


def coding_problem_spec(q: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": q["id"],
        "function_name": q["function_name"],
        "sample_tests": q.get("test_cases", []),
        "hidden_tests": [],
    }


def get_bank_metadata(session_id: str) -> dict[str, Any]:
    tracker = get_tracker(session_id)
    bank = get_question_bank()
    by_topic: dict[str, int] = defaultdict(int)
    by_diff: dict[str, int] = defaultdict(int)
    by_type: dict[str, int] = defaultdict(int)
    for q in bank:
        by_topic[q["topic"]] += 1
        by_diff[q["difficulty"]] += 1
        by_type[q["type"]] += 1
    _, adaptive_label = tracker.compute_adaptive_mix("all")
    return {
        "total_questions": len(bank),
        "topics": [{**t, "count": by_topic[t["id"]]} for t in ALL_TOPICS],
        "difficulties": dict(by_diff),
        "types": dict(by_type),
        "web_synced_questions": get_web_synced_count(),
        "adaptive_status": adaptive_label,
        "seen_count": len(tracker.seen_ids),
        "missed_queue": len(tracker.missed_ids),
    }


def _strip_answers(q: dict[str, Any], session_id: str) -> dict[str, Any]:
    """Return client-safe question payload, with options shuffled and answers withheld until submission."""
    options = q.get("options")
    if options:
        options = [options[i] for i in option_order(session_id, q["id"], len(options))]
    return {
        "id": q["id"],
        "topic": q["topic"],
        "topic_name": q["topic_name"],
        "subtopic": q["subtopic"],
        "difficulty": q["difficulty"],
        "type": q["type"],
        "question": q["question"],
        "options": options,
        "starter_code": q.get("starter_code"),
        "function_name": q.get("function_name"),
        "sample_input": q.get("sample_input"),
        "sample_output": q.get("sample_output"),
        "constraints": q.get("constraints"),
        "hints": q.get("hints", []),
        "tags": q.get("tags", []),
        "source_url": q.get("source_url"),
        "web_synced": bool(q.get("web_synced", False)),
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


def _rank_pool(
    pool: list[dict[str, Any]], tracker: AdaptiveQuizTracker, recent_ids: list[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split into new questions (random order) and seen ones (missed first, then longest ago)."""
    last_seen = {qid: n for n, qid in enumerate(recent_ids, 1)}
    fresh = [q for q in pool if q["id"] not in last_seen and q["id"] not in tracker.seen_ids]
    random.shuffle(fresh)
    fresh_ids = {q["id"] for q in fresh}
    seen = [q for q in pool if q["id"] not in fresh_ids]
    seen.sort(key=lambda q: (q["id"] not in tracker.missed_ids, last_seen.get(q["id"], 0), random.random()))
    return fresh, seen


def _level_targets(count: int, mix: dict[str, float]) -> dict[str, int]:
    easy, medium = math.floor(count * mix["easy"]), math.floor(count * mix["medium"])
    return {"easy": easy, "medium": medium, "advanced": count - easy - medium}


def generate_bank_quiz(
    session_id: str,
    topic: str = "all",
    difficulty: str = "mixed",
    question_type: str = "mixed",
    count: int = 10,
    query: str = "",
    interview_mode: bool = False,
    allow_repeats: bool = False,
    recent_ids: list[str] | None = None,
    fill_other_types: bool = False,
) -> dict[str, Any]:
    """Pick questions for one quiz. A question never appears twice in the same quiz.

    With allow_repeats, up to a fifth of the quiz reviews questions from earlier quizzes, missed ones first.
    Without it, earlier questions return only when there are not enough new ones. The chosen topic, level
    and search words always apply; fill_other_types relaxes only the question type.
    """
    tracker = get_tracker(session_id)
    base = list(get_question_bank())
    if topic and topic != "all":
        base = [q for q in base if q["topic"] == topic]
    if query.strip():
        base = [q for q in base if _matches_query(q, query)]
    use_adaptive = difficulty in {"mixed", "adaptive", ""}
    if not use_adaptive:
        base = [q for q in base if q["difficulty"] == difficulty]

    if interview_mode:
        interview_types = {"interview", "scenario", "coding", "debugging"}
        pool = [q for q in base if q["type"] in interview_types]
    elif question_type and question_type != "mixed":
        pool = [q for q in base if q["type"] == question_type]
    else:
        pool = base

    adaptive_mix, adaptive_label = tracker.compute_adaptive_mix(topic or "all")
    room = _level_targets(count, adaptive_mix) if use_adaptive else {difficulty: count}
    selected: list[dict[str, Any]] = []
    chosen: set[str] = set()

    def take(candidates: list[dict[str, Any]], limit: int, respect_levels: bool = True) -> None:
        for q in candidates:
            if limit <= 0 or len(selected) >= count:
                return
            if q["id"] in chosen or (respect_levels and room.get(q["difficulty"], 0) <= 0):
                continue
            selected.append(q)
            chosen.add(q["id"])
            room[q["difficulty"]] = room.get(q["difficulty"], 0) - 1
            limit -= 1

    fresh, seen = _rank_pool(pool, tracker, recent_ids or [])
    seen_ids = {q["id"] for q in seen}
    if allow_repeats:
        take(seen, count // 5)
    take(fresh, count)
    take(fresh, count, respect_levels=False)
    take(seen, count, respect_levels=False)
    matching = len(selected)
    if fill_other_types and matching < count and len(pool) < len(base):
        other_fresh, other_seen = _rank_pool([q for q in base if q["id"] not in chosen], tracker, recent_ids or [])
        seen_ids |= {q["id"] for q in other_seen}
        take([*other_fresh, *other_seen], count, respect_levels=False)

    order = {"easy": 0, "medium": 1, "advanced": 2}
    selected.sort(key=lambda q: (order[q["difficulty"]], random.random()))
    repeated_count = sum(q["id"] in seen_ids for q in selected)

    notices: list[str] = []
    if not selected:
        notices.append("No questions match these filters. Try a different topic, level, or search.")
    else:
        if len(selected) > matching:
            notices.append(
                f"Only {matching} question(s) of this type are available here, so {len(selected) - matching} "
                "of other types were added at the same level."
            )
        if len(selected) < count:
            notices.append(f"Found {len(selected)} different question(s) out of {count}. None are repeated in this quiz.")
        if repeated_count > (count // 5 if allow_repeats else 0):
            notices.append(f"You have already seen {repeated_count} of these in earlier quizzes.")

    return {
        "requested_count": count,
        "returned_count": len(selected),
        "matching_count": matching,
        "repeated_count": repeated_count,
        "interview_mode": interview_mode,
        "adaptive_summary": adaptive_label if use_adaptive else f"Fixed difficulty: {difficulty.upper()}",
        "notice": " ".join(notices) or None,
        "questions": [_strip_answers(q, session_id) for q in selected],
    }


def run_bank_coding_question(
    question_id: str,
    code: str,
    timeout_sec: float = 2.0,
    max_output_bytes: int = 8192,
) -> dict[str, Any]:
    """Validate a built-in coding question against its predefined test cases inside the sandboxed runner."""
    base_qid = question_id.split("#r", 1)[0]
    q = get_question_by_id(base_qid)
    if not q or q["type"] != "coding":
        return {"error": "Coding question not found.", "all_passed": False, "results": []}

    res = run_code_sandboxed(
        problem=coding_problem_spec(q),
        code=code,
        mode="samples",
        timeout_sec=timeout_sec,
        max_output_bytes=max_output_bytes,
    )
    return res.model_dump()


def grade_and_analyze_quiz(
    session_id: str,
    answers: dict[str, Any],
    question_ids: list[str],
    hints_used_by_q: dict[str, int],
    elapsed_sec: int,
    coding_passed_ids: list[str],
    open_grades: dict[str, OpenGrade] | None = None,
    coding_verified: bool = False,
) -> dict[str, Any]:
    """Grade all question formats, update this visitor's tracker, and produce performance analytics.

    coding_passed_ids must already be server-verified when coding_verified is True; otherwise the
    result is labelled as self-reported (the browser ran the tests).
    """
    tracker = get_tracker(session_id)
    open_grades = open_grades or {}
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
        base_qid = qid.split("#r", 1)[0]
        q = get_question_by_id(base_qid)
        if not q:
            continue
        user_ans = answers.get(qid)
        hints_used = int(hints_used_by_q.get(qid, 0))
        q_type = q["type"]
        is_attempted = user_ans not in (None, "", [])
        is_correct = False
        grading_method = "exact"
        feedback = ""
        opts = q.get("options") or []
        order = option_order(session_id, qid, len(opts))

        if is_attempted:
            if q_type == "mcq":
                is_correct = _stored_index(user_ans, order) == int(q["correct_answer"])
            elif q_type == "multiselect":
                chosen_ids = {_stored_index(x, order) for x in (user_ans if isinstance(user_ans, list) else [])}
                is_correct = chosen_ids == {int(x) for x in q["correct_answer"]}
            elif q_type == "output":
                norm = str(user_ans).strip().replace(" ", "")
                accepted = [str(a).strip().replace(" ", "") for a in q.get("accepted_answers", [q["correct_answer"]])]
                is_correct = norm in accepted
            elif q_type == "coding":
                is_correct = qid in coding_passed_set
                grading_method = "server-tests" if coding_verified else "self-reported"
            elif q_type in OPEN_TYPES:
                grade = open_grades.get(qid) or OpenGrade(
                    keyword_estimate(str(user_ans), q.get("keywords", [])), "keyword-estimate"
                )
                is_correct, grading_method, feedback = grade.is_correct, grade.method, grade.feedback

        tracker.record_result(q["topic"], qid, is_correct)

        if not is_attempted:
            unattempted += 1
            status_label = "unattempted"
        elif is_correct:
            correct += 1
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

        shown_opts = [opts[i] for i in order]
        if q_type == "mcq" and opts:
            c_idx = order.index(int(q["correct_answer"]))
            correct_display = (
                f"{chr(65 + c_idx)}. {shown_opts[c_idx]}"
                if 0 <= c_idx < len(opts)
                else str(q["correct_answer"])
            )
        elif q_type == "multiselect" and opts:
            correct_display = " | ".join(
                f"{chr(65 + i)}. {shown_opts[i]}" for i in sorted(order.index(a) for a in q["correct_answer"])
            )
        else:
            correct_display = str(q["correct_answer"])

        if not is_attempted:
            user_display = "Not attempted"
        elif q_type == "mcq" and opts:
            try:
                u_idx = int(user_ans)
                user_display = (
                    f"{chr(65 + u_idx)}. {shown_opts[u_idx]}"
                    if 0 <= u_idx < len(opts)
                    else str(user_ans)
                )
            except (TypeError, ValueError):
                user_display = str(user_ans)
        elif q_type == "multiselect" and opts:
            raw_list = user_ans if isinstance(user_ans, list) else []
            chosen = [
                f"{chr(65 + i)}. {shown_opts[i]}"
                for i in range(len(opts))
                if i in raw_list
            ]
            user_display = " | ".join(chosen) if chosen else "Not attempted"
        else:
            user_display = str(user_ans).strip()

        review.append(
            {
                "id": qid,
                "topic": q["topic"],
                "topic_name": t_name,
                "subtopic": q["subtopic"],
                "difficulty": q["difficulty"],
                "type": q_type,
                "question": q["question"],
                "is_correct": is_correct,
                "status": status_label,
                "grading_method": grading_method,
                "feedback": feedback,
                "user_answer": user_ans,
                "user_answer_display": user_display,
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
    _, next_adaptive_label = tracker.compute_adaptive_mix("all")
    recommendations = (
        [
            f"Practice more Easy -> Medium questions in: {', '.join(weak_topics)}.",
            f"Next quiz auto-tuned: {next_adaptive_label}",
        ]
        if weak_topics
        else [
            "Great mastery across all attempted topics! Try Advanced or Technical Interview Mode next.",
            f"Next quiz auto-tuned: {next_adaptive_label}",
        ]
    )

    return {
        "total_questions": total,
        "correct": correct,
        "incorrect": incorrect,
        "unattempted": unattempted,
        "percentage": pct,
        "assessment": assessment,
        "elapsed_sec": elapsed_sec,
        "coding_verification": "server-tests" if coding_verified else "self-reported",
        "hints_used": total_hints,
        "coding_passed": len(coding_passed_set.intersection(question_ids)),
        "topic_performance": dict(topic_stats),
        "difficulty_performance": dict(diff_stats),
        "type_performance": dict(type_stats),
        "weak_areas": weak_topics,
        "recommendations": recommendations,
        "adaptive_next": next_adaptive_label,
        "review": review,
    }
