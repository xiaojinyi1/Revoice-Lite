"""Loopback capability guard for the packaged desktop application.

The browser-facing development mode is unchanged.  Electron enables this guard
by passing a random, per-launch token to the backend.  The token is stored in
an HttpOnly cookie in Electron's isolated session, or sent by the Electron main
process in a private header while it waits for the backend to become ready.
"""
from __future__ import annotations

import secrets
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import Settings

COOKIE_NAME = "revoice_desktop_session"
TOKEN_HEADER = "x-revoice-desktop-token"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost"}


def _host_only(value: str) -> str:
    """Return a lower-case host from a Host header (IPv4/localhost only)."""
    value = value.strip().lower()
    if value.startswith("["):  # Reject bracketed IPv6: the desktop always binds IPv4.
        return ""
    return value.rsplit(":", 1)[0] if ":" in value else value


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "details": {}}},
    )


def install_desktop_security(app: FastAPI, settings: Settings) -> None:
    if not settings.desktop_mode:
        return
    token = settings.desktop_token
    if not token or len(token) < 32:
        raise RuntimeError("Desktop mode requires REVOICE_DESKTOP_TOKEN (at least 32 characters)")

    @app.middleware("http")
    async def desktop_session_guard(request: Request, call_next):
        host = _host_only(request.headers.get("host", ""))
        if host not in LOOPBACK_HOSTS:
            return _error(403, "DESKTOP_HOST_REJECTED", "This API only accepts loopback requests")

        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            request_port = request.url.port
            if (
                parsed.scheme != "http"
                or (parsed.hostname or "").lower() not in LOOPBACK_HOSTS
                or parsed.port != request_port
            ):
                return _error(403, "DESKTOP_ORIGIN_REJECTED", "Cross-origin requests are not allowed")

        presented = request.cookies.get(COOKIE_NAME) or request.headers.get(TOKEN_HEADER) or ""
        if not presented or not secrets.compare_digest(presented, token):
            return _error(401, "DESKTOP_SESSION_REQUIRED", "A valid desktop session is required")

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response
