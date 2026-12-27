"""End-to-end FastAPI route tests for NoteForge Tutor."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from app.main import create_app


class TestNoteForgeAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(self._tmpdir.name) / "test.db")
        os.environ["GOOGLE_API_KEY"] = ""
        os.environ["ALLOW_SERVER_CODE_EXEC"] = "true"
        os.environ["RATE_LIMIT_MAX_REQUESTS"] = "100"
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.state.chroma_gfg.close()
        self._tmpdir.cleanup()

    def test_health_endpoint(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["db_status"], "ok")
        self.assertEqual(data["problem_count"], 44)
        self.assertEqual(data["concept_count"], 0)

    def test_forge_notes_and_quiz_flow(self) -> None:
        notes = """# Vector Search\n\n## Cosine Similarity\nCosine similarity measures the angle between two embedding vectors regardless of length.\n\n## HNSW Index\nHNSW builds a multi-layer proximity graph for fast approximate nearest-neighbor retrieval."""
        forge = self.client.post("/notes/forge", json={"title": "Vector Notes", "content": notes})
        self.assertEqual(forge.status_code, 200)
        self.assertEqual(forge.json()["chunk_count"], 2)

        q_resp = self.client.post("/quiz/generate", json={"difficulty": "adaptive", "count": 3})
        self.assertEqual(q_resp.status_code, 200)
        questions = q_resp.json()["questions"]
        self.assertGreaterEqual(len(questions), 2)

        q0 = questions[0]
        ans = self.client.post(
            "/quiz/answer",
            json={
                "question_id": q0["question_id"],
                "concept_id": q0["concept_id"],
                "difficulty": "easy",
                "selected_index": q0["correct_index"],
                "correct_index": q0["correct_index"],
                "mode": "adaptive",
                "consecutive_correct": 1,
                "consecutive_misses": 0,
            },
        )
        self.assertEqual(ans.status_code, 200)
        ans_data = ans.json()
        self.assertTrue(ans_data["is_correct"])
        self.assertEqual(ans_data["next_difficulty"], "medium")
        self.assertEqual(ans_data["promotion_event"], "promoted")

    def test_problems_list_and_filter(self) -> None:
        easy = self.client.get("/problems?difficulty=easy")
        self.assertEqual(easy.status_code, 200)
        self.assertEqual(len(easy.json()), 22)
        self.assertTrue(all(p["difficulty"] == "easy" for p in easy.json()))

        medium = self.client.get("/problems?difficulty=medium")
        self.assertEqual(medium.status_code, 200)
        self.assertEqual(len(medium.json()), 22)

        search = self.client.get("/problems/search?q=sliding+window&difficulty=medium")
        self.assertEqual(search.status_code, 200)
        s_data = search.json()
        self.assertIn(s_data["backend"], ("chromadb-local", "in-memory-fallback"))
        self.assertGreaterEqual(s_data["count"], 1)

    def test_brain_explain_and_visual_guide_offline(self) -> None:
        brain = self.client.post(
            "/brain/explain",
            json={"topic": "Reciprocal Rank Fusion", "context": "Merges BM25 and vector ranks.", "question": "Why k=60?"},
        )
        self.assertEqual(brain.status_code, 200)
        b = brain.json()
        self.assertEqual(b["source"], "offline-fallback")
        self.assertIn("flowchart", b["mermaid_diagram"])

        viz = self.client.post(
            "/visual/guide",
            json={"topic": "Sliding Window Rate Limiter", "diagram_type": "sequenceDiagram"},
        )
        self.assertEqual(viz.status_code, 200)
        v = viz.json()
        self.assertEqual(v["diagram_type"], "sequenceDiagram")
        self.assertGreaterEqual(len(v["steps"]), 3)


if __name__ == "__main__":
    unittest.main()
