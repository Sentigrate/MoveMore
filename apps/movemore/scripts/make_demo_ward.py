"""Build a demo care ward for MoveMore's care-team view from real NHANES wrist recordings.

    uv run python scripts/make_demo_ward.py            # ~15 min the first time (NHANES is cached)
    uv run python scripts/make_demo_ward.py --days 84 --end 2026-10-17

Each resident is one real NHANES participant (2011–14, wrist, 80 Hz) run through the full
pipeline. Their real days (minute ENMO, steps, walks, sleep) are resampled into a 12-week
history and a care scenario is laid on top: a slow decline, a sudden drop, recovery, irregular
sleep, a sensor that isn't worn, or nothing at all. The index, alerts and trends are then
computed exactly as for a real person. Demo data only: the residents are labelled by room.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
from distrimuse_imu_mobility.metrics.steps import steps_per_minute

from movemore.settings import app_config
from movemore.summaries import Workspace

GROUP = "Demo ward"

# room, NHANES participant, scenario, description shown to the care team
WARD = [
    ("Room 101", 63336, "stable", "Stable: no change over the 12 weeks."),
    ("Room 102", 63434, "slow_decline", "Slow decline: 30% less activity over the last 5 weeks."),
    ("Room 103", 69511, "sudden_drop", "Sudden drop in the last 5 days (e.g. an infection)."),
    ("Room 104", 64977, "recovery", "Recovery: low after a fall, back to usual over 6 weeks."),
    ("Room 105", 63761, "irregular_sleep", "Bedtimes became irregular in the last 3 weeks."),
    ("Room 106", 64732, "not_worn", "Sensor mostly not worn in the last 9 days."),
    ("Room 107", 63336, "stable", "Stable: no change over the 12 weeks."),
    ("Room 108", 81840, "slow_decline", "Slow decline: 30% less activity over the last 5 weeks."),
]

# daily columns that move with activity (sign +1) or against it (-1), and how strongly
SCALED = {
    "mean_enmo_mg": (1, 1.0),
    "steps": (1, 1.0),
    "light_min": (1, 1.0),
    "mvpa_min": (1, 1.0),
    "peak1_cadence": (1, 0.4),
    "peak30_cadence": (1, 0.4),
    "n_bouts": (1, 1.0),
    "long_bout_share_60s": (1, 0.8),
    "long_bout_share_300s": (1, 0.8),
    "relative_amplitude": (1, 0.5),
    "interdaily_stability": (1, 0.3),
    "sleep_efficiency": (1, 0.3),
    "astp": (-1, 0.8),
}


def source_tables(seqn: int, cache: Path) -> dict[str, pd.DataFrame]:
    """Daily, minute (ENMO, wear, steps) and bout tables for one NHANES participant (cached)."""
    paths = {k: cache / f"{seqn}_{k}.parquet" for k in ("daily", "minutes", "bouts")}
    if not all(p.exists() for p in paths.values()):
        from distrimuse_imu_mobility.io.nhanes import (
            FS_NHANES,
            nhanes_archives,
            read_nhanes_archive,
        )
        from distrimuse_imu_mobility.pipeline import compute_recording
        from distrimuse_imu_mobility.schema import AccelRecording

        path = next(p for p in nhanes_archives() if p.name.startswith(f"{seqn}."))
        rec = AccelRecording(read_nhanes_archive(path), FS_NHANES, f"nhanes-{seqn}", "nhanes")
        print(f"  computing NHANES {seqn} ({rec.duration_s / 86400:.1f} days)", flush=True)
        res = compute_recording(rec, app_config(personal=False))
        minutes = res.minutes[["enmo_mg", "wear"]].copy()
        minutes["steps"] = steps_per_minute(res.step_windows).reindex(minutes.index).fillna(0)
        cache.mkdir(parents=True, exist_ok=True)
        res.daily.drop(columns=["subject_id"]).to_parquet(paths["daily"])
        minutes.to_parquet(paths["minutes"])
        res.bouts.to_parquet(paths["bouts"])
    return {k: pd.read_parquet(p) for k, p in paths.items()}


def factor_curve(scenario: str, n: int) -> np.ndarray:
    """Activity multiplier per day (1 = the person's real level)."""
    t = np.arange(n)
    f = np.ones(n)
    if scenario == "slow_decline":
        f = 1 - 0.30 * np.clip((t - (n - 35)) / 35, 0, 1)
    elif scenario == "sudden_drop":
        f[n - 5 :] = 0.45
    elif scenario == "recovery":
        low_from, low_to = n - 60, n - 45
        f[low_from:low_to] = 0.5
        f[low_to:] = 0.5 + 0.5 * np.clip((t[low_to:] - low_to) / 42, 0, 1)
    return f


def build(
    src: dict[str, pd.DataFrame], scenario: str, end: pd.Timestamp, n: int, rng: np.random.Generator
) -> dict[str, pd.DataFrame]:
    daily, minutes, bouts = src["daily"], src["minutes"], src["bouts"]
    daily.index = pd.DatetimeIndex(daily.index).normalize()
    pool = [d for d in daily.index[daily["valid_day"].astype(bool)]]
    if len(pool) < 3:
        raise RuntimeError("too few valid days to resample")
    dates = pd.date_range(end - pd.Timedelta(days=n - 1), end, freq="D")
    f = factor_curve(scenario, n)
    one = pd.Timedelta(days=1)
    rows, mins, bts = [], [], []
    last = None
    for i, day in enumerate(dates):
        choices = [d for d in pool if d != last] or pool
        srcday = choices[rng.integers(len(choices))]
        last = srcday
        shift = day - srcday
        row = daily.loc[srcday].copy()
        for col, (sign, strength) in SCALED.items():
            if col in row.index and pd.notna(row[col]):
                k = f[i] ** strength
                row[col] = row[col] * (k if sign > 0 else 1 / k)
        if "sedentary_min" in row.index and pd.notna(row["sedentary_min"]):
            moved = daily.loc[srcday, ["light_min", "mvpa_min"]].sum()
            row["sedentary_min"] += moved - row[["light_min", "mvpa_min"]].sum()
        for col in ("sleep_onset", "wake_time"):
            if pd.notna(row.get(col)):
                row[col] = pd.Timestamp(row[col]) + shift
        m = minutes.loc[srcday : srcday + one - pd.Timedelta(minutes=1)].copy()
        m.index = m.index + shift
        m["enmo_mg"] = m["enmo_mg"] * f[i]
        m["steps"] = (m["steps"] * f[i]).round()
        b = bouts[(bouts["start"] >= srcday) & (bouts["start"] < srcday + one)].copy()
        b = b.iloc[: round(len(b) * f[i])]
        b[["start", "end"]] = b[["start", "end"]] + shift

        if scenario == "irregular_sleep" and i >= n - 21 and pd.notna(row.get("sleep_onset")):
            jitter = pd.Timedelta(hours=float(rng.choice([-1, 1]) * rng.uniform(1.2, 3.0)))
            row["sleep_onset"] = row["sleep_onset"] + jitter
            row["wake_time"] = row["wake_time"] + jitter * 0.6
            row["sleep_efficiency"] = row["sleep_efficiency"] * 0.88
            row["tst_h"] = row["tst_h"] * 0.9
        if scenario == "not_worn" and i >= n - 9 and rng.random() < 0.75:
            worn = (m.index.hour >= 9) & (m.index.hour < 18)
            m.loc[~worn, "wear"] = False
            m.loc[~worn, "steps"] = 0
            share = worn.mean()
            row["wear_h"], row["valid_day"] = 9.0, False
            for col in ("steps", "light_min", "mvpa_min"):
                row[col] = row[col] * share
            row["sleep_onset"] = row["wake_time"] = pd.NaT
            row["tst_h"] = row["sleep_efficiency"] = np.nan
        row.name = day
        rows.append(row)
        mins.append(m)
        bts.append(b)

    out_daily = pd.DataFrame(rows)
    out_daily.index.name = "date"
    for col in ("sleep_onset", "wake_time"):
        out_daily[col] = pd.to_datetime(out_daily[col])
    nights = out_daily[["sleep_onset", "wake_time", "spt_h", "tst_h", "sleep_efficiency"]].dropna(
        subset=["sleep_onset"]
    )
    return {
        "daily": out_daily,
        "minutes": pd.concat(mins).sort_index(),
        "nights": nights,
        "bouts": pd.concat(bts, ignore_index=True),
    }


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--days", type=int, default=84)
    p.add_argument("--end", default=None, help="last day (default: yesterday)")
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args(argv)
    end = (
        pd.Timestamp(args.end)
        if args.end
        else pd.Timestamp.now().normalize() - pd.Timedelta(days=1)
    )
    ws = Workspace.default(app_config(personal=False))
    cache = ws.root / ".demo-cache"
    for meta in ws.root.glob("*/meta.json"):  # replace an earlier demo ward
        if json.loads(meta.read_text()).get("group") == GROUP:
            import shutil

            shutil.rmtree(meta.parent)
    rng = np.random.default_rng(args.seed)
    report: Callable[[str], None] = print
    for room, seqn, scenario, text in WARD:
        tables = build(source_tables(seqn, cache), scenario, end, args.days, rng)
        rid = ws.import_tables(
            room,
            tables,
            note=f"Simulated from NHANES participant {seqn}. {text}",
            meta_extra={
                "group": GROUP,
                "scenario": scenario,
                "scenario_text": text,
                "source": f"NHANES {seqn}",
            },
        )
        idx = pd.read_parquet(ws.root / rid / "index.parquet")
        recent = idx.iloc[-7:]
        report(
            f"{room} ({scenario:15s}) last-7d index {recent['mobility_index'].mean():5.1f}  "
            f"alerts {int(recent['alert'].sum())}  trend {int(recent['trend_flag'].min())}"
        )


if __name__ == "__main__":
    main()
