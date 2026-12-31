"""Tests for solved tracker, ChromaDB user_notes RAG citations, AI code reviewer, and 45-min mock interview."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.gfg_bank import GFG_PROBLEMS
from app.main import create_app


class TestNewFeatures(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(self._tmpdir.name) / "feat.db")
        os.environ["GOOGLE_API_KEY"] = ""
        os.environ["ALLOW_SERVER_CODE_EXEC"] = "true"
        os.environ["RATE_LIMIT_MAX_REQUESTS"] = "100"
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.state.chroma_gfg.close()
        self._tmpdir.cleanup()

    def test_solved_tracker_persists_in_sqlite(self) -> None:
        before = self.client.get("/problems/solved").json()
        self.assertEqual(before["solved_count"], 0)
        self.assertEqual(before["total_count"], 44)

        mark = self.client.post(
            "/problems/solved",
            json={"problem_id": "gfg_e_01", "mode": "submit", "passed_count": 3, "total_count": 3},
        )
        self.assertEqual(mark.status_code, 200)
        self.assertIn("gfg_e_01", mark.json()["solved_ids"])
        self.assertEqual(mark.json()["solved_count"], 1)

        bundle = self.client.get("/problems/gfg_e_01/bundle").json()
        self.assertIn("solution_code", bundle)
        self.assertIn("complexity", bundle)

    def test_user_notes_chromadb_rag_citations_and_clear(self) -> None:
        notes = (
            "# Caching Notes\n\n"
            "## Redis TTL Jitter\n"
            "Adding random TTL jitter prevents cache stampede when hot keys expire at the same instant.\n"
        )
        forge = self.client.post("/notes/forge", json={"title": "Redis Notes", "content": notes})
        self.assertEqual(forge.status_code, 200)
        sid = self.client.cookies["nf_session"]
        self.assertGreaterEqual(self.app.state.chroma_gfg.notes_count(sid), 1)

        chat = self.client.post(
            "/chat/ask",
            json={"message": "How does TTL jitter prevent cache stampede?", "history": []},
        )
        self.assertEqual(chat.status_code, 200)
        cites = chat.json().get("citations", [])
        self.assertGreaterEqual(len(cites), 1)
        self.assertIn("Redis TTL Jitter", cites[0]["title"])

        self.client.post("/notes/clear")
        self.assertEqual(self.app.state.chroma_gfg.notes_count(sid), 0)

    def test_code_review_offline_and_mocked_llm(self) -> None:
        offline = self.client.post(
            "/code/review",
            json={"problem_id": "gfg_e_01", "code": "def largest_element(nums): return max(nums)", "test_diff": ""},
        )
        self.assertEqual(offline.status_code, 200)
        self.assertEqual(offline.json()["source"], "offline-fallback")

        mocked_reply = {"reply": "O(n) time, O(1) space. Check empty list edge case.", "source": "gemini", "model": "mock"}
        with patch("app.main.chat_with_tutor", AsyncMock(return_value=mocked_reply)):
            live = self.client.post(
                "/code/review",
                json={"problem_id": "gfg_e_01", "code": "def largest_element(nums): return max(nums)", "test_diff": "FAIL empty"},
            )
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.json()["source"], "gemini")
        self.assertIn("O(n)", live.json()["review"])

    def test_mock_interview_start_and_submit_rubric(self) -> None:
        start = self.client.post("/mock-interview/start")
        self.assertEqual(start.status_code, 200)
        data = start.json()
        self.assertEqual(data["duration_sec"], 2700)
        self.assertEqual(len(data["coding_problems"]), 2)
        diffs = {p["difficulty"] for p in data["coding_problems"]}
        self.assertEqual(diffs, {"easy", "medium"})
        self.assertEqual(len(data["questions"]), 5)

        submit = self.client.post(
            "/mock-interview/submit",
            json={
                "coding_problem_ids": [p["id"] for p in data["coding_problems"]],
                "coding_passed_ids": [p["id"] for p in data["coding_problems"]],
                "coding_solutions": {
                    p["id"]: p["solution_code"]
                    for p in GFG_PROBLEMS
                    if p["id"] in {c["id"] for c in data["coding_problems"]}
                },
                "question_ids": [q["id"] for q in data["questions"]],
                "answers": {},
                "hints_used_by_q": {},
                "elapsed_sec": 1200,
            },
        )
        self.assertEqual(submit.status_code, 200)
        res = submit.json()
        self.assertEqual(res["dsa_score"], 100.0)
        self.assertEqual(res["coding_passed"], 2)
        self.assertIn("verdict", res)
        self.assertIn("overall_score", res)


if __name__ == "__main__":
    unittest.main()
