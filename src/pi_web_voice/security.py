"""Non-loopback bind guard and zero-buffering token auth middleware for SSE."""

from __future__ import annotations

import hmac
import logging
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs

from local_speech_server.paths import is_loopback_host

logger = logging.getLogger(__name__)

_AUTH_COOKIE_NAME = "wk_auth_token"


def validate_bind_security(
    host: str,
    *,
    allow_remote: bool = False,
    auth_token: str | None = None,
) -> str | None:
    """Validate non-loopback binding policy; return a warning string or raise ValueError."""
    if is_loopback_host(host):
        return None
    if not allow_remote:
        raise ValueError(
            f"Refusing to bind to non-loopback address {host!r} without explicit opt-in. "
            "Pass --allow-remote (or PI_WEB_VOICE_ALLOW_REMOTE=1) and set --auth-token "
            "to protect remote access."
        )
    if not (auth_token and auth_token.strip()):
        warning = (
            f"WARNING: Binding to non-loopback host {host!r} without --auth-token; "
            "anyone who can reach this port can control this voice gateway."
        )
        logger.warning(warning)
        return warning
    return None


class TokenAuthMiddleware:
    """Pure ASGI bearer/query/cookie token guard (zero-buffering for SSE streams)."""

    def __init__(self, app: Any, *, expected_token: str) -> None:
        self.app = app
        self._expected_token = expected_token

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or ""
        if path in ("/healthz", "/readyz"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v.decode("latin-1") for k, v in scope.get("headers") or ()}
        auth_header = headers.get(b"authorization", "")
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""

        query_bytes = scope.get("query_string") or b""
        query_params = parse_qs(query_bytes.decode("latin-1"), keep_blank_values=False)
        query_token = (query_params.get("token", [""])[0] or "").strip()

        cookie_token = ""
        raw_cookie = headers.get(b"cookie", "")
        if raw_cookie:
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
                morsel = jar.get(_AUTH_COOKIE_NAME)
                if morsel is not None:
                    cookie_token = morsel.value.strip()
            except Exception:
                cookie_token = ""

        provided = bearer or query_token or cookie_token
        if not provided or not hmac.compare_digest(provided, self._expected_token):
            from starlette.responses import JSONResponse

            resp = JSONResponse(
                {
                    "detail": (
                        "Authentication required (pass Authorization: Bearer <token> or ?token=...)"
                    )
                },
                status_code=401,
            )
            await resp(scope, receive, send)
            return

        set_cookie_from_query = bool(
            query_token and hmac.compare_digest(query_token, self._expected_token)
        )
        if not set_cookie_from_query:
            await self.app(scope, receive, send)
            return

        cookie_header = (
            f"{_AUTH_COOKIE_NAME}={self._expected_token}; Path=/; HttpOnly; SameSite=Lax"
        ).encode("latin-1")

        async def _send_with_cookie(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                resp_headers = list(message.get("headers") or ())
                resp_headers.append((b"set-cookie", cookie_header))
                message = {**message, "headers": resp_headers}
            await send(message)

        await self.app(scope, receive, _send_with_cookie)
