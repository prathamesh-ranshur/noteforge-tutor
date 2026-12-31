"""NoteForge Tutor — FastAPI Backend (Vercel Serverless, Gemini Live, Multimodal & Local Ready)."""

from __future__ import annotations

import json
import logging
import random
import time
from typing import Any, AsyncGenerator, Literal

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.answer_grader import OPEN_TYPES, OpenGrade, grade_open_answers, verify_code_solutions
from app.chat_web import chat_with_tutor, fetch_and_explain_url
from app.chroma_gfg import ChromaGFGStore
from app.code_runner import load_problems, run_code_sandboxed, to_problem_summary
from app.config import get_settings
from app.db import NoteForgeDB
from app.gemini import configure_budget, user_message_for
from app.gfg_bank import GFG_PROBLEMS
from app.ingest import DEFAULT_STARTER_NOTES, parse_notes_to_concepts
from app.llm_brain import explain_simply
from app.media_live import (
    explain_uploaded_image,
    generate_concept_image,
    generate_concept_video,
    mint_live_ephemeral_token,
)
from app.quiz_bank import get_question_by_id, register_dynamic_questions
from app.quiz_bank.engine import (
    coding_problem_spec,
    generate_bank_quiz,
    get_bank_metadata,
    grade_and_analyze_quiz,
    run_bank_coding_question,
)
from app.quiz_bank.web_sync import TOPIC_WEB_SOURCES, ensure_question_deficit, sync_web_questions_for_topic
from app.quiz_engine import adjust_adaptive_difficulty, generate_quiz_questions
from app.schemas import (
    BrainExplainRequest,
    BrainExplainResponse,
    CodeRunRequest,
    CodeRunResponse,
    ConceptCard,
    HealthResponse,
    MasteryRecord,
    NotesForgeRequest,
    NotesForgeResponse,
    ProblemSummary,
    QuizAnswerRequest,
    QuizAnswerResponse,
    QuizGenerateRequest,
    QuizGenerateResponse,
    VisualGuideRequest,
    VisualGuideResponse,
    VoiceTranscribeResponse,
)
from app.security import (
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    check_prompt_injection,
    client_ip,
    redact_secrets,
    sanitize_untrusted,
    verify_optional_api_key,
)
from app.session import SessionMiddleware, session_id
from app.tutor import Skill, create_check, stream_reply
from app.visual_agent import build_visual_guide
from app.voice import transcribe_audio_local


class ChatTurn(BaseModel):
    role: Literal["user", "model"] = "user"
    text: str = Field(..., min_length=1, max_length=12000)


class ChatAskRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=40)
    active_context: str = Field(default="", max_length=8000)


class TutorRequest(ChatAskRequest):
    skill: Skill = "ask"


class TutorCheckRequest(BaseModel):
    topic: str = Field(default="the topic we are discussing", min_length=1, max_length=300)
    history: list[ChatTurn] = Field(default_factory=list, max_length=40)
    active_context: str = Field(default="", max_length=8000)


class ForgeUrlRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=1000)
    question: str = Field(default="", max_length=400)


class LiveTokenRequest(BaseModel):
    topic: str = Field(default="AI Engineering", max_length=200)


class MediaPromptRequest(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=600)


class BankQuizRequest(BaseModel):
    topic: str = Field(default="all", max_length=60)
    difficulty: Literal["easy", "medium", "advanced", "mixed"] = "mixed"
    question_type: Literal["mixed", "mcq", "multiselect", "coding", "output", "debugging", "interview", "scenario"] = "mixed"
    count: int = Field(default=8, ge=1, le=40)
    query: str = Field(default="", max_length=200)
    interview_mode: bool = False
    auto_web_sync: bool = False
    allow_repeats: bool = False


class WebQuizSyncRequest(BaseModel):
    topic: str = Field(default="python", max_length=60)
    difficulty: Literal["adaptive", "easy", "medium", "advanced", "mixed"] = "adaptive"
    batch_size: int = Field(default=8, ge=3, le=15)
    custom_url: str = Field(default="", max_length=1000)


class BankCodeCheckRequest(BaseModel):
    question_id: str = Field(..., min_length=2, max_length=60)
    code: str = Field(..., min_length=1, max_length=20000)


