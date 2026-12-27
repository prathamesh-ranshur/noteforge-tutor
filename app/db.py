"""SQLite persistence layer for concepts, spaced-repetition mastery, and code attempts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.schemas import ConceptCard, MasteryRecord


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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS concepts (
                    concept_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    section TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    key_terms_json TEXT NOT NULL,
                    flashcard_front TEXT NOT NULL,
                    flashcard_back TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS concept_mastery (
                    concept_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    correct INTEGER NOT NULL DEFAULT 0,
                    streak INTEGER NOT NULL DEFAULT 0,
                    miss_streak INTEGER NOT NULL DEFAULT 0,
                    current_difficulty TEXT NOT NULL DEFAULT 'easy',
                    next_review_at TEXT,
                    last_missed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS code_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    problem_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    passed_count INTEGER NOT NULL,
                    total_count INTEGER NOT NULL,
                    all_passed INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def health_check(self) -> tuple[str, int]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM concepts").fetchone()
                return ("ok", int(row["cnt"]))
        except sqlite3.Error as exc:
            return (f"error:{exc}", 0)

    def upsert_concepts(self, concepts: list[ConceptCard]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            for card in concepts:
                conn.execute(
                    """
                    INSERT INTO concepts (
                        concept_id, title, section, summary, key_terms_json,
                        flashcard_front, flashcard_back, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(concept_id) DO UPDATE SET
                        title=excluded.title,
                        section=excluded.section,
                        summary=excluded.summary,
                        key_terms_json=excluded.key_terms_json,
                        flashcard_front=excluded.flashcard_front,
                        flashcard_back=excluded.flashcard_back,
                        updated_at=excluded.updated_at
                    """,
                    (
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
                        concept_id, title, attempts, correct, streak, miss_streak,
                        current_difficulty, next_review_at, last_missed, updated_at
                    ) VALUES (?, ?, 0, 0, 0, 0, 'easy', ?, 0, ?)
                    """,
                    (card.concept_id, card.title, now, now),
                )
        return len(concepts)

    def list_concepts(self) -> list[ConceptCard]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM concepts ORDER BY rowid ASC").fetchall()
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

    def list_mastery(self) -> list[MasteryRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM concept_mastery ORDER BY last_missed DESC, attempts ASC").fetchall()
        return [self._row_to_mastery(r) for r in rows]

    def get_missed_concept_ids(self) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT concept_id FROM concept_mastery WHERE last_missed = 1").fetchall()
        return {r["concept_id"] for r in rows}

    def record_quiz_result(
        self,
        concept_id: str,
        is_correct: bool,
        next_difficulty: str,
        title_fallback: str = "Concept",
    ) -> MasteryRecord:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM concept_mastery WHERE concept_id = ?",
                (concept_id,),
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
                    concept_id, title, attempts, correct, streak, miss_streak,
                    current_difficulty, next_review_at, last_missed, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(concept_id) DO UPDATE SET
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
                "SELECT * FROM concept_mastery WHERE concept_id = ?",
                (concept_id,),
            ).fetchone()
        return self._row_to_mastery(updated)

    def record_code_attempt(self, problem_id: str, mode: str, passed: int, total: int, all_passed: bool) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO code_attempts (problem_id, mode, passed_count, total_count, all_passed, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (problem_id, mode, passed, total, 1 if all_passed else 0, now),
            )

    def get_solved_problem_ids(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT problem_id FROM code_attempts WHERE all_passed = 1 ORDER BY problem_id ASC"
            ).fetchall()
        return [str(r["problem_id"]) for r in rows]

    def clear_concepts(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM concepts")
            conn.execute("DELETE FROM concept_mastery")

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
