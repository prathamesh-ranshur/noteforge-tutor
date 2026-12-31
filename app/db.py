"""SQLite persistence layer for concepts, spaced-repetition mastery, and code attempts."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.schemas import ConceptCard, MasteryRecord

GLOBAL_KEY = "_global"
LOCAL_SESSION = "local"
SESSION_TABLES = ("concepts", "concept_mastery", "code_attempts", "quiz_adaptive_stats")


class NoteForgeDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            legacy = self._set_aside_legacy_tables(conn)
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS concepts (
                    session_id TEXT NOT NULL,
                    concept_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    section TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    key_terms_json TEXT NOT NULL,
                    flashcard_front TEXT NOT NULL,
                    flashcard_back TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, concept_id)
                );

                CREATE TABLE IF NOT EXISTS concept_mastery (
                    session_id TEXT NOT NULL,
                    concept_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    correct INTEGER NOT NULL DEFAULT 0,
                    streak INTEGER NOT NULL DEFAULT 0,
                    miss_streak INTEGER NOT NULL DEFAULT 0,
                    current_difficulty TEXT NOT NULL DEFAULT 'easy',
                    next_review_at TEXT,
                    last_missed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, concept_id)
                );

                CREATE TABLE IF NOT EXISTS code_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    problem_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    passed_count INTEGER NOT NULL,
                    total_count INTEGER NOT NULL,
                    all_passed INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS web_quiz_questions (
                    question_id TEXT PRIMARY KEY,
                    content_hash TEXT UNIQUE NOT NULL,
                    topic TEXT NOT NULL,
                    difficulty TEXT NOT NULL,
                    question_type TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_web_quiz_topic_diff
                    ON web_quiz_questions (topic, difficulty);

                CREATE TABLE IF NOT EXISTS quiz_adaptive_stats (
                    session_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    correct INTEGER NOT NULL DEFAULT 0,
                    target_difficulty TEXT NOT NULL DEFAULT 'mixed',
                    sync_cursor INTEGER NOT NULL DEFAULT 0,
                    last_web_sync_at TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, topic)
                );

                CREATE TABLE IF NOT EXISTS ai_usage (
                    day TEXT NOT NULL,
                    client TEXT NOT NULL,
                    calls INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, client)
                );
                """
            )
            self._import_legacy_tables(conn, legacy)

    @staticmethod
    def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
        return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]

    def _set_aside_legacy_tables(self, conn: sqlite3.Connection) -> list[str]:
        """Rename tables created before per-visitor sessions so the new schema can be created."""
        for table in SESSION_TABLES:
            cols = self._columns(conn, table)
            if cols and "session_id" not in cols and not self._columns(conn, f"{table}_legacy"):
                conn.execute(f"ALTER TABLE {table} RENAME TO {table}_legacy")
        return [t for t in SESSION_TABLES if self._columns(conn, f"{t}_legacy")]

    def _import_legacy_tables(self, conn: sqlite3.Connection, tables: list[str]) -> None:
        """Keep old rows under the local workspace; they are never shown to other visitors."""
        for table in tables:
            cols = ", ".join(self._columns(conn, f"{table}_legacy"))
            conn.execute(
                f"INSERT OR IGNORE INTO {table} (session_id, {cols}) SELECT ?, {cols} FROM {table}_legacy",
                (LOCAL_SESSION,),
            )
            conn.execute(f"DROP TABLE {table}_legacy")

    def try_consume_ai_call(self, client: str, daily_limit: int, client_limit: int) -> bool:
        """Atomically count one Gemini request unless the app-wide or per-client daily limit is used up."""
        day = datetime.now(timezone.utc).date().isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM ai_usage WHERE day < ?", (day,))
            used = {
                r["client"]: int(r["calls"])
                for r in conn.execute(
                    "SELECT client, calls FROM ai_usage WHERE day = ? AND client IN (?, ?)",
                    (day, GLOBAL_KEY, client),
                )
            }
            if used.get(GLOBAL_KEY, 0) >= daily_limit or used.get(client, 0) >= client_limit:
                return False
            for key in (GLOBAL_KEY, client):
                conn.execute(
                    """
                    INSERT INTO ai_usage (day, client, calls) VALUES (?, ?, 1)
                    ON CONFLICT(day, client) DO UPDATE SET calls = calls + 1
                    """,
                    (day, key),
                )
        return True

    def health_check(self) -> tuple[str, int]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM concepts").fetchone()
                return ("ok", int(row["cnt"]))
        except sqlite3.Error as exc:
            return (f"error:{exc}", 0)

    def upsert_concepts(self, session_id: str, concepts: list[ConceptCard]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            for card in concepts:
                conn.execute(
                    """
                    INSERT INTO concepts (
                        session_id, concept_id, title, section, summary, key_terms_json,
                        flashcard_front, flashcard_back, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, concept_id) DO UPDATE SET
                        title=excluded.title,
                        section=excluded.section,
                        summary=excluded.summary,
                        key_terms_json=excluded.key_terms_json,
                        flashcard_front=excluded.flashcard_front,
                        flashcard_back=excluded.flashcard_back,
                        updated_at=excluded.updated_at
                    """,
                    (
                        session_id,
                        card.concept_id,
                        card.title,
                        card.section,
                        card.summary,
                        json.dumps(card.key_terms),
                        card.flashcard_front,
                        card.flashcard_back,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO concept_mastery (
                        session_id, concept_id, title, attempts, correct, streak, miss_streak,
                        current_difficulty, next_review_at, last_missed, updated_at
                    ) VALUES (?, ?, ?, 0, 0, 0, 0, 'easy', ?, 0, ?)
                    """,
                    (session_id, card.concept_id, card.title, now, now),
                )
        return len(concepts)

    def list_concepts(self, session_id: str) -> list[ConceptCard]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM concepts WHERE session_id = ? ORDER BY rowid ASC", (session_id,)).fetchall()
        return [
            ConceptCard(
                concept_id=r["concept_id"],
                title=r["title"],
                section=r["section"],
                summary=r["summary"],
                key_terms=json.loads(r["key_terms_json"]),
                flashcard_front=r["flashcard_front"],
                flashcard_back=r["flashcard_back"],
            )
            for r in rows
        ]

    def list_concepts_by_session(self) -> dict[str, list[ConceptCard]]:
        with self._connect() as conn:
            ids = [r["session_id"] for r in conn.execute("SELECT DISTINCT session_id FROM concepts")]
        return {sid: self.list_concepts(sid) for sid in ids}

    def list_mastery(self, session_id: str) -> list[MasteryRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM concept_mastery WHERE session_id = ? ORDER BY last_missed DESC, attempts ASC",
                (session_id,),
            ).fetchall()
        return [self._row_to_mastery(r) for r in rows]

    def get_missed_concept_ids(self, session_id: str) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT concept_id FROM concept_mastery WHERE session_id = ? AND last_missed = 1",
                (session_id,),
            ).fetchall()
        return {r["concept_id"] for r in rows}

    def record_quiz_result(
        self,
        session_id: str,
        concept_id: str,
        is_correct: bool,
        next_difficulty: str,
        title_fallback: str = "Concept",
    ) -> MasteryRecord:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM concept_mastery WHERE session_id = ? AND concept_id = ?",
                (session_id, concept_id),
            ).fetchone()

            if row is None:
                title = title_fallback
                attempts = 1
                correct = 1 if is_correct else 0
                streak = 1 if is_correct else 0
                miss_streak = 0 if is_correct else 1
            else:
                title = row["title"]
                attempts = int(row["attempts"]) + 1
                correct = int(row["correct"]) + (1 if is_correct else 0)
                streak = int(row["streak"]) + 1 if is_correct else 0
                miss_streak = 0 if is_correct else int(row["miss_streak"]) + 1

            if not is_correct:
                next_review = (now_dt + timedelta(hours=4)).isoformat()
            else:
                days = min(3, max(1, streak))
                next_review = (now_dt + timedelta(days=days)).isoformat()

            conn.execute(
                """
                INSERT INTO concept_mastery (
                    session_id, concept_id, title, attempts, correct, streak, miss_streak,
                    current_difficulty, next_review_at, last_missed, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, concept_id) DO UPDATE SET
                    attempts=excluded.attempts,
                    correct=excluded.correct,
                    streak=excluded.streak,
                    miss_streak=excluded.miss_streak,
                    current_difficulty=excluded.current_difficulty,
                    next_review_at=excluded.next_review_at,
                    last_missed=excluded.last_missed,
                    updated_at=excluded.updated_at
                """,
                (
                    session_id,
                    concept_id,
                    title,
                    attempts,
                    correct,
                    streak,
                    miss_streak,
                    next_difficulty,
                    next_review,
                    0 if is_correct else 1,
                    now,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM concept_mastery WHERE session_id = ? AND concept_id = ?",
                (session_id, concept_id),
            ).fetchone()
        return self._row_to_mastery(updated)

    def record_code_attempt(
        self, session_id: str, problem_id: str, mode: str, passed: int, total: int, all_passed: bool
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO code_attempts (session_id, problem_id, mode, passed_count, total_count, all_passed, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, problem_id, mode, passed, total, 1 if all_passed else 0, now),
            )

    def get_solved_problem_ids(self, session_id: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT problem_id FROM code_attempts"
                " WHERE session_id = ? AND all_passed = 1 AND mode = 'submit' ORDER BY problem_id ASC",
                (session_id,),
            ).fetchall()
        return [str(r["problem_id"]) for r in rows]

    def clear_concepts(self, session_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM concepts WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM concept_mastery WHERE session_id = ?", (session_id,))

    @staticmethod
    def _question_hash(q: dict[str, Any]) -> str:
        norm = f"{q.get('topic', '')}|{q.get('difficulty', '')}|{str(q.get('question', '')).strip().lower()}"
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    def save_web_questions(self, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Persist unique real-time web-synthesized questions to SQLite and return newly inserted items."""
        now = datetime.now(timezone.utc).isoformat()
        inserted: list[dict[str, Any]] = []
        with self._connect() as conn:
            for q in questions:
                chash = self._question_hash(q)
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO web_quiz_questions (
                        question_id, content_hash, topic, difficulty, question_type,
                        source_url, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        q["id"],
                        chash,
                        q["topic"],
                        q["difficulty"],
                        q["type"],
                        q.get("source_url", ""),
                        json.dumps(q, ensure_ascii=False),
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    inserted.append(q)
        return inserted

    def load_web_questions(self, topic: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if topic and topic != "all":
                rows = conn.execute(
                    "SELECT payload_json FROM web_quiz_questions WHERE topic = ? ORDER BY created_at DESC",
                    (topic,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM web_quiz_questions ORDER BY created_at DESC"
                ).fetchall()
        loaded: list[dict[str, Any]] = []
        for row in rows:
            try:
                loaded.append(json.loads(row["payload_json"]))
            except json.JSONDecodeError:
                continue
        return loaded

    def count_web_questions(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM web_quiz_questions").fetchone()
        return int(row["cnt"])

    def record_topic_performance(self, session_id: str, topic: str, is_correct: bool) -> dict[str, Any]:
        """Update persistent per-topic accuracy and auto-compute adaptive target difficulty."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM quiz_adaptive_stats WHERE session_id = ? AND topic = ?",
                (session_id, topic),
            ).fetchone()
            attempts = (int(row["attempts"]) if row else 0) + 1
            correct = (int(row["correct"]) if row else 0) + (1 if is_correct else 0)
            acc = (correct / attempts) * 100.0
            target = "easy" if acc < 55.0 else ("medium" if acc <= 80.0 else "advanced")

            conn.execute(
                """
                INSERT INTO quiz_adaptive_stats (
                    session_id, topic, attempts, correct, target_difficulty, sync_cursor, last_web_sync_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, NULL, ?)
                ON CONFLICT(session_id, topic) DO UPDATE SET
                    attempts=excluded.attempts,
                    correct=excluded.correct,
                    target_difficulty=excluded.target_difficulty,
                    updated_at=excluded.updated_at
                """,
                (session_id, topic, attempts, correct, target, now),
            )
        return {
            "topic": topic,
            "attempts": attempts,
            "correct": correct,
            "accuracy_pct": round(acc, 1),
            "target_difficulty": target,
        }

    def get_topic_stats(self, topic: str, session_id: str = GLOBAL_KEY) -> dict[str, Any]:
        """Per-visitor accuracy plus the shared documentation-sync position for a topic."""
        with self._connect() as conn:
            rows = {
                r["session_id"]: r
                for r in conn.execute(
                    "SELECT * FROM quiz_adaptive_stats WHERE topic = ? AND session_id IN (?, ?)",
                    (topic, session_id, GLOBAL_KEY),
                )
            }
        mine, shared = rows.get(session_id), rows.get(GLOBAL_KEY)
        attempts = int(mine["attempts"]) if mine else 0
        correct = int(mine["correct"]) if mine else 0
        return {
            "topic": topic,
            "attempts": attempts,
            "correct": correct,
            "accuracy_pct": round((correct / attempts) * 100.0, 1) if attempts else None,
            "target_difficulty": mine["target_difficulty"] if mine else "mixed",
            "sync_cursor": int(shared["sync_cursor"]) if shared else 0,
            "last_web_sync_at": shared["last_web_sync_at"] if shared else None,
        }

    def advance_sync_cursor(self, topic: str) -> int:
        """Rotate the official web doc URL index for a topic and timestamp the sync."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT sync_cursor FROM quiz_adaptive_stats WHERE session_id = ? AND topic = ?",
                (GLOBAL_KEY, topic),
            ).fetchone()
            next_cursor = (int(row["sync_cursor"]) + 1) if row else 1
            conn.execute(
                """
                INSERT INTO quiz_adaptive_stats (
                    session_id, topic, attempts, correct, target_difficulty, sync_cursor, last_web_sync_at, updated_at
                ) VALUES (?, ?, 0, 0, 'mixed', ?, ?, ?)
                ON CONFLICT(session_id, topic) DO UPDATE SET
                    sync_cursor=excluded.sync_cursor,
                    last_web_sync_at=excluded.last_web_sync_at,
                    updated_at=excluded.updated_at
                """,
                (GLOBAL_KEY, topic, next_cursor, now, now),
            )
        return next_cursor

    @staticmethod
    def _row_to_mastery(row: Any) -> MasteryRecord:
        return MasteryRecord(
            concept_id=row["concept_id"],
            title=row["title"],
            attempts=int(row["attempts"]),
            correct=int(row["correct"]),
            streak=int(row["streak"]),
            miss_streak=int(row["miss_streak"]),
            current_difficulty="medium" if row["current_difficulty"] == "medium" else "easy",
            next_review_at=row["next_review_at"],
            last_missed=bool(row["last_missed"]),
        )
