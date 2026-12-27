"""Unit tests for Adaptive Quiz Engine promotion/demotion and question generation."""

from __future__ import annotations

import unittest

from app.ingest import DEFAULT_STARTER_NOTES, parse_notes_to_concepts
from app.quiz_engine import adjust_adaptive_difficulty, generate_quiz_questions


class TestQuizEngine(unittest.TestCase):
    def test_promotes_after_two_consecutive_correct(self) -> None:
        lvl, corr, miss, ev = adjust_adaptive_difficulty("easy", True, 0, 0, "adaptive")
        self.assertEqual((lvl, corr, miss, ev), ("easy", 1, 0, "unchanged"))

        lvl, corr, miss, ev = adjust_adaptive_difficulty("easy", True, 1, 0, "adaptive")
        self.assertEqual((lvl, corr, miss, ev), ("medium", 0, 0, "promoted"))

    def test_demotes_after_two_consecutive_misses(self) -> None:
        lvl, corr, miss, ev = adjust_adaptive_difficulty("medium", False, 0, 0, "adaptive")
        self.assertEqual((lvl, corr, miss, ev), ("medium", 0, 1, "unchanged"))

        lvl, corr, miss, ev = adjust_adaptive_difficulty("medium", False, 0, 1, "adaptive")
        self.assertEqual((lvl, corr, miss, ev), ("easy", 0, 0, "demoted"))

    def test_locked_mode_never_changes_difficulty(self) -> None:
        lvl, _, _, ev = adjust_adaptive_difficulty("easy", True, 5, 0, "easy")
        self.assertEqual((lvl, ev), ("easy", "unchanged"))

    def test_generates_easy_and_medium_questions(self) -> None:
        concepts = parse_notes_to_concepts(DEFAULT_STARTER_NOTES)
        easy_qs = generate_quiz_questions(concepts, difficulty="easy", count=3)
        med_qs = generate_quiz_questions(concepts, difficulty="medium", count=3)

        self.assertEqual(len(easy_qs), 3)
        self.assertEqual(len(med_qs), 3)
        self.assertTrue(all(len(q.options) == 4 for q in easy_qs + med_qs))
        self.assertTrue(all(q.question_type == "scenario" for q in med_qs))


if __name__ == "__main__":
    unittest.main()
