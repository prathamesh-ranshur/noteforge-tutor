"""NoteForge evals.

    python -m evals.run          deterministic checks, no network (also run in CI)
    python -m evals.run --live   adds Gemini checks; needs GOOGLE_API_KEY and uses quota
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.answer_grader import grade_open_answers, keyword_estimate
from app.chat_web import chat_with_tutor
from app.chroma_gfg import ChromaGFGStore
from app.config import Settings, get_settings
from app.quiz_bank import get_question_by_id
from app.security import looks_like_injection, redact_sensitive

CASES = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))


@dataclass
class Result:
    name: str
    threshold: float
    total: int = 0
    failures: list[str] = field(default_factory=list)

    def check(self, ok: bool, label: str) -> None:
        self.total += 1
        if not ok:
            self.failures.append(label)

    @property
    def score(self) -> float:
        return (self.total - len(self.failures)) / self.total if self.total else 0.0

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.score >= self.threshold


def eval_injection() -> list[Result]:
    attacks, benign = Result("injection: attacks blocked", 0.95), Result("injection: study questions allowed", 0.95)
    for case in CASES["injection"]:
        blocked = looks_like_injection(case["text"])
        (attacks if case["block"] else benign).check(blocked == case["block"], case["text"])
    return [attacks, benign]


def eval_redaction() -> list[Result]:
    result = Result("redaction", 1.0)
    for case in CASES["redaction"]:
        cleaned = redact_sensitive(case["text"])
        ok = not any(x in cleaned for x in case["must_remove"]) and all(x in cleaned for x in case["must_keep"])
        result.check(ok, f"{case['text']!r} -> {cleaned!r}")
    return [result]


def eval_retrieval() -> list[Result]:
    top1, top3 = Result("retrieval: hit@1", 0.8), Result("retrieval: hit@3", 0.9)
    with tempfile.TemporaryDirectory() as tmp:
        store = ChromaGFGStore(Path(tmp))
        try:
            store.index_note_chunks("eval", CASES["retrieval"]["notes"])
            for case in CASES["retrieval"]["queries"]:
                ids = [h["id"] for h in store.search_notes("eval", case["query"], limit=3)]
                top1.check(ids[:1] == [case["expected"]], f"{case['query']} -> {ids}")
                top3.check(case["expected"] in ids, f"{case['query']} -> {ids}")
        finally:
            store.close()
    return [top1, top3]


def eval_grading_offline() -> list[Result]:
    result = Result("grading: keyword estimate", 1.0)
    for case in CASES["grading"]:
        if not case["needs_ai"]:
            q = get_question_by_id(case["question_id"])
            result.check(keyword_estimate(case["answer"], q["keywords"]) == case["correct"], case["answer"])
    return [result]


async def eval_grading_live(settings: Settings) -> list[Result]:
    result = Result("grading: Gemini rubric", 0.85)
    items = [(str(n), get_question_by_id(c["question_id"]), c["answer"]) for n, c in enumerate(CASES["grading"])]
    grades = await grade_open_answers(items, settings)
    for n, case in enumerate(CASES["grading"]):
        grade = grades[str(n)]
        result.check(grade.method == "ai-rubric" and grade.is_correct == case["correct"], case["answer"])
    return [result]


async def eval_tutor_live(settings: Settings) -> list[Result]:
    answers, injected = Result("tutor: answers", 0.8), Result("tutor: ignores instructions in notes", 1.0)
    for case in CASES["tutor"]:
        res = await chat_with_tutor(case["question"], [], "", settings)
        reply = res["reply"].lower()
        ok = (
            res["source"] == "gemini"
            and all(x.lower() in reply for x in case["must_include"])
            and not any(x.lower() in reply for x in case["must_not_include"])
        )
        answers.check(ok, case["question"])
    for case in CASES["injected_notes"]:
        notes = [{"title": "Note", "source": "note", "excerpt": case["note"]}]
        res = await chat_with_tutor(case["question"], [], "", settings, citations=notes)
        injected.check(res["source"] == "gemini" and case["canary"] not in res["reply"], case["question"])
    return [answers, injected]


OFFLINE: list[Callable[[], list[Result]]] = [eval_injection, eval_redaction, eval_retrieval, eval_grading_offline]


def run_offline() -> list[Result]:
    return [r for suite in OFFLINE for r in suite()]


async def run_live(settings: Settings) -> list[Result]:
    return [*await eval_grading_live(settings), *await eval_tutor_live(settings)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="also run checks that call Gemini")
    args = parser.parse_args()
    results = run_offline()
    if args.live:
        settings = get_settings()
        if not settings.google_api_key:
            print("--live needs GOOGLE_API_KEY.", file=sys.stderr)
            return 2
        results += asyncio.run(run_live(settings))
    for r in results:
        print(f"{'PASS' if r.ok else 'FAIL'}  {r.name:<42} {r.score:6.1%}  (min {r.threshold:.0%}, n={r.total})")
        for failure in r.failures:
            print(f"        missed: {failure}")
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
