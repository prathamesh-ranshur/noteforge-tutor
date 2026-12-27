"""Pydantic v2 request and response schemas for NoteForge Tutor."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str = "NoteForge Tutor"
    environment: str
    deployment_target: Literal["vercel", "local"]
    llm_mode: str
    voice_backend: str
    code_exec_mode: Literal["pyodide-recommended", "local-subprocess"]
    db_status: str
    problem_count: int
    concept_count: int


class ConceptCard(BaseModel):
    concept_id: str
    title: str
    section: str
    summary: str
    key_terms: list[str] = Field(default_factory=list)
    flashcard_front: str
    flashcard_back: str


class MasteryRecord(BaseModel):
    concept_id: str
    title: str
    attempts: int = 0
    correct: int = 0
    streak: int = 0
    miss_streak: int = 0
    current_difficulty: Literal["easy", "medium"] = "easy"
    next_review_at: str | None = None
    last_missed: bool = False


class NotesForgeRequest(BaseModel):
    title: str = Field(default="Study Notes", min_length=1, max_length=160)
    content: str = Field(..., min_length=10, max_length=100_000)


class NotesForgeResponse(BaseModel):
    title: str
    chunk_count: int
    concepts: list[ConceptCard]
    mastery_synced: int


class QuizQuestion(BaseModel):
    question_id: str
    concept_id: str
    concept_title: str
    difficulty: Literal["easy", "medium"]
    question_type: Literal["mcq", "scenario", "fill_blank"]
    prompt: str
    options: list[str]
    correct_index: int
    explanation: str


class QuizGenerateRequest(BaseModel):
    difficulty: Literal["easy", "medium", "adaptive"] = "adaptive"
    count: int = Field(default=5, ge=1, le=20)
    retry_missed: bool = False
    current_adaptive_level: Literal["easy", "medium"] = "easy"


class QuizGenerateResponse(BaseModel):
    mode: Literal["easy", "medium", "adaptive"]
    effective_difficulty: Literal["easy", "medium"]
    questions: list[QuizQuestion]


class QuizAnswerRequest(BaseModel):
    question_id: str
    concept_id: str
    difficulty: Literal["easy", "medium"]
    selected_index: int
    correct_index: int
    mode: Literal["easy", "medium", "adaptive"] = "adaptive"
    consecutive_correct: int = Field(default=0, ge=0)
    consecutive_misses: int = Field(default=0, ge=0)


class QuizAnswerResponse(BaseModel):
    is_correct: bool
    next_difficulty: Literal["easy", "medium"]
    consecutive_correct: int
    consecutive_misses: int
    promotion_event: Literal["promoted", "demoted", "unchanged"]
    mastery: MasteryRecord


class ProblemExample(BaseModel):
    input: dict[str, Any]
    output: Any
    explanation: str = ""


class ProblemSummary(BaseModel):
    id: str
    title: str
    difficulty: Literal["easy", "medium"]
    topic: str
    description: str
    function_name: str
    starter_code: str
    rules: list[str]
    constraints: list[str]
    examples: list[ProblemExample]
    hint: str
    sample_tests: list[dict[str, Any]]
    hidden_test_count: int


class CodeRunRequest(BaseModel):
    problem_id: str
    code: str = Field(..., min_length=1, max_length=25_000)
    mode: Literal["samples", "submit"] = "samples"


class TestDiff(BaseModel):
    test_name: str
    passed: bool
    expected: Any = None
    actual: Any = None
    runtime_ms: float = 0.0
    error: str | None = None
    error_line: int | None = None


class CodeRunResponse(BaseModel):
    problem_id: str
    mode: Literal["samples", "submit"]
    all_passed: bool
    passed_count: int
    total_count: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    blocked_reason: str | None = None
    diffs: list[TestDiff] = Field(default_factory=list)


class BrainExplainRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=300)
    context: str = Field(default="", max_length=4000)
    question: str = Field(default="", max_length=1000)


class BrainExplainResponse(BaseModel):
    topic: str
    plain_explanation: str
    analogy: str
    example: str
    check_question: str
    mermaid_diagram: str
    source: Literal["gemini", "offline-fallback"]


class VisualStep(BaseModel):
    step_number: int
    title: str
    note: str
    node_id: str


class VisualGuideRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=300)
    context: str = Field(default="", max_length=4000)
    diagram_type: Literal["flowchart", "sequenceDiagram", "stateDiagram-v2"] = "flowchart"


class VisualGuideResponse(BaseModel):
    topic: str
    diagram_type: Literal["flowchart", "sequenceDiagram", "stateDiagram-v2"]
    mermaid_diagram: str
    steps: list[VisualStep]
    source: Literal["gemini", "offline-fallback"]


class VoiceTranscribeResponse(BaseModel):
    transcript: str
    cleaned_transcript: str
    backend: str
