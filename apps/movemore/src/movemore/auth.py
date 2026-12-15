"""Access control: loopback requests pass, everything else needs the access-key cookie."""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from movemore.schemas import COOKIE, LOOPBACK, PROXY_HEADERS


def proxied(request: Request) -> bool:
    return any(h in request.headers for h in PROXY_HEADERS)


def authed(request: Request, token: str) -> bool:
    host = request.client.host if request.client else ""
    if host in LOOPBACK and not proxied(request):
        return True
    return secrets.compare_digest(request.cookies.get(COOKIE, ""), token)


def install_auth(app: FastAPI, token: str) -> None:
    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path.startswith("/api/") and not authed(request, token):
            return JSONResponse({"detail": "access key needed"}, status_code=401)
        response = await call_next(request)
        if request.url.path.startswith("/mm-static/"):
            # phones cache scripts aggressively; a stale learn.js next to a new app.js breaks pages
            response.headers["Cache-Control"] = "no-cache"
        return response
