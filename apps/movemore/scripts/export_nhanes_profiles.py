"""Write the dashboard's NHANES list and population profiles as one self-contained HTML file.

    uv run --no-sync python apps/movemore/scripts/export_nhanes_profiles.py
    uv run --no-sync python apps/movemore/scripts/export_nhanes_profiles.py --out <file.html>

Reads the person-level table of the NHANES extension run (as ``imm-dashboard`` does) and writes
every included participant's profile into the page, so it opens without a server. The output
holds person-level NHANES values (no mortality); it is written under ``.local/`` by default and is
not meant for the repository.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from movemore.nhanes_profiles import DEFAULT_STUDY, StudyProfiles
from movemore.settings import app_config

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "nhanes_profiles_template.html"
DEFAULT_OUT = Path(".local/exports/nhanes_profiles.html")


def build(profiles: StudyProfiles) -> dict:
    """Compact page data: labels once, one entry per comparison group, one row per person."""
    first = None
    groups: dict[str, dict] = {}
    people = []
    for seqn in profiles.table().index:
        p = profiles.profile(int(seqn))
        if p is None:
            continue
        first = first or p
        key = f"{p['band']}|{'F' if p['female'] else 'M'}"
        if key not in groups:
            groups[key] = {
                "n": p["n_band"],
                "mi_pop_median": p["mi_pop_band_median"],
                "histogram": p["mi_pop_histogram"],
                "components": [c["band_median"] for c in p["components"]],
                "health": [h["band_median"] for h in p["health"]],
            }
        people.append(
            [
                p["seqn"],
                key,
                p["age"],
                p["bmi"],
                p["valid_days"],
                p["mi_pop"],
                p["mi_pop_better_than_band"],
                p["mi_pop_better_than_all"],
                p["walking_difficulty"],
                p["hospital_stay"],
                p["frail"],
                [c["value"] for c in p["components"]],
                [c["better_than_band"] for c in p["components"]],
                [h["value"] for h in p["health"]],
                [h["better_than_band"] for h in p["health"]],
            ]
        )
    if first is None:
        raise SystemExit(f"no profiles in {profiles.path}")
    return {
        "n_all": first["n_all"],
        "components": [
            {"id": c["id"], "label": c["label"], "unit": c["unit"], "domain": c["domain"]}
            for c in first["components"]
        ],
        "health": [
            {"id": h["id"], "label": h["label"], "unit": h["unit"]} for h in first["health"]
        ],
        "groups": groups,
        "people": people,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--study", type=Path, default=DEFAULT_STUDY, help="person_level.csv")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    profiles = StudyProfiles(args.study, app_config(personal=False).index)
    if profiles.table().empty:
        raise SystemExit(f"{args.study} not found or empty; run imu-fm nhanes-extension analyse")
    data = json.dumps(build(profiles), separators=(",", ":"), allow_nan=False)
    page = TEMPLATE.read_text().replace("/*DATA*/null", data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page)
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
