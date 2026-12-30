"""HTTP + zero-buffer SSE reverse proxy and HTML extension injector for ``pi-web``."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from pi_web_voice.bootstrap_page import render_bootstrap_html

_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)

_INJECTION_SNIPPET = (
    '\n<link rel="stylesheet" href="/wk/assets/wilhelm-extension.css" />'
    '\n<script src="/wk/assets/wilhelm-extension.js" defer></script>\n'
)

_BODY_CLOSE_RE = re.compile(rb"</body>", re.IGNORECASE)


def inject_extension_assets(html_bytes: bytes) -> bytes:
    """Insert Wilhelm's CSS/JS tags before ``</body>`` (idempotent)."""
    if b"/wk/assets/wilhelm-extension.js" in html_bytes:
        return html_bytes
    snippet = _INJECTION_SNIPPET.encode("utf-8")
    matches = list(_BODY_CLOSE_RE.finditer(html_bytes))
    if matches:
        pos = matches[-1].start()
        return html_bytes[:pos] + snippet + html_bytes[pos:]
    return html_bytes + snippet


def should_inject_html(path: str, content_type: str) -> bool:
    """Return True when ``path`` is a Pi Web document response that should load the extension."""
    if "text/html" not in content_type.lower():
        return False
    clean = "/" + path.lstrip("/")
    if clean.startswith("/api/") or clean.startswith("/html-preview/"):
        return False
    return True


def rewrite_upstream_headers(request: Request, upstream_url: str) -> dict[str, str]:
    """Align ``Host``/``Origin``/``Referer`` with upstream authority to satisfy CSRF checks."""
    parsed = urlsplit(upstream_url)
    upstream_authority = parsed.netloc
    upstream_origin = f"{parsed.scheme}://{upstream_authority}"
    headers: dict[str, str] = {}
    for key, value in request.headers.items():
        lower = key.lower()
        if lower in _HOP_BY_HOP_HEADERS or lower in ("host", "content-length", "accept-encoding"):
            continue
        if lower == "origin":
            headers[key] = upstream_origin
            continue
        if lower == "referer":
            try:
                ref = urlsplit(value)
                ref_path = ref.path or "/"
                if ref.query:
                    ref_path += f"?{ref.query}"
                headers[key] = f"{upstream_origin}{ref_path}"
            except ValueError:
                headers[key] = upstream_origin + "/"
            continue
        headers[key] = value
    headers["Host"] = upstream_authority
    # Avoid compressed HTML so injection never has to decode br/gzip.
    headers["Accept-Encoding"] = "identity"
    return headers


def rewrite_redirect_location(location: str, upstream_url: str) -> str:
    """Keep upstream-pointing redirects on the gateway origin instead of leaking upstream port."""
    upstream_origin = urlsplit(upstream_url)
    target = urlsplit(location)
    if (
        target.scheme == upstream_origin.scheme
        and target.netloc == upstream_origin.netloc
        and target.netloc
    ):
        relative = target.path or "/"
        if target.query:
            relative += f"?{target.query}"
        if target.fragment:
            relative += f"#{target.fragment}"
        return relative
    return location


def apply_response_headers(
    response: Response,
    upstream_headers: httpx.Headers,
    *,
    upstream_url: str,
    drop_length: bool = False,
) -> None:
    """Copy upstream headers onto ``response``, preserving duplicate ``Set-Cookie`` headers."""
    for key, value in upstream_headers.multi_items():
        lower = key.lower()
        if lower in _HOP_BY_HOP_HEADERS or lower == "content-type":
            continue
        if drop_length and lower in ("content-length", "content-encoding"):
            continue
        if lower == "location":
            value = rewrite_redirect_location(value, upstream_url)
        if lower == "set-cookie":
            response.headers.append(key, value)
        else:
            response.headers[key] = value


class PiWebProxy:
    """Reverse-proxies requests and SSE streams to ``pi-web`` with HTML extension injection."""

    def __init__(
        self,
        bridge: Any,
        *,
        bootstrap_title: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._bridge = bridge
        self._bootstrap_title = bootstrap_title
        self._owns_client = http_client is None
        self._client = http_client

    def get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=False,
                timeout=httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0),
            )
        return self._client

    _get_client = get_client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def handle(self, request: Request) -> Response:
        upstream_base = self._bridge.upstream_url
        path = request.url.path
        accept = (request.headers.get("accept") or "").lower()
        is_browser_doc = request.method == "GET" and (
            path in ("/", "/index.html") or ("text/html" in accept and not path.startswith("/api/"))
        )

        if not upstream_base:
            if is_browser_doc:
                return HTMLResponse(
                    render_bootstrap_html(title=self._bootstrap_title), status_code=200
                )
            snap = self._bridge.snapshot()
            return JSONResponse(
                {"error": snap.message, "bridge": snap.to_dict()},
                status_code=503,
            )

        target_url = f"{upstream_base}{path}"
        if request.url.query:
            target_url += f"?{request.url.query}"

        client = self._get_client()
        fwd_headers = rewrite_upstream_headers(request, upstream_base)
        body = await request.body()

        try:
            upstream_req = client.build_request(
                request.method,
                target_url,
                headers=fwd_headers,
                content=body if body else None,
            )
            upstream_resp = await client.send(upstream_req, stream=True)
        except httpx.HTTPError as exc:
            note_err = getattr(self._bridge, "note_upstream_error", None)
            if callable(note_err):
                note_err(str(exc))
            if is_browser_doc:
                return HTMLResponse(
                    render_bootstrap_html(title=self._bootstrap_title), status_code=200
                )
            return JSONResponse(
                {
                    "error": f"Pi Web upstream unavailable ({exc})",
                    "bridge": self._bridge.snapshot().to_dict(),
                },
                status_code=502,
            )

        content_type = upstream_resp.headers.get("content-type", "")
        if "text/event-stream" in content_type.lower():

            async def _stream_sse():
                try:
                    async for chunk in upstream_resp.aiter_bytes():
                        if chunk:
                            yield chunk
                except httpx.HTTPError:
                    pass
                finally:
                    await upstream_resp.aclose()

            stream_resp = StreamingResponse(
                _stream_sse(),
                status_code=upstream_resp.status_code,
                media_type="text/event-stream",
            )
            apply_response_headers(
                stream_resp,
                upstream_resp.headers,
                upstream_url=upstream_base,
                drop_length=True,
            )
            return stream_resp

        try:
            raw_body = await upstream_resp.aread()
        finally:
            await upstream_resp.aclose()

        if should_inject_html(path, content_type):
            raw_body = inject_extension_assets(raw_body)

        resp = Response(
            content=raw_body,
            status_code=upstream_resp.status_code,
            media_type=content_type or None,
        )
        apply_response_headers(
            resp,
            upstream_resp.headers,
            upstream_url=upstream_base,
            drop_length=True,
        )
        return resp
