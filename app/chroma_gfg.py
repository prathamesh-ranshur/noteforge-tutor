"""Local ChromaDB Vector Store for GeeksforGeeks Coding Problems (with automatic fallback if chromadb is absent)."""

from __future__ import annotations

import gc
import hashlib
import logging
import math
import re
from pathlib import Path
from typing import Any

from app.gfg_bank import GFG_PROBLEMS

logger = logging.getLogger(__name__)

_EMBED_DIM = 256
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by can do does for from how i in into is it its me my of on or should so that the their "
    "them then there these they this to use used was we what when where which who why will with work works you your".split()
)


def _embed_text(text: str) -> list[float]:
    """Deterministic local 256-dim hash embedding (zero model downloads, immune to tokenizers version drift)."""
    vec = [0.0] * _EMBED_DIM
    tokens = _TOKEN_RE.findall(text.lower())
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "little")
        vec[h % _EMBED_DIM] += 2.0
        # Add character trigrams for partial/morphological match (e.g., "prime"/"primes", "rotate"/"rotation")
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                tri = tok[i : i + 3]
                th = int.from_bytes(hashlib.blake2b(tri.encode("utf-8"), digest_size=8).digest(), "little")
                vec[th % _EMBED_DIM] += 0.5
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class ChromaGFGStore:
    """Indexes GfG coding problems into local PersistentClient ChromaDB for semantic search."""

    def __init__(self, persist_dir: Path, problems: list[dict[str, Any]] | None = None) -> None:
        self.persist_dir = persist_dir
        self.problems = problems if problems is not None else GFG_PROBLEMS
        self.by_id: dict[str, dict[str, Any]] = {p["id"]: p for p in self.problems}
        self.backend = "in-memory-fallback"
        self._client: Any = None
        self._collection: Any = None
        self._notes_collection: Any = None
        self._notes_fallback: dict[str, dict[str, dict[str, str]]] = {}
        self._init_chroma()

    def _init_chroma(self) -> None:
        try:
            import chromadb  # type: ignore

            self.persist_dir.mkdir(parents=True, exist_ok=True)
            client = chromadb.PersistentClient(path=str(self.persist_dir))
            self._client = client
            col = client.get_or_create_collection(name="gfg_coding_problems")

            ids: list[str] = []
            docs: list[str] = []
            embeddings: list[list[float]] = []
            metas: list[dict[str, str]] = []
            for p in self.problems:
                doc_text = (
                    f"{p['title']}. Category: {p.get('category', p.get('topic', 'General'))}. "
                    f"Difficulty: {p['difficulty']}. {p['description']} Hint: {p['hint']}"
                )
                ids.append(p["id"])
                docs.append(doc_text)
                embeddings.append(_embed_text(doc_text))
                metas.append(
                    {
                        "title": p["title"],
                        "difficulty": p["difficulty"],
                        "category": p.get("category", p.get("topic", "General")),
                        "source": p.get("source", "GeeksforGeeks Practice"),
                    }
                )
            col.upsert(ids=ids, documents=docs, embeddings=embeddings, metadatas=metas)
            self._collection = col
            self._notes_collection = client.get_or_create_collection(name="user_notes")
            self.backend = "chromadb-local"
        except Exception as exc:
            logger.warning("ChromaDB unavailable (%s: %s); using in-memory fallback.", type(exc).__name__, exc)
            self.close()
            self.backend = "in-memory-fallback"

    def close(self) -> None:
        """Release the underlying ChromaDB SQLite handle (needed on Windows temp-dir cleanup)."""
        client = self._client
        self._collection = None
        self._notes_collection = None
        self._client = None
        if client is not None:
            try:
                from chromadb.api.shared_system_client import SharedSystemClient  # type: ignore

                sys_ref = getattr(client, "_system", None)
                del client
                if sys_ref is not None:
                    sys_ref.stop()
                SharedSystemClient.clear_system_cache()
            except Exception:
                pass
            gc.collect()

    def search(
        self,
        query: str = "",
        difficulty: str | None = None,
        category: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        q = (query or "").strip()

        if self._collection is not None and q:
            where: dict[str, Any] | None = None
            clauses = []
            if difficulty:
                clauses.append({"difficulty": difficulty})
            if category:
                clauses.append({"category": category})
            if len(clauses) == 1:
                where = clauses[0]
            elif len(clauses) > 1:
                where = {"$and": clauses}

            try:
                res = self._collection.query(
                    query_embeddings=[_embed_text(q)],
                    n_results=min(limit, len(self.problems)),
                    where=where,
                )
                hit_ids = (res.get("ids") or [[]])[0]
                matched = [self.by_id[pid] for pid in hit_ids if pid in self.by_id]
                return {"backend": self.backend, "count": len(matched), "problems": matched}
            except Exception:
                pass

        # Deterministic keyword + filter search fallback
        pool = list(self.problems)
        if difficulty:
            pool = [p for p in pool if p["difficulty"] == difficulty]
        if category:
            pool = [p for p in pool if p.get("category", p.get("topic", "General")).lower() == category.lower()]
        if q:
            tokens = [t for t in q.lower().split() if len(t) >= 2]
            scored: list[tuple[int, dict[str, Any]]] = []
            for p in pool:
                hay = f"{p['title']} {p.get('category', p.get('topic', 'General'))} {p['difficulty']} {p['description']} {p['hint']}".lower()
                score = sum(2 if t in p["title"].lower() else 1 for t in tokens if t in hay)
                if score > 0:
                    scored.append((score, p))
            scored.sort(key=lambda pair: -pair[0])
            pool = [p for _, p in scored]

        return {"backend": self.backend, "count": len(pool[:limit]), "problems": pool[:limit]}

    def index_note_chunks(self, session_id: str, chunks: list[dict[str, str]]) -> int:
        """Upsert user study notes, web URL extracts, or PDF summaries into the local user_notes collection."""
        valid = [c for c in chunks if c.get("id") and c.get("text", "").strip()]
        if not valid:
            return 0
        session_notes = self._notes_fallback.setdefault(session_id, {})
        for c in valid:
            session_notes[c["id"]] = {
                "id": c["id"],
                "title": str(c.get("title", "Study Note"))[:120],
                "text": str(c["text"])[:4000],
                "source": str(c.get("source", "note"))[:80],
            }
        if self._notes_collection is not None:
            try:
                ids = [f"{session_id}:{c['id']}" for c in valid]
                docs = [f"{c.get('title', '')}. {c['text']}"[:4000] for c in valid]
                embeddings = [_embed_text(d) for d in docs]
                metas = [
                    {
                        "title": str(c.get("title", "Study Note"))[:120],
                        "source": str(c.get("source", "note"))[:80],
                        "session_id": session_id,
                    }
                    for c in valid
                ]
                self._notes_collection.upsert(ids=ids, documents=docs, embeddings=embeddings, metadatas=metas)
            except Exception as exc:
                logger.warning("user_notes upsert failed (%s); kept in-memory fallback.", type(exc).__name__)
        return len(valid)

    def search_notes(self, session_id: str, query: str, limit: int = 3) -> list[dict[str, str]]:
        """Retrieve top-k grounded user note chunks for RAG citations in the Gemini Tutor Chatbot."""
        q = (query or "").strip()
        if not q:
            return []
        if self._notes_collection is not None:
            try:
                total = self.notes_count(session_id)
                if total > 0:
                    res = self._notes_collection.query(
                        query_embeddings=[_embed_text(q)],
                        n_results=min(limit, total),
                        where={"session_id": session_id},
                    )
                    ids = (res.get("ids") or [[]])[0]
                    docs = (res.get("documents") or [[]])[0]
                    metas = (res.get("metadatas") or [[]])[0]
                    hits: list[dict[str, str]] = []
                    for cid, doc, meta in zip(ids, docs, metas):
                        meta_d = meta or {}
                        hits.append(
                            {
                                "id": str(cid).split(":", 1)[-1],
                                "title": str(meta_d.get("title", "Study Note")),
                                "source": str(meta_d.get("source", "note")),
                                "excerpt": str(doc)[:320],
                            }
                        )
                    return hits
            except Exception as exc:
                logger.warning("user_notes query failed (%s); falling back to keyword match.", type(exc).__name__)

        tokens = [t for t in _TOKEN_RE.findall(q.lower()) if len(t) >= 2 and t not in _STOPWORDS]
        session_notes = self._notes_fallback.get(session_id, {})
        if not tokens or not session_notes:
            return []
        scored: list[tuple[int, dict[str, str]]] = []
        for entry in session_notes.values():
            hay = f"{entry['title']} {entry['text']}".lower()
            score = sum(2 if t in entry["title"].lower() else 1 for t in tokens if t in hay)
            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda pair: -pair[0])
        return [
            {
                "id": e["id"],
                "title": e["title"],
                "source": e["source"],
                "excerpt": e["text"][:320],
            }
            for _, e in scored[:limit]
        ]

    def clear_notes(self, session_id: str) -> None:
        """Remove one visitor's indexed notes."""
        self._notes_fallback.pop(session_id, None)
        if self._notes_collection is not None:
            try:
                self._notes_collection.delete(where={"session_id": session_id})
            except Exception as exc:
                logger.warning("user_notes clear failed (%s).", type(exc).__name__)

    def notes_count(self, session_id: str) -> int:
        if self._notes_collection is not None:
            try:
                return len(self._notes_collection.get(where={"session_id": session_id}, include=[])["ids"])
            except Exception as exc:
                logger.warning("user_notes count failed (%s).", type(exc).__name__)
        return len(self._notes_fallback.get(session_id, {}))
