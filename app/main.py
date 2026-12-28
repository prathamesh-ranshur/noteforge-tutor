"""NoteForge Tutor — FastAPI Backend (Vercel Serverless, Gemini Live, Multimodal & Local Ready)."""

from __future__ import annotations

import json
import random
from typing import Any, AsyncGenerator, Literal

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.chat_web import chat_with_tutor, fetch_and_explain_url
from app.chroma_gfg import ChromaGFGStore
from app.code_runner import load_problems, run_code_sandboxed, to_problem_summary
from app.config import get_settings
from app.db import NoteForgeDB
from app.gfg_bank import GFG_PROBLEMS
from app.ingest import DEFAULT_STARTER_NOTES, parse_notes_to_concepts
from app.llm_brain import explain_simply
from app.media_live import (
    explain_uploaded_image,
    generate_concept_image,
    generate_concept_video,
    mint_live_ephemeral_token,
)
from app.quiz_bank import register_dynamic_questions
from app.quiz_bank.engine import (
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
    verify_optional_api_key,
)
from app.visual_agent import build_visual_guide
from app.voice import transcribe_audio_local


class ChatTurn(BaseModel):
    role: Literal["user", "model"] = "user"
    text: str = Field(..., min_length=1, max_length=2000)


class ChatAskRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list)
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
    question_ids: list[str]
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
    coding_problem_ids: list[str] = Field(default_factory=list)
    coding_passed_ids: list[str] = Field(default_factory=list)
    question_ids: list[str] = Field(default_factory=list)
    answers: dict[str, Any] = Field(default_factory=dict)
    hints_used_by_q: dict[str, int] = Field(default_factory=dict)
    elapsed_sec: int = Field(default=0, ge=0)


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
    existing_concepts = db.list_concepts()
    if existing_concepts:
        chroma_store.index_note_chunks(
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
    application.add_middleware(SecurityHeadersMiddleware)
    application.state.db = db
    application.state.problems = problems_map
    application.state.chroma_gfg = chroma_store
    application.state.rate_limiter = rate_limiter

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
    async def get_concepts() -> list[ConceptCard]:
        return application.state.db.list_concepts()

    @application.get("/notes/mastery", response_model=list[MasteryRecord])
    async def get_mastery() -> list[MasteryRecord]:
        return application.state.db.list_mastery()

    @application.post("/notes/forge", response_model=NotesForgeResponse)
    async def forge_notes(req: NotesForgeRequest, request: Request) -> NotesForgeResponse:
        verify_optional_api_key(request, get_settings().app_api_key)
        check_prompt_injection(req.content)
        concepts = parse_notes_to_concepts(req.content, req.title)
        if not concepts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Could not extract concepts. Paste at least one paragraph or Markdown section.",
            )
        synced = application.state.db.upsert_concepts(concepts)
        application.state.chroma_gfg.index_note_chunks(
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
    async def quiz_generate(req: QuizGenerateRequest) -> QuizGenerateResponse:
        concepts = application.state.db.list_concepts()
        if not concepts:
            concepts = parse_notes_to_concepts(DEFAULT_STARTER_NOTES, "AI Engineering Starter Pack")
            application.state.db.upsert_concepts(concepts)

        effective: Literal["easy", "medium"] = (
            req.current_adaptive_level if req.difficulty == "adaptive" else req.difficulty
        )
        missed_ids = application.state.db.get_missed_concept_ids() if req.retry_missed else None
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
    async def quiz_answer(req: QuizAnswerRequest) -> QuizAnswerResponse:
        is_correct = req.selected_index == req.correct_index
        next_diff, new_corr, new_miss, event = adjust_adaptive_difficulty(
            current_difficulty=req.difficulty,
            is_correct=is_correct,
            consecutive_correct=req.consecutive_correct,
            consecutive_misses=req.consecutive_misses,
            mode=req.mode,
        )
        mastery = application.state.db.record_quiz_result(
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
    async def list_solved_problems() -> dict:
        solved_ids = application.state.db.get_solved_problem_ids()
        return {
            "solved_ids": solved_ids,
            "solved_count": len(solved_ids),
            "total_count": len(application.state.problems),
        }

    @application.post("/problems/solved")
    async def mark_problem_solved(req: MarkSolvedRequest) -> dict:
        if req.problem_id not in application.state.problems:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
        application.state.db.record_code_attempt(
            problem_id=req.problem_id,
            mode=req.mode,
            passed=req.passed_count,
            total=req.total_count,
            all_passed=True,
        )
        solved_ids = application.state.db.get_solved_problem_ids()
        return {
            "solved_ids": solved_ids,
            "solved_count": len(solved_ids),
            "total_count": len(application.state.problems),
        }

    @application.post("/code/review")
    async def code_review(req: CodeReviewRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"review:{client_ip(request)}")
        check_prompt_injection(req.test_diff)
        problem = application.state.problems.get(req.problem_id)
        if not problem:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
        review_prompt = (
            "Review my Python solution for this coding problem. "
            "Cover: (1) correctness bugs or missed edge cases, (2) time & space Big-O complexity, "
            "and (3) one concrete optimization hint. Keep it concise and encouraging.\n\n"
            f"Problem: {problem['title']} ({problem['difficulty']})\n"
            f"Description: {problem['description']}\n"
            f"My code:\n```python\n{req.code}\n```\n"
            f"Latest test output:\n{req.test_diff or 'No tests run yet.'}"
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
        application.state.rate_limiter.check(f"code:{client_ip(request)}")

        problem = application.state.problems.get(req.problem_id)
        if not problem:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

        if not live_settings.allow_server_code_exec:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Server-side code execution is disabled on public hosting. Use in-browser Pyodide WASM mode.",
            )

        result = run_code_sandboxed(
            problem=problem,
            code=req.code,
            mode=req.mode,
            timeout_sec=live_settings.code_timeout_sec,
            max_output_bytes=live_settings.code_max_output_bytes,
        )
        application.state.db.record_code_attempt(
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
        application.state.rate_limiter.check(f"brain:{client_ip(request)}")
        check_prompt_injection(f"{req.topic}\n{req.context}\n{req.question}")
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
        application.state.rate_limiter.check(f"brain:{client_ip(request)}")
        check_prompt_injection(f"{req.topic}\n{req.context}\n{req.question}")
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
        application.state.rate_limiter.check(f"vision:{client_ip(request)}")
        check_prompt_injection(prompt)
        image_bytes = await file.read()
        if not image_bytes or len(image_bytes) > 6 * 1024 * 1024:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image must be under 6 MB.")
        mime = file.content_type or "image/png"
        result = await explain_uploaded_image(image_bytes, mime, prompt, live_settings)
        if result.get("source") == "gemini" and result.get("plain_explanation"):
            safe_name = (file.filename or "upload").replace(" ", "_")[:40]
            application.state.chroma_gfg.index_note_chunks(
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
        application.state.rate_limiter.check(f"live:{client_ip(request)}")
        check_prompt_injection(req.topic)
        return await mint_live_ephemeral_token(live_settings, req.topic)

    @application.post("/media/image")
    async def media_image(req: MediaPromptRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"media:{client_ip(request)}")
        check_prompt_injection(req.prompt)
        return await generate_concept_image(req.prompt, live_settings)

    @application.post("/media/video")
    async def media_video(req: MediaPromptRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"media:{client_ip(request)}")
        check_prompt_injection(req.prompt)
        return await generate_concept_video(req.prompt, live_settings)

    @application.post("/visual/guide", response_model=VisualGuideResponse)
    async def visual_guide(req: VisualGuideRequest, request: Request) -> VisualGuideResponse:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"visual:{client_ip(request)}")
        check_prompt_injection(f"{req.topic}\n{req.context}")
        return await build_visual_guide(req.topic, req.context, req.diagram_type, live_settings)

    @application.post("/voice/transcribe", response_model=VoiceTranscribeResponse)
    async def voice_transcribe(file: UploadFile = File(...)) -> VoiceTranscribeResponse:
        live_settings = get_settings()
        if live_settings.voice_backend != "faster-whisper":
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail="Server transcription is disabled. Browser Web Speech API is active (zero-cost Vercel mode).",
            )
        audio_bytes = await file.read()
        try:
            raw, cleaned = transcribe_audio_local(audio_bytes)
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
        application.state.rate_limiter.check(f"chat:{client_ip(request)}")
        check_prompt_injection(req.message)
        citations = application.state.chroma_gfg.search_notes(req.message, limit=3)
        history_dicts = [{"role": t.role, "text": redact_secrets(t.text)} for t in req.history]
        return await chat_with_tutor(
            redact_secrets(req.message),
            history_dicts,
            redact_secrets(req.active_context),
            live_settings,
            citations=citations,
        )

    @application.post("/notes/forge-url")
    async def forge_from_url(req: ForgeUrlRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"url:{client_ip(request)}")
        check_prompt_injection(req.question)
        web_data = await fetch_and_explain_url(req.url, live_settings, req.question)
        concepts = parse_notes_to_concepts(web_data["extracted_text"], web_data["title"])
        synced = application.state.db.upsert_concepts(concepts) if concepts else 0
        if concepts:
            application.state.chroma_gfg.index_note_chunks(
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
    async def clear_notes() -> dict:
        application.state.db.clear_concepts()
        application.state.chroma_gfg.clear_notes()
        return {"status": "cleared"}

    @application.get("/quiz/bank/meta")
    async def quiz_bank_meta() -> dict:
        return get_bank_metadata()

    @application.post("/quiz/bank/web-sync")
    async def quiz_bank_web_sync(req: WebQuizSyncRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"websync:{client_ip(request)}")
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
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Real-time web question sync failed: {exc}",
            ) from exc

    async def _silent_background_web_sync(topic_key: str, target_diff: str, batch_size: int = 6) -> None:
        live_settings = get_settings()
        if not live_settings.google_api_key:
            return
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
                batch_size=batch_size,
            )
        except Exception:
            pass

    @application.post("/quiz/bank/generate")
    async def quiz_bank_generate(req: BankQuizRequest, background_tasks: BackgroundTasks) -> dict:
        result = generate_bank_quiz(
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
                db=application.state.db,
                settings=live_settings,
            )
            result = generate_bank_quiz(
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
                6,
            )
        return result

    @application.post("/quiz/bank/code-check")
    async def quiz_bank_code_check(req: BankCodeCheckRequest, request: Request) -> dict:
        live_settings = get_settings()
        verify_optional_api_key(request, live_settings.app_api_key)
        application.state.rate_limiter.check(f"code:{client_ip(request)}")
        if not live_settings.allow_server_code_exec:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Server-side code execution is disabled on public hosting. Submit your solution for model-answer review or run locally.",
            )
        return run_bank_coding_question(
            question_id=req.question_id,
            code=req.code,
            timeout_sec=live_settings.code_timeout_sec,
            max_output_bytes=live_settings.code_max_output_bytes,
        )

    @application.post("/quiz/bank/submit")
    async def quiz_bank_submit(req: BankQuizSubmitRequest, background_tasks: BackgroundTasks) -> dict:
        report = grade_and_analyze_quiz(
            answers=req.answers,
            question_ids=req.question_ids,
            hints_used_by_q=req.hints_used_by_q,
            elapsed_sec=req.elapsed_sec,
            coding_passed_ids=req.coding_passed_ids,
        )
        topic_updates: dict[str, dict] = {}
        for item in report.get("review", []):
            t_id = item.get("topic")
            if t_id:
                topic_updates[t_id] = application.state.db.record_topic_performance(
                    t_id, bool(item.get("is_correct"))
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
            background_tasks.add_task(_silent_background_web_sync, weakest, "adaptive", 6)
        return report

    @application.post("/mock-interview/start")
    async def mock_interview_start() -> dict:
        """Assemble a timed 45-min mock interview: 1 Easy + 1 Medium GfG coding + 5 conceptual/scenario questions."""
        gfg_easy = [p for p in GFG_PROBLEMS if p["difficulty"] == "easy"]
        gfg_med = [p for p in GFG_PROBLEMS if p["difficulty"] == "medium"]
        picked_easy = random.choice(gfg_easy)
        picked_med = random.choice(gfg_med)
        bank_res = generate_bank_quiz(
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
    async def mock_interview_submit(req: MockInterviewSubmitRequest) -> dict:
        """Return a hiring-style rubric combining DSA coding pass rate and conceptual/scenario depth."""
        conceptual = grade_and_analyze_quiz(
            answers=req.answers,
            question_ids=req.question_ids,
            hints_used_by_q=req.hints_used_by_q,
            elapsed_sec=req.elapsed_sec,
            coding_passed_ids=[],
        )
        coding_total = len(req.coding_problem_ids)
        coding_passed = len(set(req.coding_passed_ids).intersection(req.coding_problem_ids))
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
            "conceptual_score": concept_pct,
            "hints_used": conceptual["hints_used"],
            "elapsed_sec": req.elapsed_sec,
            "weak_areas": conceptual["weak_areas"],
            "recommendations": conceptual["recommendations"],
            "review": conceptual["review"],
        }

    return application


app = create_app()
