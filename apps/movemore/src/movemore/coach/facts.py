"""The weekly fact sheet: every number the coach may quote, with how much data stands behind it."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from movemore.summaries import Workspace

DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
#: Fewer fully worn days than this and the week's averages are not compared with anything.
MIN_VALID_DAYS = 4
#: A tag pattern needs at least this many valid days with and without the tag.
MIN_SPLIT_DAYS = 3
#: How far back a tag pattern looks (the week itself included).
PATTERN_DAYS = 56
#: Day metrics a tag pattern may compare, with their rounding.
SPLIT_METRICS: dict[str, int] = {
    "steps": 0,
    "brisk_min": 0,
    "longest_sitting_min": 0,
    "tst_h": 1,
    "sleep_efficiency_pct": 0,
    "onset_dev_min": 0,
}
#: Context activities that say something about the next night rather than the day itself.
NIGHT_TAGS = {"after_drinks"}


def monday_of(date: str) -> pd.Timestamp:
    d = pd.Timestamp(date).normalize()
    return d - pd.Timedelta(days=d.weekday())


def _r(v: Any, digits: int = 0) -> float | int | None:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return None
    out = round(float(v), digits)
    return int(out) if digits == 0 else out


def goal_status(row: dict[str, Any], goals: dict[str, float]) -> dict[str, bool | None]:
    """Daily goals a period row meets (None: not measurable). Mirrors ``dayGoals`` in app.js."""
    has = bool(row.get("has_data"))
    brisk_daily = round(goals["active_min_week"] / 7)

    def check(value: Any, ok: bool) -> bool | None:
        return None if value is None else ok

    steps, brisk = row.get("steps"), row.get("brisk_min")
    sitting, onset = row.get("longest_sitting_min"), row.get("onset_dev_min")
    return {
        "steps": check(
            steps if has else None, has and steps is not None and steps >= goals["steps"]
        ),
        "brisk": check(brisk, brisk is not None and brisk >= brisk_daily),
        "sitting": check(
            sitting if has else None, sitting is not None and sitting <= goals["max_sitting_min"]
        ),
        "bedtime": check(
            onset if has else None, onset is not None and onset <= goals["bedtime_window_min"]
        ),
    }


def _day_tags(row: dict[str, Any], diary_tags: dict[str, Any]) -> set[str]:
    """Labels for one day: diary tags, the types of logged activities, and ``after_drinks``."""
    tags = set(diary_tags.get(row["date"], {}).get("tags", []))
    tags |= {f"activity:{w['type']}" for w in row.get("workouts", [])}
    if row.get("after_drinks"):
        tags.add("after_drinks")
    return tags


def _metric(row: dict[str, Any], name: str) -> float | None:
    if name == "sleep_efficiency_pct":
        se = row.get("sleep_efficiency")
        return None if se is None else 100 * se
    v = row.get(name)
    return None if v is None else float(v)


def split_by_tag(
    rows: list[dict[str, Any]], metric: str, tag: str, diary_tags: dict[str, Any]
) -> dict[str, Any]:
    """Compare ``metric`` on valid days with and without ``tag``; small samples say so."""
    if metric not in SPLIT_METRICS:
        raise ValueError(f"unknown metric {metric}")
    digits = SPLIT_METRICS[metric]
    with_tag: list[float] = []
    without: list[float] = []
    for row in rows:
        v = _metric(row, metric)
        if not row.get("has_data") or v is None:
            continue
        # sleep metrics belong to the night before the date; day metrics need a fully worn day
        if metric not in ("tst_h", "sleep_efficiency_pct", "onset_dev_min") and not row.get(
            "valid_day"
        ):
            continue
        (with_tag if tag in _day_tags(row, diary_tags) else without).append(v)
    sufficient = len(with_tag) >= MIN_SPLIT_DAYS and len(without) >= MIN_SPLIT_DAYS
    mean_with = float(np.mean(with_tag)) if with_tag else None
    mean_without = float(np.mean(without)) if without else None
    diff = mean_with - mean_without if mean_with is not None and mean_without is not None else None
    return {
        "tag": tag,
        "metric": metric,
        "n_with": len(with_tag),
        "n_without": len(without),
        "mean_with": _r(mean_with, digits),
        "mean_without": _r(mean_without, digits),
        "difference": _r(diff, digits),
        "sufficient": sufficient,
    }


def week_facts(
    ws: Workspace,
    rid: str,
    date: str,
    goals: dict[str, float],
    diary: dict[str, str],
    weekly_diary: dict[str, str],
    diary_tags: dict[str, Any],
    today: str | None = None,
    baseline_days: int | None = None,
) -> dict[str, Any]:
    """The fact sheet for the week containing ``date`` (Monday to Sunday)."""
    start = monday_of(date)
    end = start + pd.Timedelta(days=6)
    first = end - pd.Timedelta(days=PATTERN_DAYS - 1)
    per = ws.period(rid, str(first.date()), str(end.date()))
    rows = per["days"]
    week_rows, prev_rows = rows[-7:], rows[-14:-7]
    today_ts = pd.Timestamp(today).normalize() if today else pd.Timestamp.now().normalize()

    def describe(row: dict[str, Any]) -> dict[str, Any]:
        onset = row.get("sleep_onset")
        day: dict[str, Any] = {
            "date": row["date"],
            "weekday": DOW[pd.Timestamp(row["date"]).weekday()],
            "sensor_data": bool(row.get("has_data")),
            "fully_worn": bool(row.get("valid_day")),
        }
        if row.get("has_data"):
            day.update(
                {
                    "steps": _r(row.get("steps")),
                    "brisk_min": _r(row.get("brisk_min")),
                    "longest_still_stretch_min": _r(row.get("longest_sitting_min")),
                    "sleep_h_night_before": _r(row.get("tst_h"), 1),
                    "sleep_efficiency_pct": _r(_metric(row, "sleep_efficiency_pct")),
                    "fell_asleep_at": onset[11:16] if isinstance(onset, str) else None,
                    "bedtime_off_usual_min": _r(row.get("onset_dev_min")),
                    "goals_met": goal_status(row, goals),
                }
            )
        elif row.get("brisk_min") is not None:
            day["brisk_min"] = _r(row.get("brisk_min"))  # only logged activities
        if row.get("after_drinks"):
            day["night_after_logged_drinks"] = True
        acts = [
            {
                "type": w["type"],
                **({"what": w["label"]} if w.get("label") else {}),
                "start": w["start"],
                "duration_min": _r(w["duration_min"]),
                "intensity": w["intensity"],
                **({"note": w["note"]} if w.get("note") else {}),
            }
            for w in row.get("workouts", [])
        ]
        if acts:
            day["activities"] = acts
        if diary.get(row["date"]):
            day["diary"] = diary[row["date"]]
        tags = diary_tags.get(row["date"])
        if tags:
            day["diary_tags"] = {k: tags.get(k) for k in ("tags", "mood", "energy") if tags.get(k)}
        return day

    days = [describe(row) for row in week_rows]
    weekend_before = [describe(row) for row in prev_rows[-2:]]

    def summary(sub: list[dict[str, Any]]) -> dict[str, Any]:
        valid = [r for r in sub if r.get("has_data") and r.get("valid_day")]
        nights = [r for r in sub if r.get("has_data") and r.get("tst_h") is not None]
        steps = [r["steps"] for r in valid if r.get("steps") is not None]
        return {
            "days_with_sensor_data": sum(bool(r.get("has_data")) for r in sub),
            "fully_worn_days": len(valid),
            "nights_with_sleep": len(nights),
            "avg_steps_fully_worn_days": _r(np.mean(steps)) if steps else None,
            "brisk_min_total": _r(sum(r.get("brisk_min") or 0 for r in sub)),
            "strength_sessions": int(sum(r.get("strength_sessions") or 0 for r in sub)),
            "avg_sleep_h": _r(np.mean([r["tst_h"] for r in nights]), 1) if nights else None,
        }

    this_week = summary(week_rows)
    prev_week = summary(prev_rows)
    measured = [d for d in days if d.get("goals_met")]

    def days_met(key: str) -> dict[str, int]:
        known = [d["goals_met"][key] for d in measured if d["goals_met"][key] is not None]
        return {"met": sum(bool(k) for k in known), "of": len(known)}

    index_rows = [r for r in week_rows if r.get("mobility_index") is not None]
    prov_rows = [r for r in week_rows if r.get("prov_mobility_index") is not None]
    usual = ws.personal_reference(rid, str(start.date()))

    patterns = []
    week_tags = set().union(*(_day_tags(r, diary_tags) for r in week_rows))
    for tag in sorted(t for t in week_tags if not t.startswith("activity:") or t in NIGHT_TAGS):
        metrics = ["tst_h", "sleep_efficiency_pct"] if tag in NIGHT_TAGS else ["steps", "brisk_min"]
        for metric in metrics:
            patterns.append(split_by_tag(rows, metric, tag, diary_tags))

    return {
        "week": {
            "start": str(start.date()),
            "end": str(end.date()),
            "in_progress": bool(start <= today_ts <= end),
            "today": str(today_ts.date()) if start <= today_ts <= end else None,
        },
        "goals": {
            "steps_per_day": _r(goals["steps"]),
            "brisk_min_per_week": _r(goals["active_min_week"]),
            "brisk_min_per_day_share": _r(goals["active_min_week"] / 7),
            "longest_still_stretch_max_min": _r(goals["max_sitting_min"]),
            "bedtime_window_min": _r(goals["bedtime_window_min"]),
            "strength_sessions_per_week": _r(goals["strength_per_week"]),
        },
        "data_sufficiency": {
            "fully_worn_days": this_week["fully_worn_days"],
            "needed_for_comparisons": MIN_VALID_DAYS,
            "sufficient": this_week["fully_worn_days"] >= MIN_VALID_DAYS,
            "previous_week_sufficient": prev_week["fully_worn_days"] >= MIN_VALID_DAYS,
        },
        "this_week": this_week,
        "previous_week": prev_week,
        "change_vs_previous_week": {
            k: _r(this_week[k] - prev_week[k], d)
            if this_week[k] is not None and prev_week[k] is not None
            else None
            for k, d in (
                ("avg_steps_fully_worn_days", 0),
                ("brisk_min_total", 0),
                ("avg_sleep_h", 1),
            )
        },
        "goal_days": {k: days_met(k) for k in ("steps", "brisk", "sitting", "bedtime")},
        "usual_28d": {
            "valid_days": usual.get("n_days", 0),
            "median_steps": _r(usual.get("steps")),
            "median_sleep_h": _r(usual.get("tst_h"), 1),
        },
        "mobility_index": {
            "week_mean": _r(np.mean([r["mobility_index"] for r in index_rows]))
            if index_rows
            else None,
            "first_estimate_mean": _r(np.mean([r["prov_mobility_index"] for r in prov_rows]))
            if prov_rows and not index_rows
            else None,
            "note": "50 is your usual"
            if index_rows
            else "baseline still building; first estimates are rough",
            "baseline_days_needed": baseline_days,
        },
        "days": days,
        "weekend_before_this_week": weekend_before,
        "weekly_note": weekly_diary.get(str(start.date())) or None,
        "tag_patterns_last_8_weeks": patterns,
    }