class BankQuizSubmitRequest(BaseModel):
    question_ids: list[str] = Field(..., max_length=60)
    answers: dict[str, Any] = Field(default_factory=dict)
    hints_used_by_q: dict[str, int] = Field(default_factory=dict)
    elapsed_sec: int = Field(default=0, ge=0)
    coding_passed_ids: list[str] = Field(default_factory=list)


class MarkSolvedRequest(BaseModel):
    problem_id: str = Field(..., min_length=2, max_length=80)
    mode: Literal["samples", "submit"] = "submit"
    passed_count: int = Field(default=1, ge=1)
    total_count: int = Field(default=1, ge=1)


class CodeReviewRequest(BaseModel):
    problem_id: str = Field(..., min_length=2, max_length=80)
    code: str = Field(..., min_length=1, max_length=20000)
    test_diff: str = Field(default="", max_length=6000)


class MockInterviewSubmitRequest(BaseModel):
    coding_problem_ids: list[str] = Field(default_factory=list, max_length=10)
    coding_passed_ids: list[str] = Field(default_factory=list, max_length=10)
    coding_solutions: dict[str, str] = Field(default_factory=dict)
    question_ids: list[str] = Field(default_factory=list, max_length=60)
    answers: dict[str, Any] = Field(default_factory=dict)
    hints_used_by_q: dict[str, int] = Field(default_factory=dict)
    elapsed_sec: int = Field(default=0, ge=0)


logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_AUDIO_BYTES = 15 * 1024 * 1024
ALLOWED_UPLOAD_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/heic", "image/heif", "application/pdf"})
SYNC_COOLDOWN_SEC = 600


