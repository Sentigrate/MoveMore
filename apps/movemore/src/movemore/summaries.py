"""The workspace as the views read it: care summaries, day and period views, trends."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd
from distrimuse_imu_mobility.index.composite import explain
from distrimuse_imu_mobility.reporting import jsonable

from movemore.care_rules import note_reasons
from movemore.columns import DAY_METRICS, INDEX_PREFIXES, PERIOD_METRICS, REFERENCE_METRICS
from movemore.storage import WorkspaceStorage
from movemore.summary_utils import (
    epoch_ms,
    json_list,
    onset_deviation,
    still_stretches,
)
from movemore.workouts import (
    INTENSITY_WEIGHT,
    NO_STEP_TYPES,
    brisk_minutes,
    window_mask,
)


class Workspace(WorkspaceStorage):
    """A workspace of residents: storage plus the summaries the views read."""

    def care_summary(self, rid: str, as_of: pd.Timestamp, window: int = 28) -> dict[str, Any]:
        """One resident's last ``window`` days as of ``as_of``, plus why they may need attention.

        Levels: ``attention`` (act today), ``watch`` (keep an eye on it) or ``ok``. The rules are
        deliberately simple and readable; they sit on top of the index's own alert and trend
        flags and are not clinical thresholds.
        """
        meta = json.loads((self.resident_dir(rid) / "meta.json").read_text())
        daily = self.daily(rid)
        idx_path = self.resident_dir(rid) / "index.parquet"
        idx = pd.read_parquet(idx_path) if idx_path.exists() else pd.DataFrame()
        if len(idx):
            idx.index = pd.DatetimeIndex(idx.index).normalize()
        dates = pd.date_range(as_of - pd.Timedelta(days=window - 1), as_of, freq="D")
        last = daily.index.max() if len(daily) else None

        def col(frame: pd.DataFrame, name: str) -> pd.Series:
            if name not in frame.columns:
                return pd.Series(np.nan, index=dates)
            return frame[name].reindex(dates)

        index = col(idx, "mobility_index")
        prov = col(idx, "prov_mobility_index")
        alert = col(idx, "alert").fillna(False).astype(bool)
        trend = col(idx, "trend_flag").fillna(0)
        valid = col(daily, "valid_day").fillna(False).astype(bool)
        steps = col(daily, "steps").where(valid)
        recent = dates[-7:]
        before = daily.loc[recent[0] - pd.Timedelta(days=28) : recent[0] - pd.Timedelta(days=1)]
        before = before[before["valid_day"].astype(bool)] if len(before) else before
        usual_steps = float(before["steps"].median()) if len(before) else None
        steps7 = float(steps[recent].mean()) if steps[recent].notna().any() else None
        onset_dev = onset_deviation(daily).reindex(recent)
        nights = int(onset_dev.notna().sum())
        regular = int((onset_dev <= 60).sum())
        shown = index.where(index.notna(), prov)
        idx7 = shown[recent].mean()
        idx_prev = shown[dates[:-7]].mean()
        days_since = int((as_of - last).days) if last is not None else None
        wear_days = int(valid[recent].sum())

        reasons: list[tuple[str, str]] = []  # (level, text)
        if days_since is None or days_since >= 2:
            reasons.append(("attention", "no data for 2 days or more: check the sensor"))
        if alert[dates[-3:]].any():
            reasons.append(("attention", "index well below their usual for several days"))
        if steps7 is not None and usual_steps and steps7 < 0.6 * usual_steps:
            pct = round(100 * (steps7 / usual_steps - 1))
            reasons.append(("attention", f"steps {pct}% vs their usual this week"))
        elif steps7 is not None and usual_steps and steps7 < 0.8 * usual_steps:
            pct = round(100 * (steps7 / usual_steps - 1))
            reasons.append(("watch", f"steps {pct}% vs their usual this week"))
        if (trend[recent] < 0).any():
            reasons.append(("watch", "a slow decline over the past month"))
        if wear_days <= 3 and (days_since is not None and days_since < 2):
            reasons.append(("watch", f"sensor worn fully on {wear_days} of 7 days"))
        if nights >= 3 and regular <= nights / 2:
            reasons.append(("watch", f"irregular bedtime on {nights - regular} of {nights} nights"))
        reasons = note_reasons(self.care_notes(rid), as_of) + reasons
        level = (
            "attention"
            if any(lv == "attention" for lv, _ in reasons)
            else "watch"
            if reasons
            else "ok"
        )

        def num(v: Any, digits: int = 1) -> Any:
            return None if v is None or not np.isfinite(v) else round(float(v), digits)

        return {
            "id": rid,
            "name": meta.get("name", rid),
            "group": meta.get("group", "Other"),
            "scenario_text": meta.get("scenario_text"),
            "last_day": str(last.date()) if last is not None else None,
            "days_since_data": days_since,
            "level": level,
            "reasons": [t for _, t in reasons],
            "index_now": num(shown.dropna().iloc[-1]) if shown.notna().any() else None,
            "index_is_estimate": bool(index.dropna().empty and shown.notna().any()),
            "index_7d": num(idx7),
            "index_change": num(idx7 - idx_prev) if np.isfinite(idx7 - idx_prev) else None,
            "steps_7d": num(steps7, 0),
            "usual_steps": num(usual_steps, 0) if usual_steps else None,
            "wear_days_7d": wear_days,
            "regular_nights": [regular, nights],
            "series": {
                "dates": [str(d.date()) for d in dates],
                "index": [num(v) for v in index],
                "estimate": [num(v) for v in prov.where(index.isna())],
                "alert": alert.tolist(),
                "steps": [num(v, 0) for v in steps],
            },
        }

    def day(self, rid: str, date: str) -> dict[str, Any]:
        day = pd.Timestamp(date).normalize()
        nxt = day + pd.Timedelta(days=1)
        daily = self.daily(rid)
        idx = pd.read_parquet(self.resident_dir(rid) / "index.parquet")
        row = daily.loc[day] if day in daily.index else None
        irow = idx.loc[day] if day in idx.index else None
        out: dict[str, Any] = {
            "date": str(day.date()),
            "available_dates": [str(d.date()) for d in daily.index],
            "valid_dates": [str(d.date()) for d in daily.index[daily["valid_day"].astype(bool)]],
        }
        out["metrics"] = (
            {k: jsonable(row.get(k)) for k in DAY_METRICS if k in row.index}
            if row is not None
            else {}
        )
        if irow is not None:
            out["index"] = {k: jsonable(v) for k, v in irow.items() if k.startswith(INDEX_PREFIXES)}
            out["index"]["explanation"] = explain(irow)
            prov = irow.filter(like="prov_").rename(lambda c: c.removeprefix("prov_"))
            if pd.notna(prov.get("mobility_index")):
                out["index"]["prov_explanation"] = explain(prov)
        minutes = self._concat(rid, "minutes.parquet")
        if len(minutes):
            m = minutes.loc[day : nxt - pd.Timedelta(minutes=1)]
            out["minutes"] = {
                "t": epoch_ms(m.index),
                "enmo": json_list(m["enmo_mg"], 1),
                "wear": m["wear"].fillna(False).astype(int).tolist(),
                "steps": json_list(m["steps"].fillna(0), 0),
            }
            hourly = (
                m["steps"]
                .resample("1h")
                .sum()
                .reindex(pd.date_range(day, periods=24, freq="h"), fill_value=0)
            )
            out["hourly_steps"] = {
                "t": epoch_ms(hourly.index),
                "steps": json_list(hourly.fillna(0), 0),
            }
        nights = self._concat(rid, "nights.parquet")
        if len(nights):
            sel = nights[(nights["wake_time"] > day) & (nights["sleep_onset"] < nxt)]
            out["sleep_windows"] = [
                {
                    "onset": epoch_ms(pd.DatetimeIndex([r.sleep_onset]))[0],
                    "wake": epoch_ms(pd.DatetimeIndex([r.wake_time]))[0],
                    "efficiency": jsonable(r.sleep_efficiency),
                    "tst_h": jsonable(r.tst_h),
                }
                for r in sel.dropna(subset=["sleep_onset"]).itertuples()
            ]
        bouts = self._concat_bouts(rid)
        if len(bouts):
            b = bouts[(bouts["start"] >= day) & (bouts["start"] < nxt)]
            out["bouts"] = [
                {
                    "start": epoch_ms(pd.DatetimeIndex([r.start]))[0],
                    "end": epoch_ms(pd.DatetimeIndex([r.end]))[0],
                    "duration_s": float(r.duration_s),
                    "steps": float(r.steps),
                    "cadence_spm": round(float(r.cadence_spm), 1),
                }
                for r in b.itertuples()
            ]
        return out

    def trends(self, rid: str) -> dict[str, Any]:
        daily = self.daily(rid)
        idx = pd.read_parquet(self.resident_dir(rid) / "index.parquet")
        cols = [
            c
            for c in [
                "steps",
                "peak30_cadence",
                "mean_enmo_mg",
                "mvpa_min",
                "astp",
                "long_bout_share_60s",
                "sleep_efficiency",
                "tst_h",
                "interdaily_stability",
                "relative_amplitude",
                "restless_min",
                "wear_h",
            ]
            if c in daily.columns
        ]
        joined = daily[[*cols, "valid_day"]].join(
            idx[[c for c in idx.columns if c.startswith(INDEX_PREFIXES)]]
        )
        valid = int(daily["valid_day"].sum())
        need = self.cfg.index.min_baseline_days
        message = None
        if valid < need + 1:
            message = (
                f"A day is scored against the {need} or more valid days before it; this person "
                f"has {valid} valid days in total. Until the baseline fills, each day is compared "
                "with this person's other valid days (provisional, dashed and lighter below)."
            )
        return {
            "t": epoch_ms(joined.index),
            "series": {c: [jsonable(v) for v in joined[c]] for c in joined.columns},
            "valid_days": valid,
            "message": message,
            "domains": sorted(self.cfg.index.domain_weights),
        }

    def steps_removed(self, rid: str, minutes: pd.DataFrame | None = None) -> pd.Series:
        """Per day: sensor steps inside logged workouts where the wrist can't see steps."""
        nostep = [w for w in self.workouts(rid) if w["type"] in NO_STEP_TYPES]
        minutes = self._concat(rid, "minutes.parquet") if minutes is None else minutes
        if not nostep or not len(minutes):
            return pd.Series(dtype=float)
        mask = window_mask(pd.DatetimeIndex(minutes.index), nostep)
        return minutes["steps"].where(mask, 0).groupby(minutes.index.normalize()).sum()

    def adjusted_daily(self, rid: str) -> pd.DataFrame:
        """The daily table with workout steps taken out (display only; the index uses ``daily``)."""
        daily = self.daily(rid).copy()
        removed = self.steps_removed(rid)
        if len(removed) and "steps" in daily.columns:
            daily["steps"] = (daily["steps"] - removed.reindex(daily.index).fillna(0)).clip(lower=0)
        return daily

    def personal_reference(self, rid: str, date: str, days: int = 28) -> dict[str, Any]:
        """Medians over the valid days in the ``days`` before ``date``: "your usual"."""
        day = pd.Timestamp(date).normalize()
        daily = self.adjusted_daily(rid)
        if not len(daily):
            return {"n_days": 0}
        prior = daily.loc[day - pd.Timedelta(days=days) : day - pd.Timedelta(days=1)]
        prior = prior[prior["valid_day"].astype(bool)]
        out: dict[str, Any] = {"n_days": len(prior)}
        for c in REFERENCE_METRICS:
            out[c] = jsonable(prior[c].median()) if c in prior.columns and len(prior) else None
        return out

    def period(self, rid: str, start: str, end: str) -> dict[str, Any]:
        """Day rows, an hourly activity matrix and summaries for ``start..end`` (inclusive).

        The summary compares against the equally long period just before ``start``.
        """
        first, last = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
        if last < first:
            raise ValueError("end before start")
        days = pd.date_range(first, last, freq="D")
        daily = self.daily(rid)
        idx_path = self.resident_dir(rid) / "index.parquet"
        idx = pd.read_parquet(idx_path) if idx_path.exists() else pd.DataFrame()
        if len(idx):
            idx.index = pd.DatetimeIndex(idx.index).normalize()
        rows = []
        for d in days:
            row: dict[str, Any] = {"date": str(d.date()), "has_data": d in daily.index}
            if d in daily.index:
                r = daily.loc[d]
                row.update({c: jsonable(r.get(c)) for c in PERIOD_METRICS if c in r.index})
            if d in idx.index:
                ir = idx.loc[d]
                row.update(
                    {
                        k: jsonable(v)
                        for k, v in ir.items()
                        if k in ("mobility_index", "prov_mobility_index", "status")
                        or k.startswith("contrib_")
                    }
                )
            rows.append(row)

        minutes = self._concat(rid, "minutes.parquet")
        nights = self._concat(rid, "nights.parquet")
        onset_dev = onset_deviation(daily)
        workouts = self.workouts(rid)
        brisk = (
            brisk_minutes(minutes, self.cfg.volume.mvpa_mg, workouts)
            if len(minutes)
            else pd.Series(dtype=float)
        )
        removed = self.steps_removed(rid, minutes)
        daily_adj = self.adjusted_daily(rid)
        for row, d in zip(rows, days, strict=True):
            today = [w for w in workouts if w["date"] == row["date"]]
            gone = float(removed.get(d, 0.0))
            row["steps_removed"] = round(gone)
            if row.get("steps") is not None:
                row["steps_sensor"] = row["steps"]
                row["steps"] = max(0.0, row["steps"] - gone)
            evening_before = str((d - pd.Timedelta(days=1)).date())
            row["after_drinks"] = any(
                w["type"] == "drinks" and w["date"] == evening_before and w["start"] >= "15:00"
                for w in workouts
            )
            sensor = jsonable(brisk.get(d)) if row["has_data"] else None
            # strength has its own WHO guideline (2+ days a week), apart from aerobic minutes
            logged = sum(
                float(w["duration_min"]) * INTENSITY_WEIGHT[w["intensity"]]
                for w in today
                if w["type"] != "strength"
            )
            row["workouts"] = today
            row["workout_min"] = round(logged)
            row["strength_sessions"] = sum(w["type"] == "strength" for w in today)
            row["brisk_sensor_min"] = sensor
            row["brisk_min"] = (
                None if sensor is None and not today else round((sensor or 0) + logged)
            )
            row["onset_dev_min"] = jsonable(onset_dev.get(d))
            if len(minutes):
                row.update(still_stretches(minutes, nights, d, self.cfg.volume.light_mg, today))
        hourly: dict[str, Any] = {"enmo": [], "steps": []}
        if len(minutes):
            m = minutes.loc[first : last + pd.Timedelta(days=1) - pd.Timedelta(minutes=1)]
            worn = m["enmo_mg"].where(m["wear"].fillna(False).astype(bool))
            grid = pd.date_range(first, periods=24 * len(days), freq="h")
            enmo_h = worn.resample("1h").mean().reindex(grid)
            nostep = [w for w in workouts if w["type"] in NO_STEP_TYPES]
            counted = m["steps"].where(~window_mask(pd.DatetimeIndex(m.index), nostep), 0)
            steps_h = counted.resample("1h").sum(min_count=1).reindex(grid)
            hourly = {
                "enmo": [json_list(enmo_h.iloc[i * 24 : i * 24 + 24], 1) for i in range(len(days))],
                "steps": [
                    json_list(steps_h.iloc[i * 24 : i * 24 + 24], 0) for i in range(len(days))
                ],
            }

        def summary(frame: pd.DataFrame) -> dict[str, Any]:
            valid = frame[frame["valid_day"].astype(bool)] if len(frame) else frame
            out: dict[str, Any] = {"days": len(frame), "valid_days": len(valid)}
            for c in REFERENCE_METRICS:
                out[c] = jsonable(valid[c].mean()) if c in valid.columns and len(valid) else None
            out["total_steps"] = (
                jsonable(frame["steps"].sum()) if "steps" in frame.columns and len(frame) else None
            )
            return out

        span = last - first + pd.Timedelta(days=1)
        return {
            "start": str(first.date()),
            "end": str(last.date()),
            "days": rows,
            "hourly": hourly,
            "summary": summary(daily_adj.loc[first:last]),
            "previous": summary(daily_adj.loc[first - span : first - pd.Timedelta(days=1)]),
            "data_range": (
                [str(daily.index.min().date()), str(daily.index.max().date())]
                if len(daily)
                else None
            ),
        }
