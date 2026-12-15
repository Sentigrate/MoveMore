"""imm-movemore: the MoveMore personal and care app.

    uv run imm-movemore                       # http://127.0.0.1:8766
    uv run imm-movemore --host 0.0.0.0        # also reachable from a phone on the same Wi-Fi

Requests from other devices need the access key printed at start-up (stored in the workspace).
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import secrets
import socket
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles

from movemore.auth import install_auth
from movemore.coach.llm import (
    ClaudeLLM,
    CoachLLM,
)
from movemore.context import AppContext
from movemore.jobs import ImportJobs
from movemore.routes import care, coach, diary, pages, personal, sensor, workouts
from movemore.sensor import Runner
from movemore.settings import STATIC as STATIC_ROOT
from movemore.settings import AppPaths, app_config
from movemore.summaries import Workspace


def create_movemore_app(
    ws: Workspace,
    token: str,
    person: str | None = None,
    recordings: Path | None = None,
    sensor_runner: Runner | None = None,
    serial: str | None = None,
    coach_llm: CoachLLM | None = None,
) -> FastAPI:
    jobs = ImportJobs(ws)
    ctx = AppContext(
        ws,
        token,
        person,
        AppPaths.resolve(recordings=recordings).recordings,
        jobs,
        coach_llm or ClaudeLLM(usage_log=ws.root / "coach_usage.jsonl"),
        custom_llm=coach_llm is not None,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        sensors.shutdown()
        jobs.shutdown()

    app = FastAPI(title="MoveMore", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.workspace, app.state.jobs = ws, jobs
    app.mount("/mm-static", StaticFiles(directory=STATIC_ROOT / "movemore"), name="mm-static")
    install_auth(app, token)
    for feature in (pages, personal, care, diary, coach, workouts):
        router = APIRouter()
        feature.register(router, ctx)
        app.include_router(router)
    router = APIRouter()
    sensors = sensor.register(router, ctx, sensor_runner, serial)
    app.include_router(router)
    return app


def _lan_ip() -> str | None:
    """The address other devices on this network reach us at (no packet is sent)."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # TEST-NET address: only picks the outgoing interface
        ip = s.getsockname()[0]
        return str(ip) if not ip.startswith("127.") else None
    return None


def _token(ws: Workspace, given: str | None) -> str:
    path = ws.root / "movemore_token"
    if given:
        return given
    if path.exists():
        return path.read_text().strip()
    tok = secrets.token_urlsafe(16)
    path.write_text(tok)
    path.chmod(0o600)
    return tok


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to reach it from your phone")
    p.add_argument("--port", type=int, default=8766, help="port to serve on")
    p.add_argument("--person", default=None, help="person id to show (default: last chosen)")
    p.add_argument("--token", default=None, help="access key (default: workspace/movemore_token)")
    p.add_argument(
        "--config",
        default=None,
        help="metrics YAML used for imports (default: the bundled MoveMore config)",
    )
    p.add_argument("--serial", default=None, help="Movesense serial for the sensor page")
    p.add_argument("--workspace", type=Path, help="workspace directory (or IMM_WORKSPACE)")
    p.add_argument("--recordings", type=Path, help="recording directory (or IMM_RECORDINGS)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    paths = AppPaths.resolve(args.workspace, args.recordings)
    ws = Workspace.default(app_config(args.config), paths.workspace)
    token = _token(ws, args.token)
    print(f"\n  MoveMore on this computer:  http://127.0.0.1:{args.port}/")
    if args.host not in ("127.0.0.1", "localhost"):
        ip = _lan_ip()
        if ip:
            url = f"http://{ip}:{args.port}/?key={token}"
            print(f"  On your phone (same Wi-Fi): {url}\n")
            with contextlib.suppress(ImportError):
                import qrcode

                qr = qrcode.QRCode(border=1)
                qr.add_data(url)
                qr.print_ascii(invert=True)
            print("  Then use Share → Add to Home Screen.\n")
    uvicorn.run(
        create_movemore_app(
            ws, token, args.person, recordings=paths.recordings, serial=args.serial
        ),
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