def create_app() -> FastAPI:
    settings = get_settings()
    db = NoteForgeDB(settings.db_path)
    register_dynamic_questions(db.load_web_questions())
    problems_map = load_problems(settings.problems_dir)
    for gfg_p in GFG_PROBLEMS:
        problems_map[gfg_p["id"]] = gfg_p
    chroma_store = ChromaGFGStore(
        persist_dir=settings.db_path.parent / "chroma_gfg",
        problems=list(problems_map.values()),
    )
    for stored_session, existing_concepts in db.list_concepts_by_session().items():
        chroma_store.index_note_chunks(
            stored_session,
            [
                {
                    "id": c.concept_id,
                    "title": c.title,
                    "text": c.summary,
                    "source": c.section or "notes",
                }
                for c in existing_concepts
            ]
        )
    rate_limiter = SlidingWindowRateLimiter(
        window_sec=settings.rate_limit_window_sec,
        max_requests=settings.rate_limit_max_requests,
    )

    application = FastAPI(
        title="NoteForge Tutor (Mind Stone)",
        version="1.1.0",
        description="Zero-cost-friendly AI Study & Customer Enablement Platform with Gemini Live & Multimodal.",
    )
    configure_budget(db, settings.ai_daily_limit, settings.ai_daily_limit_per_client)
    application.add_middleware(SessionMiddleware)
    application.add_middleware(SecurityHeadersMiddleware)
    application.state.db = db
    application.state.problems = problems_map
    application.state.chroma_gfg = chroma_store
    application.state.rate_limiter = rate_limiter

    last_sync: dict[str, float] = {}

    def ip(request: Request) -> str:
        return client_ip(request, get_settings().trust_proxy_headers)

    def limit(request: Request, bucket: str) -> None:
        application.state.rate_limiter.check(f"{bucket}:{ip(request)}")

    if settings.static_dir.exists():
        application.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")

    @application.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(settings.static_dir / "index.html")

    @application.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        live_settings = get_settings()
        db_status, concept_count = application.state.db.health_check()
        return HealthResponse(
            environment=live_settings.app_env,
            deployment_target="vercel" if live_settings.is_vercel else "local",
            llm_mode=live_settings.llm_mode,
            voice_backend=live_settings.voice_backend,
            code_exec_mode=(
                "local-subprocess" if live_settings.allow_server_code_exec else "pyodide-recommended"
            ),
            db_status=db_status,
            problem_count=len(application.state.problems),
            concept_count=concept_count,
        )

    @application.get("/notes/concepts", response_model=list[ConceptCard])
    async def get_concepts(request: Request) -> list[ConceptCard]:
        return application.state.db.list_concepts(session_id(request))

    @application.get("/notes/mastery", response_model=list[MasteryRecord])
    async def get_mastery(request: Request) -> list[MasteryRecord]:
        return application.state.db.list_mastery(session_id(request))

    @application.post("/notes/forge", response_model=NotesForgeResponse)
    async def forge_notes(req: NotesForgeRequest, request: Request) -> NotesForgeResponse:
        verify_optional_api_key(request, get_settings().app_api_key)
        application.state.rate_limiter.check(f"forge:{ip(request)}")
        concepts = parse_notes_to_concepts(req.content, req.title)
        if not concepts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Could not extract concepts. Paste at least one paragraph or Markdown section.",
            )
        synced = application.state.db.upsert_concepts(session_id(request), concepts)
        application.state.chroma_gfg.index_note_chunks(
                session_id(request),
            [
                {
                    "id": c.concept_id,
                    "title": c.title,
                    "text": c.summary,
                    "source": f"note:{req.title}",
                }
                for c in concepts
            ]
        )
        return NotesForgeResponse(
            title=req.title,
            chunk_count=len(concepts),
            concepts=concepts,
            mastery_synced=synced,
        )

    @application.post("/quiz/generate", response_model=QuizGenerateResponse)
    async def quiz_generate(req: QuizGenerateRequest, request: Request) -> QuizGenerateResponse:
        concepts = application.state.db.list_concepts(session_id(request))
        if not concepts:
            concepts = parse_notes_to_concepts(DEFAULT_STARTER_NOTES, "AI Engineering Starter Pack")
            application.state.db.upsert_concepts(session_id(request), concepts)

        effective: Literal["easy", "medium"] = (
            req.current_adaptive_level if req.difficulty == "adaptive" else req.difficulty
        )
        missed_ids = application.state.db.get_missed_concept_ids(session_id(request)) if req.retry_missed else None
        questions = generate_quiz_questions(
            concepts=concepts,
            difficulty=effective,
            count=req.count,
            missed_ids=missed_ids,
            retry_missed=req.retry_missed,
        )
        return QuizGenerateResponse(
            mode=req.difficulty,
            effective_difficulty=effective,
            questions=questions,
        )

    @application.post("/quiz/answer", response_model=QuizAnswerResponse)
    async def quiz_answer(req: QuizAnswerRequest, request: Request) -> QuizAnswerResponse:
        is_correct = req.selected_index == req.correct_index
        next_diff, new_corr, new_miss, event = adjust_adaptive_difficulty(
            current_difficulty=req.difficulty,
            is_correct=is_correct,
            consecutive_correct=req.consecutive_correct,
            consecutive_misses=req.consecutive_misses,
            mode=req.mode,
        )
        mastery = application.state.db.record_quiz_result(
            session_id=session_id(request),
            concept_id=req.concept_id,
            is_correct=is_correct,
            next_difficulty=next_diff,
        )
        return QuizAnswerResponse(
            is_correct=is_correct,
            next_difficulty=next_diff,
            consecutive_correct=new_corr,
            consecutive_misses=new_miss,
            promotion_event=event,
            mastery=mastery,
        )

    @application.get("/problems", response_model=list[ProblemSummary])
    async def list_problems_route(
        difficulty: Literal["easy", "medium"] | None = Query(default=None),
    ) -> list[ProblemSummary]:
        items = list(application.state.problems.values())
        if difficulty:
            items = [p for p in items if p["difficulty"] == difficulty]
        return [to_problem_summary(p) for p in items]

    @application.get("/problems/search")
    async def search_problems_route(
        q: str = Query(default="", max_length=200),
        difficulty: Literal["easy", "medium"] | None = Query(default=None),
        category: str | None = Query(default=None, max_length=60),
        limit: int = Query(default=25, ge=1, le=50),
    ) -> dict:
        res = application.state.chroma_gfg.search(query=q, difficulty=difficulty, category=category, limit=limit)
        return {
            "backend": res["backend"],
            "count": res["count"],
            "problems": [to_problem_summary(p).model_dump() for p in res["problems"]],
        }

    @application.get("/problems/solved")
    async def list_solved_problems(request: Request) -> dict:
        solved_ids = application.state.db.get_solved_problem_ids(session_id(request))
        return {
            "solved_ids": solved_ids,
            "solved_count": len(solved_ids),
            "total_count": len(application.state.problems),
        }

    @application.post("/problems/solved")
    async def mark_problem_solved(req: MarkSolvedRequest, request: Request) -> dict:
        if req.problem_id not in application.state.problems:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
        application.state.db.record_code_attempt(
            session_id=session_id(request),
            problem_id=req.problem_id,
            mode=req.mode,
            passed=req.passed_count,
            total=req.total_count,
            all_passed=True,
        )
        solved_ids = application.state.db.get_solved_problem_ids(session_id(request))
        return {
            "solved_ids": solved_ids,
            "solved_count": len(solved_ids),
            "total_count": len(application.state.problems),
        }

    @application.post("/code/review")
    async def code_review(req: CodeReviewRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"review:{ip(request)}")
        problem = application.state.problems.get(req.problem_id)
        if not problem:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
        review_prompt = (
            "Review my Python solution for this coding problem. "
            "Cover: (1) correctness bugs or missed edge cases, (2) time & space Big-O complexity, "
            "and (3) one concrete optimization hint. Keep it concise and encouraging.\n\n"
            f"Problem: {problem['title']} ({problem['difficulty']})\n"
            f"Description: {problem['description']}\n"
            f"My code:\n```python\n{sanitize_untrusted(req.code)}\n```\n"
            f"Latest test output:\n{sanitize_untrusted(req.test_diff) or 'No tests run yet.'}"
        )
        res = await chat_with_tutor(
            message=redact_secrets(review_prompt),
            history=[],
            active_context=redact_secrets(f"{problem['title']}: {problem['description']}"),
            settings=live_settings,
        )
        return {
            "problem_id": req.problem_id,
            "title": problem["title"],
            "review": res["reply"],
            "source": res["source"],
            "model": res["model"],
        }

    @application.get("/problems/{problem_id}/bundle")
    async def get_problem_bundle(problem_id: str) -> dict:
        problem = application.state.problems.get(problem_id)
        if not problem:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
        return problem

    @application.post("/code/run", response_model=CodeRunResponse)
    async def code_run(req: CodeRunRequest, request: Request) -> CodeRunResponse:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"code:{ip(request)}")

        problem = application.state.problems.get(req.problem_id)
        if not problem:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

        if not live_settings.allow_server_code_exec:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Server-side code execution is disabled on public hosting. Use in-browser Pyodide WASM mode.",
            )

        result = await run_in_threadpool(
            run_code_sandboxed,
            problem=problem,
            code=req.code,
            mode=req.mode,
            timeout_sec=live_settings.code_timeout_sec,
            max_output_bytes=live_settings.code_max_output_bytes,
        )
        application.state.db.record_code_attempt(
            session_id=session_id(request),
            problem_id=req.problem_id,
            mode=req.mode,
            passed=result.passed_count,
            total=result.total_count,
            all_passed=result.all_passed,
        )
        return result

    @application.post("/brain/explain", response_model=BrainExplainResponse)
    async def brain_explain(req: BrainExplainRequest, request: Request) -> BrainExplainResponse:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"brain:{ip(request)}")
        check_prompt_injection(f"{req.topic}\n{req.question}")
        return await explain_simply(
            redact_secrets(req.topic),
            redact_secrets(req.context),
            redact_secrets(req.question),
            live_settings,
        )

    @application.post("/brain/explain/stream")
    async def brain_explain_stream(req: BrainExplainRequest, request: Request) -> StreamingResponse:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"brain:{ip(request)}")
        check_prompt_injection(f"{req.topic}\n{req.question}")
        result = await explain_simply(
            redact_secrets(req.topic),
            redact_secrets(req.context),
            redact_secrets(req.question),
            live_settings,
        )

        async def event_stream() -> AsyncGenerator[str, None]:
            for key in ("plain_explanation", "analogy", "example", "check_question", "mermaid_diagram"):
                chunk = json.dumps({"field": key, "value": getattr(result, key)})
                yield f"data: {chunk}\n\n"
            yield f"data: {json.dumps({'done': True, 'source': result.source})}\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @application.post("/brain/explain-image")
    async def brain_explain_image(
        request: Request,
        file: UploadFile = File(...),
        prompt: str = Form(default="Explain this study diagram simply."),
    ) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"vision:{ip(request)}")
        check_prompt_injection(prompt)
        image_bytes = await file.read(MAX_IMAGE_BYTES + 1)
        if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image must be under 6 MB.")
        mime = file.content_type or "image/png"
        if mime not in ALLOWED_UPLOAD_TYPES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload a PNG, JPEG, WebP, HEIC, or PDF file.")
        result = await explain_uploaded_image(image_bytes, mime, prompt, live_settings)
        if result.get("source") == "gemini" and result.get("plain_explanation"):
            safe_name = (file.filename or "upload").replace(" ", "_")[:40]
            application.state.chroma_gfg.index_note_chunks(
                session_id(request),
                [
                    {
                        "id": f"upload_{safe_name}_{abs(hash(result['plain_explanation'])) % 1_000_000}",
                        "title": file.filename or "Uploaded Study Visual",
                        "text": f"{result['plain_explanation']} {' '.join(result.get('key_takeaways', []))}",
                        "source": f"upload:{safe_name}",
                    }
                ]
            )
        return result

    @application.post("/live/token")
    async def live_token(req: LiveTokenRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"live:{ip(request)}")
        check_prompt_injection(req.topic)
        return await mint_live_ephemeral_token(live_settings, req.topic)

    @application.post("/media/image")
    async def media_image(req: MediaPromptRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"media:{ip(request)}")
        check_prompt_injection(req.prompt)
        return await generate_concept_image(req.prompt, live_settings)

    @application.post("/media/video")
    async def media_video(req: MediaPromptRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"media:{ip(request)}")
        check_prompt_injection(req.prompt)
        return await generate_concept_video(req.prompt, live_settings)

    @application.post("/visual/guide", response_model=VisualGuideResponse)
    async def visual_guide(req: VisualGuideRequest, request: Request) -> VisualGuideResponse:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"visual:{ip(request)}")
        check_prompt_injection(req.topic)
        return await build_visual_guide(req.topic, req.context, req.diagram_type, live_settings)

    @application.post("/voice/transcribe", response_model=VoiceTranscribeResponse)
    async def voice_transcribe(request: Request, file: UploadFile = File(...)) -> VoiceTranscribeResponse:
        live_settings = get_settings()
        if live_settings.voice_backend != "faster-whisper":
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail="Server transcription is disabled. Browser Web Speech API is active (zero-cost Vercel mode).",
            )
        limit(request, "voice")
        audio_bytes = await file.read(MAX_AUDIO_BYTES + 1)
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Audio must be under 15 MB.")
        try:
            raw, cleaned = await run_in_threadpool(transcribe_audio_local, audio_bytes)
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc
        return VoiceTranscribeResponse(
            transcript=raw,
            cleaned_transcript=cleaned,
            backend="faster-whisper",
        )

    @application.get("/resources")
    async def get_learning_resources(
        topic: str | None = Query(default=None),
        level: str | None = Query(default=None),
    ) -> dict:
        hub_path = get_settings().problems_dir.parent / "resources" / "learning_hub.json"
        if not hub_path.exists():
            return {"title": "Learning Hub", "topics": []}
        data = json.loads(hub_path.read_text(encoding="utf-8"))
        topics = data.get("topics", [])
        if topic:
            t_low = topic.strip().lower()
            topics = [t for t in topics if t["id"].lower() == t_low or t_low in t["name"].lower()]
        if level:
            l_low = level.strip().lower()
            filtered = []
            for t in topics:
                res = [r for r in t.get("resources", []) if l_low in r.get("level", "").lower()]
                if res:
                    filtered.append({**t, "resources": res})
            topics = filtered
        return {
            "title": data.get("title", "Learning Hub"),
            "description": data.get("description", ""),
            "topic_count": len(topics),
            "topics": topics,
        }

    @application.post("/chat/ask")
    async def chat_ask(req: ChatAskRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"chat:{ip(request)}")
        check_prompt_injection(req.message)
        citations = application.state.chroma_gfg.search_notes(session_id(request), req.message, limit=3)
        history_dicts = [{"role": t.role, "text": redact_secrets(t.text)} for t in req.history]
        return await chat_with_tutor(
            redact_secrets(req.message),
            history_dicts,
            redact_secrets(req.active_context),
            live_settings,
            citations=citations,
        )

    @application.post("/chat/stream")
    async def chat_stream(req: TutorRequest, request: Request) -> StreamingResponse:
        limit(request, "chat")
        check_prompt_injection(req.message)
        events = stream_reply(
            message=req.message,
            history=[t.model_dump() for t in req.history],
            context=req.active_context,
            skill=req.skill,
            citations=application.state.chroma_gfg.search_notes(session_id(request), req.message, limit=3),
            settings=get_settings(),
        )

        async def body() -> AsyncGenerator[str, None]:
            async for event in events:
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(
            body(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @application.post("/chat/check")
    async def chat_check(req: TutorCheckRequest, request: Request) -> dict:
        """One practice question for the chat window."""
        limit(request, "chat")
        check_prompt_injection(req.topic)
        live_settings = get_settings()
        if not live_settings.google_api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Practice questions need a Gemini key on this server. Try the Quiz Arena instead.",
            )
        try:
            return await create_check(
                req.topic, [t.model_dump() for t in req.history], req.active_context, live_settings
            )
        except Exception as exc:
            logger.warning("tutor check failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=user_message_for(exc)) from exc

    @application.post("/notes/forge-url")
    async def forge_from_url(req: ForgeUrlRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"url:{ip(request)}")
        check_prompt_injection(req.question)
        web_data = await fetch_and_explain_url(req.url, live_settings, req.question)
        concepts = parse_notes_to_concepts(web_data["extracted_text"], web_data["title"])
        synced = application.state.db.upsert_concepts(session_id(request), concepts) if concepts else 0
        if concepts:
            application.state.chroma_gfg.index_note_chunks(
                session_id(request),
                [
                    {
                        "id": c.concept_id,
                        "title": c.title,
                        "text": c.summary,
                        "source": f"url:{web_data['url']}",
                    }
                    for c in concepts
                ]
            )
        return {
            "url": web_data["url"],
            "title": web_data["title"],
            "summary": web_data["summary"],
            "key_takeaways": web_data["key_takeaways"],
            "analogy": web_data["analogy"],
            "source": web_data["source"],
            "model": web_data["model"],
            "chunk_count": len(concepts),
            "mastery_synced": synced,
            "context_preview": web_data["extracted_text"][:4000],
        }

    @application.post("/notes/clear")
    async def clear_notes(request: Request) -> dict:
        application.state.db.clear_concepts(session_id(request))
        application.state.chroma_gfg.clear_notes(session_id(request))
        return {"status": "cleared"}

    @application.get("/quiz/bank/meta")
    async def quiz_bank_meta(request: Request) -> dict:
        return get_bank_metadata(session_id(request))

    @application.post("/quiz/bank/web-sync")
    async def quiz_bank_web_sync(req: WebQuizSyncRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"websync:{ip(request)}")
        topic_key = req.topic.strip().lower()
        if topic_key == "all":
            topics = list(TOPIC_WEB_SOURCES.keys())
            cursor_sum = sum(application.state.db.get_topic_stats(t)["sync_cursor"] for t in topics)
            topic_key = topics[cursor_sum % len(topics)]
        try:
            return await sync_web_questions_for_topic(
                topic=topic_key,
                db=application.state.db,
                settings=live_settings,
                target_difficulty=req.difficulty,
                batch_size=req.batch_size,
                custom_url=req.custom_url,
                session_id=session_id(request),
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not sync new questions right now. Please retry later.",
            ) from exc

    async def _silent_background_web_sync(topic_key: str, target_diff: str, sid: str, batch_size: int = 6) -> None:
        live_settings = get_settings()
        now = time.monotonic()
        if not live_settings.google_api_key or now - last_sync.get(topic_key, -SYNC_COOLDOWN_SEC) < SYNC_COOLDOWN_SEC:
            return
        last_sync[topic_key] = now
        try:
            if topic_key == "all":
                topics = list(TOPIC_WEB_SOURCES.keys())
                cursor_sum = sum(application.state.db.get_topic_stats(t)["sync_cursor"] for t in topics)
                topic_key = topics[cursor_sum % len(topics)]
            await sync_web_questions_for_topic(
                topic=topic_key,
                db=application.state.db,
                settings=live_settings,
                target_difficulty=target_diff,
                session_id=sid,
                batch_size=batch_size,
            )
        except Exception as exc:
            logger.warning("background web sync failed (%s)", type(exc).__name__)

    async def _grade_answers(
        question_ids: list[str], answers: dict[str, Any], claimed_ids: list[str]
    ) -> tuple[dict[str, OpenGrade], list[str], bool]:
        """Grade written answers and, where the server may run code, re-check claimed coding passes."""
        live_settings = get_settings()
        asked = {qid: q for qid in question_ids if (q := get_question_by_id(qid.split("#r", 1)[0]))}
        open_grades = await grade_open_answers(
            [(qid, q, str(answers[qid])) for qid, q in asked.items() if q["type"] in OPEN_TYPES and answers.get(qid)],
            live_settings,
        )
        if not live_settings.allow_server_code_exec:
            return open_grades, claimed_ids, False
        claimed = set(claimed_ids)
        passed = await run_in_threadpool(
            verify_code_solutions,
            [
                (qid, coding_problem_spec(q), str(answers[qid])[:20_000])
                for qid, q in asked.items()
                if q["type"] == "coding" and qid in claimed and answers.get(qid)
            ],
            live_settings,
        )
        return open_grades, list(passed), True

    @application.get("/quiz/bank/coding-tests/{question_id}")
    async def quiz_bank_coding_tests(question_id: str) -> dict:
        """Tests for running a quiz coding question in the browser when server execution is off."""
        q = get_question_by_id(question_id.split("#r", 1)[0])
        if not q or q["type"] != "coding":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding question not found.")
        return coding_problem_spec(q)

    @application.post("/quiz/bank/generate")
    async def quiz_bank_generate(
        req: BankQuizRequest, request: Request, background_tasks: BackgroundTasks
    ) -> dict:
        limit(request, "generate")
        sid = session_id(request)
        result = generate_bank_quiz(
                session_id=sid,
            topic=req.topic,
            difficulty=req.difficulty,
            question_type=req.question_type,
            count=req.count,
            query=req.query,
            interview_mode=req.interview_mode,
        )
        live_settings = get_settings()
        deficit = req.count - int(result.get("returned_count", 0))
        if deficit > 0 and live_settings.google_api_key:
            effective_type = "mixed" if req.interview_mode else req.question_type
            await ensure_question_deficit(
                topic=req.topic,
                difficulty=req.difficulty,
                question_type=effective_type,
                deficit=deficit,
                session_id=sid,
                db=application.state.db,
                settings=live_settings,
            )
            result = generate_bank_quiz(
                session_id=sid,
                topic=req.topic,
                difficulty=req.difficulty,
                question_type=req.question_type,
                count=req.count,
                query=req.query,
                interview_mode=req.interview_mode,
                allow_repeats=req.allow_repeats,
            )
        elif deficit > 0 and not live_settings.google_api_key:
            if req.allow_repeats and result.get("returned_count", 0) > 0:
                result = generate_bank_quiz(
                session_id=sid,
                    topic=req.topic,
                    difficulty=req.difficulty,
                    question_type=req.question_type,
                    count=req.count,
                    query=req.query,
                    interview_mode=req.interview_mode,
                    allow_repeats=True,
                )
            else:
                result["notice"] = (
                    f"{result.get('notice') or ''} "
                    "(Live web sync skipped: GOOGLE_API_KEY not loaded in server environment.)"
                ).strip()
        else:
            background_tasks.add_task(
                _silent_background_web_sync,
                req.topic,
                "adaptive" if req.difficulty == "mixed" else req.difficulty,
                sid,
                6,
            )
        return result

    @application.post("/quiz/bank/code-check")
    async def quiz_bank_code_check(req: BankCodeCheckRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"code:{ip(request)}")
        if not live_settings.allow_server_code_exec:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Server-side code execution is disabled on public hosting. Submit your solution for model-answer review or run locally.",
            )
        return await run_in_threadpool(
            run_bank_coding_question,
            question_id=req.question_id,
            code=req.code,
            timeout_sec=live_settings.code_timeout_sec,
            max_output_bytes=live_settings.code_max_output_bytes,
        )

    @application.post("/quiz/bank/submit")
    async def quiz_bank_submit(
        req: BankQuizSubmitRequest, request: Request, background_tasks: BackgroundTasks
    ) -> dict:
        limit(request, "submit")
        sid = session_id(request)
        open_grades, passed_ids, verified = await _grade_answers(
            req.question_ids, req.answers, req.coding_passed_ids
        )
        report = grade_and_analyze_quiz(
            session_id=sid,
            open_grades=open_grades,
            coding_verified=verified,
            answers=req.answers,
            question_ids=req.question_ids,
            hints_used_by_q=req.hints_used_by_q,
            elapsed_sec=req.elapsed_sec,
            coding_passed_ids=passed_ids,
        )
        topic_updates: dict[str, dict] = {}
        for item in report.get("review", []):
            t_id = item.get("topic")
            if t_id:
                topic_updates[t_id] = application.state.db.record_topic_performance(
                    sid, t_id, bool(item.get("is_correct"))
                )
        weakest = None
        if topic_updates:
            weakest = min(
                topic_updates.values(),
                key=lambda s: s["accuracy_pct"] if s["accuracy_pct"] is not None else 100.0,
            )["topic"]
        report["topic_adaptive_stats"] = topic_updates
        report["recommended_sync_topic"] = weakest
        if weakest:
            background_tasks.add_task(_silent_background_web_sync, weakest, "adaptive", sid, 6)
        return report

    @application.post("/mock-interview/start")
    async def mock_interview_start(request: Request) -> dict:
        """Assemble a timed 45-min mock interview: 1 Easy + 1 Medium GfG coding + 5 conceptual/scenario questions."""
        gfg_easy = [p for p in GFG_PROBLEMS if p["difficulty"] == "easy"]
        gfg_med = [p for p in GFG_PROBLEMS if p["difficulty"] == "medium"]
        picked_easy = random.choice(gfg_easy)
        picked_med = random.choice(gfg_med)
        bank_res = generate_bank_quiz(
            session_id=session_id(request),
            topic="all",
            difficulty="mixed",
            question_type="mixed",
            count=5,
            interview_mode=True,
        )
        return {
            "duration_sec": 45 * 60,
            "coding_problems": [
                {
                    "id": p["id"],
                    "title": p["title"],
                    "difficulty": p["difficulty"],
                    "category": p.get("category", "General"),
                    "description": p["description"],
                    "starter_code": p["starter_code"],
                    "hint": p["hint"],
                    "sample_tests": p["sample_tests"],
                }
                for p in (picked_easy, picked_med)
            ],
            "questions": bank_res["questions"],
        }

    @application.post("/mock-interview/submit")
    async def mock_interview_submit(req: MockInterviewSubmitRequest, request: Request) -> dict:
        """Return a hiring-style rubric combining DSA coding pass rate and conceptual/scenario depth."""
        limit(request, "submit")
        live_settings = get_settings()
        open_grades, _, _ = await _grade_answers(req.question_ids, req.answers, [])
        coding_ids = list(dict.fromkeys(req.coding_problem_ids))
        claimed = [pid for pid in coding_ids if pid in set(req.coding_passed_ids)]
        if live_settings.allow_server_code_exec:
            coding_passed_ids = await run_in_threadpool(
                verify_code_solutions,
                [
                    (pid, application.state.problems[pid], req.coding_solutions[pid][:20_000])
                    for pid in claimed
                    if pid in application.state.problems and pid in req.coding_solutions
                ],
                live_settings,
            )
        else:
            coding_passed_ids = set(claimed)
        conceptual = grade_and_analyze_quiz(
            session_id=session_id(request),
            open_grades=open_grades,
            answers=req.answers,
            question_ids=req.question_ids,
            hints_used_by_q=req.hints_used_by_q,
            elapsed_sec=req.elapsed_sec,
            coding_passed_ids=[],
        )
        coding_total = len(coding_ids)
        coding_passed = len(coding_passed_ids)
        dsa_pct = round((coding_passed / coding_total) * 100, 1) if coding_total else 0.0
        concept_pct = float(conceptual["percentage"])
        overall_pct = round(dsa_pct * 0.55 + concept_pct * 0.45, 1)
        if overall_pct >= 85:
            verdict = "Strong Hire"
        elif overall_pct >= 70:
            verdict = "Hire"
        elif overall_pct >= 50:
            verdict = "Lean No Hire"
        else:
            verdict = "Needs More Prep"
        return {
            "verdict": verdict,
            "overall_score": overall_pct,
            "dsa_score": dsa_pct,
            "coding_passed": coding_passed,
            "coding_total": coding_total,
            "coding_verification": "server-tests" if live_settings.allow_server_code_exec else "self-reported",
            "conceptual_score": concept_pct,
            "hints_used": conceptual["hints_used"],
            "elapsed_sec": req.elapsed_sec,
            "weak_areas": conceptual["weak_areas"],
            "recommendations": conceptual["recommendations"],
            "review": conceptual["review"],
        }

    return application


app = create_app()
