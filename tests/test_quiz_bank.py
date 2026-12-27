"""Tests for the built-in 11-topic Quiz & Technical Interview Engine (zero external AI APIs)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from app.main import create_app
from app.quiz_bank import ALL_TOPICS, get_question_bank


class TestBuiltInQuizBank(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(self._tmpdir.name) / "bank.db")
        os.environ["GOOGLE_API_KEY"] = ""
        os.environ["ALLOW_SERVER_CODE_EXEC"] = "true"
        os.environ["RATE_LIMIT_MAX_REQUESTS"] = "100"
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.state.chroma_gfg.close()
        self._tmpdir.cleanup()

    def test_all_11_topics_covered_with_unique_ids_and_3_hints(self) -> None:
        bank = get_question_bank()
        topics_present = {q["topic"] for q in bank}
        expected_topics = {t["id"] for t in ALL_TOPICS}
        self.assertEqual(topics_present, expected_topics)
        self.assertEqual(len({q["id"] for q in bank}), len(bank))
        self.assertTrue(all(len(q["hints"]) == 3 for q in bank))

    def test_no_preloaded_advanced_concepts_on_fresh_db(self) -> None:
        health = self.client.get("/health").json()
        self.assertEqual(health["concept_count"], 0)

    def test_user_query_and_no_duplicates_and_insufficient_notice(self) -> None:
        resp = self.client.post(
            "/quiz/bank/generate",
            json={"topic": "all", "difficulty": "mixed", "count": 30, "query": "python"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ids = [q["id"] for q in data["questions"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 4)
        self.assertIsNotNone(data["notice"])

    def test_coding_question_sandbox_validation_and_submit_analytics(self) -> None:
        code_resp = self.client.post(
            "/quiz/bank/code-check",
            json={
                "question_id": "py_e_01",
                "code": "def clean_and_sort(nums):\n    return sorted(set(nums))\n",
            },
        )
        self.assertEqual(code_resp.status_code, 200)
        self.assertTrue(code_resp.json()["all_passed"])

        submit = self.client.post(
            "/quiz/bank/submit",
            json={
                "question_ids": ["py_e_01", "py_e_03", "sql_e_01"],
                "answers": {"py_e_01": "def clean_and_sort(nums): return sorted(set(nums))", "py_e_03": 0, "sql_e_01": 1},
                "hints_used_by_q": {"py_e_01": 1},
                "elapsed_sec": 95,
                "coding_passed_ids": ["py_e_01"],
            },
        )
        self.assertEqual(submit.status_code, 200)
        res = submit.json()
        self.assertEqual(res["total_questions"], 3)
        self.assertEqual(res["correct"], 2)
        self.assertEqual(res["incorrect"], 1)
        self.assertEqual(res["hints_used"], 1)
        self.assertEqual(res["coding_passed"], 1)
        self.assertIn("SQL & Database Concepts", res["weak_areas"])
        self.assertEqual(len(res["review"]), 3)


if __name__ == "__main__":
    unittest.main()
