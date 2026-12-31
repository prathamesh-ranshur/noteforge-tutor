"""Tests for the built-in 11-topic Quiz & Technical Interview Engine (zero external AI APIs)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.main import create_app
from app.quiz_bank import ALL_TOPICS, get_question_bank, get_question_by_id
from app.quiz_bank.engine import option_order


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

    @staticmethod
    async def _confirm_all(questions: list[dict], settings: object) -> set[str]:
        return {q["id"] for q in questions}

    def _position(self, qid: str, stored_index: int) -> int:
        """Where this visitor sees a stored option."""
        options = get_question_by_id(qid.split("#r", 1)[0])["options"]
        return option_order(self.client.cookies["nf_session"], qid, len(options)).index(stored_index)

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
            json={"topic": "all", "difficulty": "mixed", "count": 40, "query": "redis"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ids = [q["id"] for q in data["questions"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 3)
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

        right, wrong = self._position("py_e_03", 0), self._position("sql_e_01", 1)
        submit = self.client.post(
            "/quiz/bank/submit",
            json={
                "question_ids": ["py_e_01", "py_e_03", "sql_e_01"],
                "answers": {"py_e_01": "def clean_and_sort(nums): return sorted(set(nums))", "py_e_03": right, "sql_e_01": wrong},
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
        self.assertIn("sql", res["topic_adaptive_stats"])
        self.assertEqual(res["recommended_sync_topic"], "sql")

    def test_web_sync_offline_and_mocked_persistence(self) -> None:
        skip = self.client.post("/quiz/bank/web-sync", json={"topic": "redis", "difficulty": "adaptive", "batch_size": 5})
        self.assertEqual(skip.status_code, 200)
        self.assertEqual(skip.json()["status"], "skipped_no_api_key")

        fake_q = [
            {
                "subtopic": "Redis Streams",
                "difficulty": "medium",
                "type": "mcq",
                "question": "Which Redis command appends a new entry to a Stream with an auto-generated ID?",
                "options": ["XADD", "LPUSH", "HSET", "ZADD"],
                "correct_answer": 0,
                "explanation": "XADD appends an entry to a Redis Stream; using '*' auto-generates a timestamp-sequence ID.",
                "hints": ["Think Stream commands.", "Starts with X.", "Use XADD."],
                "tags": ["redis", "streams"],
            }
        ]
        os.environ["GOOGLE_API_KEY"] = "test-key-not-real"
        try:
            with (
                patch("app.quiz_bank.web_sync.fetch_live_web_text", AsyncMock(return_value=("Redis Streams", "XADD appends entries to streams." * 10))),
                patch("app.quiz_bank.web_sync._verify_choice_questions", AsyncMock(side_effect=self._confirm_all)),
                patch("app.quiz_bank.web_sync._call_gemini_for_questions", AsyncMock(return_value=(fake_q, "gemini-3.5-flash-lite"))),
            ):
                synced = self.client.post("/quiz/bank/web-sync", json={"topic": "redis", "difficulty": "adaptive", "batch_size": 5})
            self.assertEqual(synced.status_code, 200)
            s_data = synced.json()
            self.assertEqual(s_data["status"], "synced")
            self.assertEqual(s_data["added_count"], 1)
            self.assertGreaterEqual(s_data["total_web_questions"], 1)
        finally:
            os.environ["GOOGLE_API_KEY"] = ""

    def test_generate_tops_up_deficit_via_mocked_web_sync(self) -> None:
        os.environ["GOOGLE_API_KEY"] = "test-key-not-real"
        fake_mcqs = [
            {
                "subtopic": "SQL Indexing",
                "difficulty": "easy",
                "type": "mcq",
                "question": f"Which SQL structure speeds up lookups in test case #{i}?",
                "options": ["B-Tree index", "CSS grid", "HTML tag", "PNG sprite"],
                "correct_answer": 0,
                "explanation": "B-Tree indexes allow logarithmic lookups for equality and range predicates.",
                "hints": ["Think database structures.", "Starts with B.", "B-Tree index."],
                "tags": ["sql", "index"],
            }
            for i in range(5)
        ]
        try:
            with (
                patch("app.quiz_bank.web_sync.fetch_live_web_text", AsyncMock(return_value=("Postgres Indexes", "B-tree indexes speed up queries." * 10))),
                patch("app.quiz_bank.web_sync._verify_choice_questions", AsyncMock(side_effect=self._confirm_all)),
                patch("app.quiz_bank.web_sync._call_gemini_for_questions", AsyncMock(return_value=(fake_mcqs, "gemini-3.5-flash-lite"))),
            ):
                resp = self.client.post(
                    "/quiz/bank/generate",
                    json={"topic": "sql", "difficulty": "easy", "question_type": "mcq", "count": 5},
                )
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["returned_count"], 5)
            self.assertTrue(all(q["type"] == "mcq" and q["difficulty"] == "easy" for q in data["questions"]))
        finally:
            os.environ["GOOGLE_API_KEY"] = ""

    def test_extract_json_payload_handles_fences_trailing_commas_and_truncation(self) -> None:
        from app.quiz_bank.web_sync import _extract_json_payload

        fenced = 'Sure!\n```json\n{"questions": [{"question": "What is Redis?", "a": 1,},]}\n```'
        self.assertEqual(len(_extract_json_payload(fenced)["questions"]), 1)

        truncated = '{"questions": [{"question": "Valid Q1?", "type": "mcq"}, {"question": "Cut off'
        rescued = _extract_json_payload(truncated)["questions"]
        self.assertEqual(len(rescued), 1)
        self.assertEqual(rescued[0]["question"], "Valid Q1?")

    def test_allow_repeats_fills_count_with_independent_slots_and_grades(self) -> None:
        resp = self.client.post(
            "/quiz/bank/generate",
            json={
                "topic": "redis",
                "difficulty": "easy",
                "question_type": "mcq",
                "count": 4,
                "allow_repeats": True,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["returned_count"], 4)
        self.assertGreaterEqual(data["repeated_count"], 1)
        ids = [q["id"] for q in data["questions"]]
        self.assertEqual(len(ids), len(set(ids)))

        submit = self.client.post(
            "/quiz/bank/submit",
            json={
                "question_ids": ids,
                "answers": {qid: self._position(qid, 0) for qid in ids},
                "hints_used_by_q": {},
                "elapsed_sec": 30,
                "coding_passed_ids": [],
            },
        )
        self.assertEqual(submit.status_code, 200)
        res = submit.json()
        self.assertEqual(res["total_questions"], 4)
        self.assertEqual(res["correct"], 4)


if __name__ == "__main__":
    unittest.main()
