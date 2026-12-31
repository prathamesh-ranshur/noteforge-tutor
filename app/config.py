"""Application configuration with automatic Vercel serverless detection and multimodal model routing."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except ImportError:
    pass


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_name: str = "NoteForge Tutor"
    app_env: str = os.getenv("APP_ENV", "production" if os.getenv("VERCEL") else "local")
    is_vercel: bool = bool(os.getenv("VERCEL"))
    google_api_key: str = os.getenv("GOOGLE_API_KEY", "").strip()
    gemini_fast_model: str = os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite").strip()
    gemini_vision_model: str = os.getenv("GEMINI_VISION_MODEL", "gemini-3.8-flash").strip()
    gemini_live_model: str = os.getenv("GEMINI_LIVE_MODEL", "gemini-live-duplex-1").strip()
    gemini_image_model: str = os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-2.1").strip()
    gemini_video_model: str = os.getenv("GEMINI_VIDEO_MODEL", "veo-3.1-lite").strip()
    gemini_thinking_level: str = os.getenv("GEMINI_THINKING_LEVEL", "").strip().upper()
    enable_paid_media: bool = _as_bool(os.getenv("ENABLE_PAID_MEDIA"), default=False)
    voice_backend: str = os.getenv("VOICE_BACKEND", "browser").strip().lower()
    app_api_key: str = os.getenv("APP_API_KEY", "").strip()
    db_path: Path = Path(
        os.getenv(
            "DATABASE_PATH",
            "/tmp/noteforge_tutor.db" if os.getenv("VERCEL") else str(BASE_DIR / "data" / "noteforge_tutor.db"),
        )
    )
    problems_dir: Path = BASE_DIR / "problems"
    static_dir: Path = BASE_DIR / "static"
    allow_server_code_exec: bool = _as_bool(
        os.getenv("ALLOW_SERVER_CODE_EXEC"),
        default=not bool(os.getenv("VERCEL")),
    )
    code_timeout_sec: float = float(os.getenv("CODE_TIMEOUT_SEC", "2.0"))
    code_max_output_bytes: int = int(os.getenv("CODE_MAX_OUTPUT_BYTES", "8192"))
    rate_limit_window_sec: int = int(os.getenv("RATE_LIMIT_WINDOW_SEC", "60"))
    rate_limit_max_requests: int = int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "30"))
    ai_daily_limit: int = int(os.getenv("AI_DAILY_LIMIT", "300"))
    ai_daily_limit_per_client: int = int(os.getenv("AI_DAILY_LIMIT_PER_CLIENT", "60"))
    trust_proxy_headers: bool = _as_bool(os.getenv("TRUST_PROXY_HEADERS"), default=bool(os.getenv("VERCEL")))
    single_user_mode: bool = _as_bool(os.getenv("SINGLE_USER_MODE"), default=False)

    @property
    def llm_mode(self) -> str:
        return f"gemini:{self.gemini_fast_model}" if self.google_api_key else "offline-deterministic"


def get_settings() -> Settings:
    """Read current environment variables dynamically (friendly for tests and Vercel)."""
    is_vercel = bool(os.getenv("VERCEL"))
    return Settings(
        app_env=os.getenv("APP_ENV", "production" if is_vercel else "local"),
        is_vercel=is_vercel,
        google_api_key=os.getenv("GOOGLE_API_KEY", "").strip(),
        gemini_fast_model=os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite").strip(),
        gemini_vision_model=os.getenv("GEMINI_VISION_MODEL", "gemini-3.8-flash").strip(),
        gemini_live_model=os.getenv("GEMINI_LIVE_MODEL", "gemini-live-duplex-1").strip(),
        gemini_image_model=os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-2.1").strip(),
        gemini_video_model=os.getenv("GEMINI_VIDEO_MODEL", "veo-3.1-lite").strip(),
        gemini_thinking_level=os.getenv("GEMINI_THINKING_LEVEL", "").strip().upper(),
        enable_paid_media=_as_bool(os.getenv("ENABLE_PAID_MEDIA"), default=False),
        voice_backend=os.getenv("VOICE_BACKEND", "browser").strip().lower(),
        app_api_key=os.getenv("APP_API_KEY", "").strip(),
        db_path=Path(
            os.getenv(
                "DATABASE_PATH",
                "/tmp/noteforge_tutor.db" if is_vercel else str(BASE_DIR / "data" / "noteforge_tutor.db"),
            )
        ),
        allow_server_code_exec=_as_bool(
            os.getenv("ALLOW_SERVER_CODE_EXEC"),
            default=not is_vercel,
        ),
        code_timeout_sec=float(os.getenv("CODE_TIMEOUT_SEC", "2.0")),
        code_max_output_bytes=int(os.getenv("CODE_MAX_OUTPUT_BYTES", "8192")),
        rate_limit_window_sec=int(os.getenv("RATE_LIMIT_WINDOW_SEC", "60")),
        rate_limit_max_requests=int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "30")),
        ai_daily_limit=int(os.getenv("AI_DAILY_LIMIT", "300")),
        ai_daily_limit_per_client=int(os.getenv("AI_DAILY_LIMIT_PER_CLIENT", "60")),
        trust_proxy_headers=_as_bool(os.getenv("TRUST_PROXY_HEADERS"), default=is_vercel),
        single_user_mode=_as_bool(os.getenv("SINGLE_USER_MODE"), default=False),
    )
