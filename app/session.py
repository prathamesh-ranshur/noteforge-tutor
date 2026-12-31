"""Anonymous per-browser sessions and the optional app-wide access key."""

from __future__ import annotations

import re
import secrets

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from app.config import get_settings
from app.db import LOCAL_SESSION
from app.gemini import current_client
from app.security import client_ip, verify_optional_api_key

COOKIE_NAME = "nf_session"
COOKIE_MAX_AGE = 60 * 60 * 24 * 90
_VALID_ID = re.compile(r"[A-Za-z0-9_\-]{43}")
PUBLIC_PATHS = frozenset({"/", "/health"})


def session_id(request: Request) -> str:
    return request.state.session_id


class SessionMiddleware(BaseHTTPMiddleware):
    """Give each browser an unguessable id that scopes its notes, progress, and citations."""

    async def dispatch(self, request: Request, call_next) -> Response:
        settings = get_settings()
        current_client.set(client_ip(request, settings.trust_proxy_headers))

        # Checked here so that no route can be added without it.
        if request.url.path not in PUBLIC_PATHS and not request.url.path.startswith("/static/"):
            try:
                verify_optional_api_key(request, settings.app_api_key)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

        if settings.single_user_mode:
            request.state.session_id = LOCAL_SESSION
            return await call_next(request)

        supplied = request.cookies.get(COOKIE_NAME, "")
        is_new = not _VALID_ID.fullmatch(supplied)
        request.state.session_id = secrets.token_urlsafe(32) if is_new else supplied
        response = await call_next(request)
        if is_new:
            response.set_cookie(
                COOKIE_NAME,
                request.state.session_id,
                max_age=COOKIE_MAX_AGE,
                httponly=True,
                samesite="lax",
                secure=settings.is_vercel or request.url.scheme == "https",
            )
        return response
