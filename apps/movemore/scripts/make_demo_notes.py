"""Write demo staff notes and care plans for the demo ward (rooms 101–108), to try care mode.

    uv run python scripts/make_demo_ward.py      # first, once
    uv run python scripts/make_demo_notes.py

The notes are made up to fit each room's scenario (see make_demo_ward.py) and are marked with
the author "demo". Running it again replaces them; only the ``room-*`` folders are touched.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from movemore.care_plan import suggest
from movemore.settings import AppPaths, app_config
from movemore.summaries import Workspace

# room -> notes as (days before the ward's last day, time, text, tags)
NOTES: dict[str, list[tuple[int, str, str, list[str]]]] = {
    "room-101": [(5, "15:30", "Joined the music afternoon, in good spirits.", ["visit"])],
    "room-102": [
        (
            6,
            "11:00",
            "Less keen on the walk to the garden; says her legs feel heavy.",
            ["refused_activity"],
        ),
        (2, "14:15", "Tired after lunch, napped in the chair most of the afternoon.", []),
    ],
    "room-103": [
        (4, "12:40", "Coughing, ate little at lunch.", ["low_appetite"]),
        (3, "09:10", "Temperature 37.9. GP informed, to review tomorrow.", ["suspected_infection"]),
        (1, "16:00", "Stayed in her room most of the day, drank little.", ["low_fluids"]),
    ],
    "room-104": [
        (42, "07:50", "Had a fall in the bathroom, no visible injury. GP informed.", ["fall"]),
        (20, "10:30", "Physio session: walked the corridor with the walker.", ["physio_session"]),
        (
            5,
            "10:30",
            "Physio: walking more steadily, walked to the dining room unaided.",
            ["physio_session"],
        ),
    ],
    "room-105": [
        (
            3,
            "03:20",
            "Up at 3 am, restless, wandering in the corridor.",
            ["agitation", "poor_sleep"],
        ),
        (1, "02:45", "Restless again at night; slept in the afternoon.", ["poor_sleep"]),
    ],
    "room-106": [
        (8, "09:00", "Says the band itches, took it off.", ["sensor_issue"]),
        (3, "20:10", "Band found on the bedside table, put it back on.", ["sensor_issue"]),
    ],
    "room-108": [
        (4, "09:45", "Didn't want to join the morning walk.", ["refused_activity"]),
        (
            0,
            "07:15",
            "Found on the floor next to the bed, no injury, observations normal.",
            ["fall"],
        ),
    ],
}
# rooms that get a care plan, starting from the suggestion (as a physio would)
PLANS = {
    "room-102": "Two short walks a day to the garden, with company.",
    "room-104": "Rebuild after the fall: walk to the dining room for every meal.",
    "room-108": "Walk to the lounge after breakfast and lunch; review falls risk.",
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workspace", type=Path, default=AppPaths.resolve().workspace)
    args = ap.parse_args()
    ws = Workspace(args.workspace, app_config(personal=False))
    rooms = [r for r in ws.residents() if r["id"].startswith("room-") and r.get("last_day")]
    if not rooms:
        raise SystemExit("no demo ward found: run scripts/make_demo_ward.py first")
    as_of = pd.Timestamp(max(r["last_day"] for r in rooms))
    for r in rooms:
        rid = r["id"]
        notes = [
            {
                "id": f"demo{rid[-3:]}{i}",
                "date": str((as_of - pd.Timedelta(days=ago)).date()),
                "time": time,
                "text": text,
                "author": "demo",
                "tags": tags,
                "tag_source": "you",
            }
            for i, (ago, time, text, tags) in enumerate(NOTES.get(rid, []))
        ]
        (ws.root / rid / "care_notes.json").write_text(json.dumps(notes, indent=2))
        plan_path = ws.root / rid / "care_plan.json"
        if rid in PLANS:
            s = suggest(ws, rid, as_of)
            plan = {
                k: v
                for k, v in {
                    "steps_per_day": s["steps"]["suggested"],
                    "walks_per_day": s["walks"]["suggested"],
                }.items()
                if v
            }
            plan.update(
                set_by="physio (demo)",
                set_on=str(as_of.date()),
                review_on=str((as_of + pd.Timedelta(days=14)).date()),
                note=PLANS[rid],
            )
            plan_path.write_text(json.dumps(plan, indent=2))
        else:
            plan_path.unlink(missing_ok=True)
        print(f"{rid}: {len(notes)} notes{', care plan' if rid in PLANS else ''}")


if __name__ == "__main__":
    main()
