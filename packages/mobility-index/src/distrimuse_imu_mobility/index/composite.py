"""Metric 8: the composite Mobility Index, normalised against each resident's own baseline.

For every resident-day and every component ``c`` in ``index.components``:

    z_c(d)  = sign_c · (x_c(d) − mean_c(baseline)) / std_c(baseline),  clipped to ±z_clip

where the baseline is the resident's **valid days in the trailing ``baseline_days`` before d**
(d itself excluded, so a bad day cannot normalise itself away). A component needs
``min_baseline_days`` baseline values; until then the index is not scored ("cold start").

Components are averaged within their domain, domains are combined with ``domain_weights``
(renormalised over the domains available that day), and the result is mapped linearly:

    index = 50 + 50 · z_composite / z_clip     ∈ [0, 100], 50 = "a typical day for this resident"

The mapping is linear on purpose: the deviation from 50 decomposes *exactly* into per-domain
contributions (``contrib_<domain>`` columns), which is what makes "down 18, driven by sleep
efficiency and fragmentation" a statement the system can make without a post-hoc explainer.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import IndexConfig

BaselineMode = Literal["trailing", "anchored", "provisional"]


def personal_zscores(
    daily: pd.DataFrame, cfg: IndexConfig, mode: BaselineMode = "trailing"
) -> pd.DataFrame:
    """Signed, clipped z-score per component against the resident's own baseline.

    ``daily`` is one resident's daily table indexed by date with a boolean ``valid_day`` column.

    * ``trailing`` — baseline = valid days in the ``baseline_days`` before each day. Answers
      "is today unusual?" and drives daily alerts. A slow decline is gradually absorbed into it.
    * ``anchored`` — baseline = the first ``baseline_days`` calendar days of the recording. Answers
      "how far has this resident moved since enrolment?" and is what monthly trends run on.
    * ``provisional`` — baseline = all *other* valid days within ± ``baseline_days`` (leave one
      day out), needing ``provisional_min_days``. For short recordings (e.g. one week) where the
      trailing baseline never fills; it uses later days too, so it is labelled provisional and
      never drives alerts or trends.
    """
    valid = daily["valid_day"].astype(bool)
    full_idx = pd.date_range(daily.index.min(), daily.index.max(), freq="D")
    out = pd.DataFrame(index=full_idx)
    for name, spec in cfg.components.items():
        if name == "duration_proximity" and "tst_h" in daily:
            # One reference median per evaluation day, applied to all its baseline nights.
            duration = daily["tst_h"].where(valid).astype(float).reindex(full_idx)
            scores = pd.Series(np.nan, index=full_idx)
            for i, current in enumerate(duration.to_numpy()):
                if not np.isfinite(current):
                    continue
                span = cfg.baseline_days
                minimum = cfg.min_baseline_days
                if mode == "anchored":
                    baseline = duration.iloc[:span]
                elif mode == "provisional":
                    minimum = cfg.provisional_min_days
                    baseline = duration.iloc[max(0, i - span) : i + span + 1].drop(full_idx[i])
                else:
                    baseline = duration.iloc[max(0, i - span) : i]
                if baseline.count() < minimum:
                    continue
                center = baseline.median()
                distances = (baseline - center).abs()
                if distances.std() > 0:
                    scores.iloc[i] = (distances.mean() - abs(current - center)) / distances.std()
            out[f"z_{name}"] = scores.clip(-cfg.z_clip, cfg.z_clip)
            continue
        if name not in daily.columns:
            out[f"z_{name}"] = np.nan
            continue
        x = daily[name].where(valid).astype(float).reindex(full_idx)
        if mode == "trailing":
            window = x.shift(1).rolling(cfg.baseline_days, min_periods=cfg.min_baseline_days)
            mu, sd = window.mean(), window.std()
        elif mode == "provisional":
            mu = pd.Series(np.nan, index=full_idx)
            sd = pd.Series(np.nan, index=full_idx)
            span = pd.Timedelta(days=cfg.baseline_days)
            for day in full_idx:
                others = x[(x.index != day) & (abs(x.index - day) <= span)].dropna()
                if len(others) >= cfg.provisional_min_days:
                    mu[day], sd[day] = others.mean(), others.std()
        else:
            anchor = x.iloc[: cfg.baseline_days].dropna()
            enough = len(anchor) >= cfg.min_baseline_days
            mu = pd.Series(anchor.mean() if enough else np.nan, index=full_idx)
            sd = pd.Series(anchor.std() if enough else np.nan, index=full_idx)
        z = (x - mu) / sd.where(sd > 0)
        out[f"z_{name}"] = (spec.sign * z).clip(-cfg.z_clip, cfg.z_clip)
    return out.reindex(daily.index)


def mobility_index(
    daily: pd.DataFrame, cfg: IndexConfig, mode: BaselineMode = "trailing"
) -> pd.DataFrame:
    """Index (0–100), per-domain sub-scores and exact per-domain contributions per day."""
    z = personal_zscores(daily, cfg, mode)
    domains = sorted(cfg.domain_weights)
    sub = pd.DataFrame(index=z.index)
    for dom in domains:
        members = [f"z_{n}" for n, s in cfg.components.items() if s.domain == dom]
        sub[dom] = z[members].mean(axis=1, skipna=True) if members else np.nan

    weights = pd.Series(cfg.domain_weights)[domains]
    avail = sub.notna()
    w = avail.mul(weights, axis=1)
    w_sum = w.sum(axis=1)
    norm_w = w.div(w_sum.where(w_sum > 0), axis=0)
    z_comp = (sub.fillna(0.0) * norm_w).sum(axis=1).where(w_sum > 0)

    scale = 50.0 / cfg.z_clip
    out = pd.DataFrame(index=z.index)
    out["mobility_index"] = 50.0 + scale * z_comp
    out["n_domains"] = avail.sum(axis=1)
    for dom in domains:
        out[f"sub_{dom}"] = 50.0 + scale * sub[dom]
        out[f"contrib_{dom}"] = scale * sub[dom].fillna(0.0) * norm_w[dom]
    out = pd.concat([out, z], axis=1)
    not_scored = ~daily["valid_day"].astype(bool) | out["mobility_index"].isna()
    out["status"] = np.where(
        ~daily["valid_day"].astype(bool),
        "invalid_wear",
        np.where(not_scored, "baseline_building", "scored"),
    )
    out.loc[not_scored, "mobility_index"] = np.nan
    out.index.name = "date"
    return out


def top_drivers(index_row: pd.Series, n: int = 2) -> list[tuple[str, float]]:
    """The ``n`` domains that moved the index most on this day, as (domain, points) pairs."""
    contrib = {
        k.removeprefix("contrib_"): float(v)
        for k, v in index_row.items()
        if str(k).startswith("contrib_") and pd.notna(v)
    }
    return sorted(contrib.items(), key=lambda kv: abs(kv[1]), reverse=True)[:n]


def explain(index_row: pd.Series, n: int = 2) -> str:
    """Nurse-facing one-liner, e.g. ``"index 32 (−18): sleep −9.1, continuity −6.4"``."""
    if pd.isna(index_row.get("mobility_index")):
        return f"not scored ({index_row.get('status', 'unknown')})"
    delta = index_row["mobility_index"] - 50.0
    drivers = ", ".join(f"{d} {v:+.1f}" for d, v in top_drivers(index_row, n))
    return f"index {index_row['mobility_index']:.0f} ({delta:+.0f} vs usual): {drivers}"
