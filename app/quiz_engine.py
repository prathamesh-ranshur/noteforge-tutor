"""Adaptive Quiz Engine supporting Easy, Medium, and Adaptive promotion/demotion."""

from __future__ import annotations

import hashlib
from typing import Literal

from app.schemas import ConceptCard, QuizQuestion

GENERIC_DISTRACTORS_EASY = [
    "Stores raw unencrypted user credentials in client-side cookies.",
    "Replaces all backend validation with random sleep delays.",
    "Compresses image assets into lossless bitmap sprites for printing.",
    "Disables HTTP caching so every static asset reloads from scratch.",
]

GENERIC_DISTRACTORS_MEDIUM = [
    "Apply fixed-window batching without tracking per-concept state.",
    "Skip deterministic checks and rely solely on larger prompt context.",
    "Normalize incompatible metric scales linearly before merging ranks.",
    "Execute untrusted user scripts directly inside the main web worker.",
]


def _stable_shuffle(items: list[str], seed_key: str) -> list[str]:
    return sorted(items, key=lambda x: hashlib.sha1(f"{seed_key}::{x}".encode("utf-8")).hexdigest())


def adjust_adaptive_difficulty(
    current_difficulty: Literal["easy", "medium"],
    is_correct: bool,
    consecutive_correct: int,
    consecutive_misses: int,
    mode: Literal["easy", "medium", "adaptive"],
) -> tuple[Literal["easy", "medium"], int, int, Literal["promoted", "demoted", "unchanged"]]:
    if is_correct:
        new_correct = consecutive_correct + 1
        new_misses = 0
    else:
        new_correct = 0
        new_misses = consecutive_misses + 1

    if mode != "adaptive":
        return mode, new_correct, new_misses, "unchanged"

    if current_difficulty == "easy" and new_correct >= 2:
        return "medium", 0, 0, "promoted"
    if current_difficulty == "medium" and new_misses >= 2:
        return "easy", 0, 0, "demoted"
    return current_difficulty, new_correct, new_misses, "unchanged"


def generate_quiz_questions(
    concepts: list[ConceptCard],
    difficulty: Literal["easy", "medium"],
    count: int = 5,
    missed_ids: set[str] | None = None,
    retry_missed: bool = False,
) -> list[QuizQuestion]:
    if not concepts:
        return []

    pool = concepts
    if retry_missed and missed_ids:
        filtered = [c for c in concepts if c.concept_id in missed_ids]
        if filtered:
            pool = filtered

    selected = pool[:count]
    questions: list[QuizQuestion] = []

    for idx, card in enumerate(selected):
        other_summaries = [c.summary for c in concepts if c.concept_id != card.concept_id]
        other_titles = [c.title for c in concepts if c.concept_id != card.concept_id]

        if difficulty == "easy":
            prompt = f"Which statement best describes {card.title}?"
            correct_text = card.summary
            distractors = [d for d in GENERIC_DISTRACTORS_EASY if d != correct_text][:3]
            q_type: Literal["mcq", "scenario", "fill_blank"] = "mcq"
        else:
            key_hint = ", ".join(card.key_terms[:3]) if card.key_terms else card.section
            prompt = (
                f"Scenario ({card.section}): A production team hits an issue involving {key_hint}. "
                f"Which mechanism directly solves this?"
            )
            correct_text = f"{card.title}: {card.summary}"
            distractors = [
                f"{other_titles[i]}: {other_summaries[i]}"
                for i in range(min(3, len(other_titles)))
            ]
            for fallback in GENERIC_DISTRACTORS_MEDIUM:
                if len(distractors) >= 3:
                    break
                if fallback not in distractors:
                    distractors.append(fallback)
            q_type = "scenario"

        options = _stable_shuffle([correct_text, *distractors[:3]], f"{card.concept_id}-{difficulty}-{idx}")
        correct_index = options.index(correct_text)
        qid = hashlib.sha1(f"{card.concept_id}:{difficulty}:{idx}".encode("utf-8")).hexdigest()[:10]

        questions.append(
            QuizQuestion(
                question_id=f"q_{qid}",
                concept_id=card.concept_id,
                concept_title=card.title,
                difficulty=difficulty,
                question_type=q_type,
                prompt=prompt,
                options=options,
                correct_index=correct_index,
                explanation=card.summary,
            )
        )

    return questions
