"""The app shell and its web manifest."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from movemore.auth import authed
from movemore.context import AppContext
from movemore.schemas import COOKIE
from movemore.settings import STATIC as STATIC_ROOT

STATIC = STATIC_ROOT / "movemore"


def register(router: APIRouter, ctx: AppContext) -> None:
    token = ctx.token

    @router.get("/")
    def index(request: Request, key: str | None = None) -> Response:
        if key is not None:
            resp = RedirectResponse("/", status_code=303)
            if secrets.compare_digest(key, token):
                resp.set_cookie(
                    COOKIE,
                    token,
                    max_age=400 * 86400,
                    httponly=True,
                    samesite="strict",
                    secure=request.headers.get("x-forwarded-proto") == "https",
                )
            return resp
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @router.get("/manifest.webmanifest")
    def manifest(request: Request) -> JSONResponse:
        # The home-screen app gets its own cookie jar on iOS, so its start URL carries the key.
        start = f"/?key={token}" if authed(request, token) else "/"
        return JSONResponse(
            {
                "name": "MoveMore by Sentigrate",
                "short_name": "MoveMore",
                "start_url": start,
                "scope": "/",
                "display": "standalone",
                "background_color": "#081148",
                "theme_color": "#081148",
                "icons": [
                    {"src": "/mm-static/icon-192.png?v=2", "sizes": "192x192", "type": "image/png"},
                    {"src": "/mm-static/icon-512.png?v=2", "sizes": "512x512", "type": "image/png"},
                ],
            },
            media_type="application/manifest+json",
        )
