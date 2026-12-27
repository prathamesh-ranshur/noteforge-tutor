"""Tests for Gemini Live Ephemeral Tokens, Multimodal Vision, Paid-Ready Media Studio, and CSP."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.media_live import explain_uploaded_image


class TestLiveAndMedia(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(self._tmpdir.name) / "live.db")
        os.environ["GOOGLE_API_KEY"] = ""
        os.environ["ENABLE_PAID_MEDIA"] = "false"
        os.environ["RATE_LIMIT_MAX_REQUESTS"] = "50"
        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.state.chroma_gfg.close()
        self._tmpdir.cleanup()

    def test_csp_allows_gemini_live_websocket(self) -> None:
        resp = self.client.get("/health")
        csp = resp.headers.get("content-security-policy", "")
        self.assertIn("wss://generativelanguage.googleapis.com", csp)

    def test_live_token_graceful_offline(self) -> None:
        resp = self.client.post("/live/token", json={"topic": "RAG"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "offline")
        self.assertEqual(data["model"], "gemini-live-duplex-1")

    def test_vision_upload_offline_fallback(self) -> None:
        resp = self.client.post(
            "/brain/explain-image",
            files={"file": ("diagram.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
            data={"prompt": "Explain this architecture"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["source"], "offline-fallback")
        self.assertEqual(data["model"], "gemini-3.8-flash")

    def test_paid_media_gated_cleanly_on_free_tier(self) -> None:
        img = self.client.post("/media/image", json={"prompt": "Hybrid search architecture"})
        self.assertEqual(img.status_code, 200)
        self.assertEqual(img.json()["status"], "paid_tier_required")

        vid = self.client.post("/media/video", json={"prompt": "Sliding window animation"})
        self.assertEqual(vid.status_code, 200)
        self.assertEqual(vid.json()["status"], "paid_tier_required")

    def test_learning_hub_resources(self) -> None:
        resp = self.client.get("/resources")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["topic_count"], 11)
        all_urls = [r["url"] for t in data["topics"] for r in t["resources"]]
        self.assertTrue(any("geeksforgeeks.org" in u for u in all_urls))
        self.assertTrue(any("docs.python.org" in u for u in all_urls))

    def test_chatbot_offline_and_ssrf_block(self) -> None:
        chat = self.client.post(
            "/chat/ask",
            json={"message": "What is a hash map?", "history": [], "active_context": "Two Sum"},
        )
        self.assertEqual(chat.status_code, 200)
        self.assertIn("reply", chat.json())

        ssrf_local = self.client.post("/notes/forge-url", json={"url": "http://127.0.0.1:8000/health"})
        self.assertEqual(ssrf_local.status_code, 400)

        ssrf_meta = self.client.post("/notes/forge-url", json={"url": "http://169.254.169.254/latest/meta-data/"})
        self.assertEqual(ssrf_meta.status_code, 400)

    def test_vision_retry_and_fallback_on_503(self) -> None:
        settings = Settings(google_api_key="test-key-not-real")
        r503 = MagicMock(status_code=503)
        r200 = MagicMock(status_code=200)
        r200.raise_for_status = lambda: None
        r200.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": (
                                    "```json\n"
                                    '{"plain_explanation":"Lists are mutable.",'
                                    '"key_takeaways":["Ordered","Mutable","Indexed"],'
                                    '"flashcard_front":"Are Python lists mutable?",'
                                    '"flashcard_back":"Yes."}\n'
                                    "```"
                                )
                            }
                        ]
                    }
                }
            ],
            "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 35},
        }
        mock_post = AsyncMock(side_effect=[r503, r503, r200])
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = mock_post

        with (
            patch("app.media_live.httpx.AsyncClient", return_value=mock_client),
            patch("app.media_live.asyncio.sleep", AsyncMock()),
        ):
            res = asyncio.run(
                explain_uploaded_image(b"%PDF-1.4", "application/pdf", "Summarize this PDF", settings)
            )

        self.assertEqual(res["source"], "gemini")
        self.assertEqual(res["model"], settings.gemini_fast_model)
        self.assertEqual(res["plain_explanation"], "Lists are mutable.")
        self.assertEqual(mock_post.call_count, 3)
        for call in mock_post.call_args_list:
            self.assertIn("x-goog-api-key", call.kwargs.get("headers", {}))
            self.assertNotIn("params", call.kwargs)


if __name__ == "__main__":
    unittest.main()
