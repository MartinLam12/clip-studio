"""Local API security (docs/SPEC.md "Security and rights").

Localhost is not enough: any web page can make the browser send requests to
127.0.0.1, and a DNS-rebinding page can even make them same-origin. So every
request passes, in this order:

1. **Host**: ``Host`` (and ``X-Forwarded-Host``, set by the Next proxy to the
   browser's Host) must name a loopback host: ``127.0.0.1``, ``localhost`` or
   ``[::1]``, with an optional numeric port. 400 ``bad_host``.
2. **Origin**: if the browser sent ``Origin``, it must be one of the allowed
   web origins (exact match; no wildcard). 403 ``bad_origin``. No CORS headers
   are ever sent, so cross-origin pages cannot read responses or send
   preflighted requests. A request the browser marks ``Sec-Fetch-Site:
   cross-site`` (e.g. a cross-site ``<img>``, which sends no Origin) is
   refused too. WebSocket connections are closed (there are no such routes).
3. **CSRF** (POST, PUT, PATCH, DELETE): header ``X-CSRF-Token`` must equal
   HMAC(secret, session id) for the session id in the ``clipstudio_session``
   cookie. ``GET /session`` sets that cookie (HttpOnly, SameSite=Strict) and
   returns the token. The secret is random per process, so a restarted API
   rejects old tokens (403 ``csrf_invalid``); the web client then fetches a
   new one. 403 ``csrf_missing`` / ``csrf_invalid``.
4. **JSON only**: a mutation with a body must be ``application/json``.
   415 ``json_only``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from collections.abc import Iterable

from starlette.datastructures import Headers
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Receive, Scope, Send

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_ORIGINS = ("http://127.0.0.1:3000", "http://localhost:3000")
ORIGINS_ENV = "CLIPSTUDIO_ALLOWED_ORIGINS"
CSRF_HEADER = "x-csrf-token"
SESSION_COOKIE = "clipstudio_session"
MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_ORIGIN_RE = re.compile(r"^https?://[^/?#\s*]+$")
_PORT_RE = re.compile(r"^[0-9]{1,5}$")


def host_is_loopback(value: str | None) -> bool:
    """``127.0.0.1``, ``localhost`` or ``[::1]``, each with an optional numeric port."""
    if not value:
        return False
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return False
        host, rest = value[1:end], value[end + 1:]
        if host != "::1":
            return False
    else:
        host, sep, port = value.partition(":")
        rest = sep + port
        if host not in LOOPBACK_HOSTS - {"::1"}:
            return False
    if rest == "":
        return True
    return rest.startswith(":") and bool(_PORT_RE.match(rest[1:]))


def allowed_origins(configured: Iterable[str] | None = None) -> frozenset[str]:
    """Explicit origins, else ``$CLIPSTUDIO_ALLOWED_ORIGINS`` (comma-separated), else the web app's."""
    if configured is None:
        env = os.environ.get(ORIGINS_ENV, "")
        configured = [o for o in (p.strip() for p in env.split(",")) if o] or DEFAULT_ORIGINS
    out = set()
    for origin in configured:
        origin = origin.strip().rstrip("/")
        if not _ORIGIN_RE.match(origin):
            raise ValueError(f"allowed origin {origin!r} must be scheme://host[:port] (no wildcards)")
        out.add(origin)
    return frozenset(out)


class Csrf:
    """Per-session tokens: HMAC(secret, session id); the secret lives only in this process."""

    def __init__(self, secret: bytes | None = None) -> None:
        self._secret = secret or secrets.token_bytes(32)

    def new_session(self) -> str:
        return secrets.token_urlsafe(32)

    def token(self, session_id: str) -> str:
        return hmac.new(self._secret, session_id.encode(), hashlib.sha256).hexdigest()

    def valid(self, session_id: str | None, token: str | None) -> bool:
        if not session_id or not token:
            return False
        return hmac.compare_digest(self.token(session_id), token)


def session_id_from(headers: Headers) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    return cookie_parser(raw).get(SESSION_COOKIE) or None


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _has_body(headers: Headers) -> bool:
    length = headers.get("content-length")
    if headers.get("transfer-encoding"):
        return True
    return length is not None and length.strip() not in ("", "0")


class SecurityMiddleware:
    """Pure ASGI, so streamed and file responses pass through untouched."""

    def __init__(self, app: ASGIApp, *, csrf: Csrf, origins: frozenset[str]) -> None:
        self.app, self.csrf, self.origins = app, csrf, origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            # No WebSocket routes exist; refuse them rather than skip the checks.
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":  # lifespan
            await self.app(scope, receive, send)
            return
        rejection = self.check(scope)
        if rejection is not None:
            status, code, message = rejection
            await _send_error(send, status, code, message)
            return
        await self.app(scope, receive, send)

    def check(self, scope: Scope) -> tuple[int, str, str] | None:
        headers = Headers(scope=scope)
        if len(headers.getlist("host")) != 1 or not host_is_loopback(headers.get("host")):
            return 400, "bad_host", "the Host header must be 127.0.0.1, localhost or [::1]"
        for fwd in headers.getlist("x-forwarded-host"):
            if not all(host_is_loopback(h) for h in fwd.split(",")):
                return 400, "bad_host", "the forwarded Host must be 127.0.0.1, localhost or [::1]"
        origins = headers.getlist("origin")
        if origins and (len(origins) != 1 or origins[0].rstrip("/") not in self.origins):
            return 403, "bad_origin", "requests from this origin are not allowed"
        # A cross-site <img>/<video> or no-cors fetch sends no Origin; the
        # browser still labels it, so refuse it even for reads (e.g. frames
        # run ffmpeg).
        if any(v.strip().lower() == "cross-site" for v in headers.getlist("sec-fetch-site")):
            return 403, "bad_origin", "cross-site requests are not allowed"
        if scope["method"].upper() in MUTATING:
            token = headers.get(CSRF_HEADER)
            if not token:
                return 403, "csrf_missing", "missing CSRF token; reload the page and try again"
            if not self.csrf.valid(session_id_from(headers), token):
                return 403, "csrf_invalid", "invalid or expired CSRF token; reload the page and try again"
            ctype = headers.get("content-type")
            if ctype is not None and ctype.strip() == "":
                ctype = None
            if (ctype is not None and _media_type(ctype) != "application/json") or \
                    (ctype is None and _has_body(headers)):
                return 415, "json_only", "request bodies must be application/json"
        return None


async def _send_error(send: Send, status: int, code: str, message: str) -> None:
    body = json.dumps({"code": code, "message": message, "retryable": False}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
    ]})
    await send({"type": "http.response.body", "body": body})
