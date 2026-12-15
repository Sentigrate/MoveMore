"""Write the research dashboard as one self-contained, read-only HTML file.

    uv run --no-sync python apps/movemore/scripts/export_dashboard.py
    uv run --no-sync python apps/movemore/scripts/export_dashboard.py --people room-101

Runs the dashboard's own API in-process, stores every response its People, Ward, Day, Trends and
NHANES profile pages ask for (gzip-compressed inside the page) and inlines its HTML, CSS,
JavaScript and uPlot. The file opens without a server and shows the same screens; Live, Upload,
the NHANES library and deleting are left out. It holds everything in the workspace for the
chosen people, including personal recordings, so it is written under ``.local/`` and is not
meant for git.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import re
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from movemore.nhanes_profiles import DEFAULT_STUDY
from movemore.server import create_app
from movemore.settings import STATIC, app_config
from movemore.summaries import Workspace

DEFAULT_OUT = Path(".local/exports/mobility_dashboard.html")
NHANES_SEQN = re.compile(r"(?:^|-)nhanes-(\d+)(?:-|$)")

SHIM = Path(__file__).resolve().parent / "dashboard_offline_shim.html"


def collect(client: TestClient, people: list[str] | None) -> dict:
    responses: dict[str, object] = {}
    latest_day: dict[str, str] = {}
    residents = client.get("/api/residents").json()
    if people:
        residents["residents"] = [r for r in residents["residents"] if r["id"] in people]
        missing = set(people) - {r["id"] for r in residents["residents"]}
        if missing:
            raise SystemExit(f"not in the workspace: {', '.join(sorted(missing))}")
    responses["/api/residents"] = residents
    for r in residents["residents"]:
        rid = r["id"]
        trends = f"/api/residents/{rid}/trends"
        responses[trends] = client.get(trends).json()
        first = client.get(f"/api/residents/{rid}/day/1900-01-01").json()
        for date in first["available_dates"]:
            key = f"/api/residents/{rid}/day/{date}"
            responses[key] = client.get(key).json()
        pool = first["valid_dates"] or first["available_dates"]
        if pool:
            latest_day[rid] = f"/api/residents/{rid}/day/{pool[-1]}"
        if m := NHANES_SEQN.search(rid):
            profile = client.get(f"/api/nhanes/profile/{m[1]}")
            if profile.status_code == 200:
                responses[f"/api/nhanes/profile/{m[1]}"] = profile.json()
        print(f"  {r['name']}: {len(first['available_dates'])} days")
    # the ward overview, for everyone and per group, limited to the chosen people
    keep = {r["id"] for r in residents["residents"]}
    ward = client.get("/api/ward", params={"group": "All"}).json()
    for group in ward["groups"]:
        page = client.get("/api/ward", params={"group": group}).json()
        page["residents"] = [r for r in page["residents"] if r["id"] in keep]
        responses[f"/api/ward?group={quote(group, safe='')}"] = page
        if group == client.get("/api/ward").json()["group"]:
            responses["/api/ward"] = page
    return {"responses": responses, "latest_day": latest_day}


def page(data: dict) -> str:
    blob = base64.b64encode(
        gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 9, mtime=0)
    ).decode()
    html = (STATIC / "index.html").read_text()
    css = (STATIC / "style.css").read_text()
    uplot_css = (STATIC / "vendor" / "uPlot.min.css").read_text()
    uplot_js = (STATIC / "vendor" / "uPlot.iife.min.js").read_text()
    app_js = (STATIC / "app.js").read_text().replace('"#/live"', '"#/people"')
    replacements = {
        '<link rel="stylesheet" href="/static/vendor/uPlot.min.css">': (
            f"<style>{uplot_css}</style>"
        ),
        '<link rel="stylesheet" href="/static/style.css">': f"<style>{css}</style>",
        '<script src="/static/vendor/uPlot.iife.min.js"></script>': (
            f'<script type="text/plain" id="offline-data">{blob}</script>\n'
            f"{SHIM.read_text()}\n"
            f"<script>{uplot_js}</script>"
        ),
        '<script src="/static/app.js"></script>': f"<script>{app_js}</script>",
    }
    for old, new in replacements.items():
        if old not in html:
            raise SystemExit(f"index.html changed; cannot find {old!r}")
        html = html.replace(old, new)
    title = "<title>Mobility Index</title>"
    return html.replace(title, "<title>Mobility Index (read-only)</title>")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workspace", type=Path, help="workspace (default: as imm-dashboard)")
    parser.add_argument("--people", nargs="*", help="resident ids to include (default: everyone)")
    parser.add_argument("--nhanes-study", type=Path, default=DEFAULT_STUDY)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    cfg = app_config(personal=False)
    ws = Workspace.default(cfg, args.workspace)
    with TestClient(create_app(ws, nhanes_study=args.nhanes_study)) as client:
        data = collect(client, args.people)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page(data))
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
