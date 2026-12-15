# Metric definitions

Every number the engine produces, as implemented. Each parameter lives in
[`packages/mobility-index/configs/metrics.yaml`](../packages/mobility-index/configs/metrics.yaml);
its `version` is written into every daily row as `config_version`. A changed threshold changes
the meaning of earlier numbers, so it needs a version bump and a changelog line below. Why each
signal is in the index is in [design](design.md), and its evidence and validation in
[measures](measures.md).

## Input contract

| Item | Contract | Module |
|---|---|---|
| Axes | `x, y, z` acceleration in g. A median ‖a‖ outside 0.5–2 g is rejected, which catches m/s². | `distrimuse_imu_mobility.schema` |
| Time | `DatetimeIndex`, tz-naive local wall clock, because rhythm, sleep and night metrics need the resident's clock. | `distrimuse_imu_mobility.schema` |
| Rate | Any. Each contiguous segment is resampled to 50 Hz (`preprocessing.resample_hz`) with a polyphase filter. Gaps longer than 5 sample periods stay gaps. | `distrimuse_imu_mobility.preprocessing.resample` |
| Gyroscope | Not used, so the index ports to any wrist accelerometer. | |

Readers exist for NHANES, Capture-24, OxWalk, PAMAP2, WISDM, the public Movesense sets
and Movesense recordings ([datasets](datasets.md)); `time,x,y,z` CSV or parquet is the generic
input.

## Day convention

- Metrics 0–5 use calendar days in local time.
- Sleep (6) and nocturnal (7) metrics use noon-to-noon windows, attributed to the morning the
  night ends: row *d* describes the night before *d*.
- A noon-to-noon window with less than 18 h of worn data (`sleep.min_window_hours`) is skipped.

## The index components

Eight of the columns below enter the composite index (Metric 8), and these are the measures
in the paper. In the metric tables they are in **bold**. The paper scores them against a
population of adults aged 60 or older (MI-pop); the engine scores each resident against their
own baseline.

| Domain | Column | What it captures | Watch out for |
|---|---|---|---|
| volume | `mean_enmo_mg` | Average wrist movement intensity | Right-skewed and driven by vigorous minutes; calibration offsets shift it |
| volume | `steps` | Daily steps | Hand tasks add false steps; slow or assisted gait is undercounted |
| capacity | `peak30_cadence` | Stepping rate in the busiest half hour | Inherits step errors; zero-padding makes it track `steps` closely |
| continuity | `long_bout_share_60s` | Share of steps in walks of a minute or more | A pause over 10 s splits a walk; unstable on days with few walks |
| continuity | `astp` | How quickly active periods end | Arm movement while seated crosses 45 mg and counts as active |
| rhythm | `relative_amplitude` | Day–night activity contrast | Restless nights or night-time care raise L5; needs 7 valid days |
| rhythm | `interdaily_stability` | How alike the days are hour by hour | Needs 7 valid days; weekday–weekend differences lower it |
| sleep | `sleep_efficiency` | Share of the sleep window spent asleep | Lying still awake counts as sleep (Metric 6) |

## Metric 0: wear and calibration

Calibration (van Hees 2014): take 10 s windows whose per-axis SD is below 13 mg. With at least
50 such windows and every axis reaching ±0.3 g, fit a per-axis offset and scale that maps the
window means onto the unit sphere. The fit is applied only if the residual drops and ends below
10 mg; otherwise the raw data is kept and the reason recorded (`too_few_stationary_windows`,
`insufficient_sphere_coverage`, `fit_did_not_improve`).

Non-wear (van Hees 2011/2013, the GGIR rule): each clock-aligned 15 min block is judged on a
centred 60 min window. The block is non-wear when, on at least 2 axes, SD < 13 mg or range
< 50 mg, or when the window holds less than half its expected samples. Minutes without data are
never worn.

| Column | Definition |
|---|---|
| `recorded_min` | Minutes with any data |
| `wear_min`, `wear_h` | Worn minutes |
| `valid_day` | `wear_h ≥ 16` |

A resident with fewer than 3 valid days gets no index (`status = too_few_valid_days`). A very
still sleeper (SD < 13 mg for an hour) reads as non-wear, as in GGIR; check `wear_h` around the
sleep window in frail or sedated residents.

## Metric 1: volume

`ENMO = max(‖a‖ − 1 g, 0)` per sample, averaged per minute in mg, over worn minutes only.

| Column | Definition |
|---|---|
| **`mean_enmo_mg`** | Mean minute ENMO |
| `sedentary_min` | Minutes with ENMO < 45 mg |
| `light_min` | Minutes with 45 ≤ ENMO < 100 mg |
| `mvpa_min` | Minutes with ENMO ≥ 100 mg |

This is not GGIR's imputed 24 h average; use it for trends within a resident.

## Metric 2: steps and cadence

The step counter is a backend chosen by `steps.backend`. All backends return clock-aligned 10 s
windows with `walking` and `steps`, so the daily aggregation is the same.

Native counter (`backend: native`, the engine default):

1. Band-pass ‖a‖ to 0.5–3 Hz (4th-order Butterworth, zero-phase, per contiguous segment).
2. Walking gate: SD of the band-passed signal ≥ 0.08 g (`min_std_g`) and an unbiased normalised
   autocorrelation peak ≥ 0.30 (`min_regularity`) at a lag between 1/3 s and 1 s (60–180
   steps/min). Both thresholds are tuned on the OxWalk tuning split.
3. In walking windows, steps are peaks at least 0.3 s apart with prominence ≥ 0.5 × window SD.

Learned counter (`backend: learned`, the MoveMore default): an ONNX model with its card
([models](models.md)). Window counts are the model's continuous expected steps, capped at 35 per
10 s window and summed without gating. A window is walking when the walking context wins or the
expected count is at least 5. Windows with less than 90% of their samples or nonfinite values are
skipped, never counted as zero.

`backend: stepcount` runs OxWearables stepcount in its isolated environment for benchmarks
([configuration](configuration.md#optional-reference-environments)).

| Column | Definition |
|---|---|
| **`steps`** | Total steps on worn minutes |
| `peak1_cadence` | Highest steps in any single minute |
| **`peak30_cadence`** | Mean of the 30 highest minute step counts, not necessarily consecutive (Tudor-Locke); zero-padded on days with fewer than 30 stepping minutes |

## Metric 3: walking bouts

Walking windows separated by at most one window (10 s) merge; bouts shorter than 10 s are dropped.

| Column | Definition |
|---|---|
| `n_bouts` | Number of bouts |
| `median_bout_s`, `longest_bout_s` | Median and longest bout duration |
| **`long_bout_share_60s`**, `long_bout_share_300s` | Share of the day's bout steps in bouts ≥ 60 s / ≥ 300 s |
| `bout_cadence_median`, `bout_cadence_cv` | Median and coefficient of variation of the 10 s window cadences inside bouts ≥ 60 s |

## Metric 4: fragmentation

Worn minutes are active (ENMO ≥ 45 mg) or sedentary. Runs are cut at non-wear and at midnight;
the minimum bout is 1 min.

| Column | Definition |
|---|---|
| **`astp`** | 1 / mean active bout length (min⁻¹) |
| `satp` | 1 / mean sedentary bout length (min⁻¹) |
| `active_bouts` | Number of active bouts |
| `sed_bout_mean_min` | Mean sedentary bout length |
| `sed_bout_gini` | Gini coefficient of sedentary bout lengths |

ASTP is comparable only at a fixed threshold and minimum bout length.

## Metric 5: rest–activity rhythm (Van Someren 1999)

Inputs are hourly means of worn minute ENMO; an hour with less than half its minutes worn is
missing.

| Metric | Definition |
|---|---|
| **IS** (`interdaily_stability`) | `N·Σ_h(x̄_h − x̄)² / (24·Σ_i(x_i − x̄)²)` |
| IV | `N·mean((Δx)²) / Σ_i(x_i − x̄)²` over consecutive valid pairs; the textbook form when nothing is missing |
| M10 / L5 | Highest / lowest circular mean of the minute-level average 24 h profile over 10 h / 5 h, with onsets in hours |
| **RA** (`relative_amplitude`) | `(M10 − L5) / (M10 + L5)` |

Day *d* is computed over the 7 days ending on *d*, only when all 7 are valid; otherwise NaN.

## Metric 6: sleep

Computed on 5 s epochs of the z-angle of the epoch-mean vector, `atan(z/√(x²+y²))`, a
simplification of GGIR's rolling median of raw samples that agrees within about 1° on posture
changes.

Sleep period window, HDCZA (van Hees 2018), per noon-to-noon window:

1. |Δangle| between consecutive epochs, then a 5 min rolling median.
2. Threshold = clip(P10 × 15, 0.13°, 0.50°).
3. Candidate blocks longer than 30 min; gaps shorter than 60 min merge.
4. The window (SPT) is the longest block. Non-worn epochs are never candidates, so a sensor on
   the nightstand is not sleep.

Sleep inside the SPT (van Hees 2015): runs of at least 5 min without |Δangle| > 5°.

| Column | Definition |
|---|---|
| `sleep_onset`, `wake_time` | Start and end of the SPT |
| `spt_h` | SPT duration |
| `tst_h` | Total sleep time |
| **`sleep_efficiency`** | TST / SPT |
| `waso_min` | SPT − TST |
| `n_awakenings` | Wake runs ≥ 1 min inside the SPT |
| `hdcza_threshold_deg` | Threshold used |

The SPT is the sleep window, not time in bed. `sleep.backend: asleep` is reserved for the
OxWearables model and is not wired into the pipeline.

Where sleep efficiency goes wrong, mostly upward:

- The SPT starts when the wrist goes quiet, so time awake before falling asleep is largely
  excluded. Efficiency reflects broken-up sleep; clinical efficiency divides by time in bed.
- Lying still while awake (reading, TV, sedation) counts as sleep. Against PSG on SleepAccel,
  wake sensitivity was 56%, with a 5.5-point error in efficiency.
- One movement over 5° breaks a still run, so restless sleepers score lower while asleep.
- Only the longest block counts. A gap of 60 min or more (waking, device off) drops the shorter
  part, which raises efficiency. In very inactive residents a quiet afternoon can win.
- Repositioning by staff or a partner's movement reads as wake. Devices with an idle sleep mode,
  as in NHANES, suppress small movements and inflate efficiency.

## Metric 7: nocturnal

- Turn event: a 1 s epoch inside the SPT whose z-angle differs from the previous epoch by more
  than 15°, or whose ENMO exceeds 100 mg. Events within 3 s merge.
- Restless episode: at least 5 turn events within 60 s; overlapping episodes merge.

| Column | Definition |
|---|---|
| `turn_events` | Number of turn events |
| `restless_episodes` | Number of restless episodes |
| `restless_min` | Minutes in restless episodes |
| `night_enmo_mg` | Mean worn ENMO 00:00–06:00 |
| `bed_exits` | Walking bouts ≥ 30 s starting inside the SPT |

Against annotated in-bed turns in the internal v35 set, turn events catch nearly every turn but
also count arm movements that no angle or ENMO threshold separates. Read `restless_*` as movement
in bed, an upper bound on turning.

## Metric 8: composite index

For each component *c* (sign +1 when higher is better):

```
z_c(d) = sign_c · (x_c(d) − mean_c(B)) / sd_c(B),   clipped to ±3
```

| Domain | Components (sign) |
|---|---|
| volume | `mean_enmo_mg` (+), `steps` (+) |
| capacity | `peak30_cadence` (+) |
| continuity | `long_bout_share_60s` (+), `astp` (−) |
| rhythm | `relative_amplitude` (+), `interdaily_stability` (+) |
| sleep | `sleep_efficiency` (+) |

Baseline *B*:

- trailing (default): valid days in the 28 calendar days before *d*, *d* excluded; drives daily
  scores and alerts;
- anchored: valid days in the first 28 days of the recording; drives monthly trends, because a
  trailing baseline absorbs a slow decline.

Each component needs at least 7 baseline values; before that the day is `baseline_building`.
Components are averaged within their domain; domains are weighted by `domain_weights` (equal by
default) and renormalised over the domains available that day.
`index = 50 + (50/3) · z_composite`, in [0, 100]; 50 is a usual day for this resident.

| Column | Meaning |
|---|---|
| `mobility_index` | Score; NaN unless `status == scored` |
| `anchored_index` | The same against the enrolment baseline |
| `prov_*` | Provisional score: each day against all other valid days within ±28 d (at least 3). For short recordings; shown as provisional, never used for alerts or trends |
| `sub_<domain>` | Domain score on the same 0–100 scale |
| `contrib_<domain>` | Points the domain adds or removes; they sum to `index − 50` |
| `z_<component>` | Signed, clipped z per component |
| `status` | `scored`, `baseline_building`, `invalid_wear` or `too_few_valid_days` |
| `alert` | Composite z ≤ −1.5 on 3 consecutive days; provisional until set with care teams |
| `trend_flag` | −1, 0 or +1: Theil–Sen relative change ≥ 5% over 30 days of the anchored index with Kendall p ≤ 0.05, held for at least 14 consecutive days; `trend_flag_raw` is the unpersisted flag |

`explain(row)` in `distrimuse_imu_mobility.index.composite` renders the one-line summary, for
example `index 32 (−18): sleep −9.1, continuity −6.4`.

A Sensori day-embedding drift (cosine distance from the trailing baseline mean) can be reported
next to the index. It is never part of it, because it is not explainable.

## Changelog

| Version | Change |
|---|---|
| 0.1.0 | Initial definitions. |
| 0.2.0 | Step gate tuned on the OxWalk tuning split: `min_std_g` 0.025 → 0.08, `min_regularity` 0.35 → 0.30. Added `sleep.min_window_hours` (18 h) and `index.trend.min_persistence_days` (14 d), chosen on synthetic design data to limit false trend flags. |
| 0.2.1 | Provisional index (`prov_*` columns, `index.provisional_min_days`). Other numbers unchanged. The engine config is at this version. |
| 0.3.0 | MoveMore config with the learned step backend (three-class model `movemore_threeclass_v1`): continuous expected counts capped at 35 per 10 s window, incomplete windows skipped, walking = walking context or ≥ 5 expected steps. Intensity and sleep stay native. Daily rows carry `steps_backend` and `steps_model_sha256`, and MoveMore keeps one index baseline per measurement regime. |
| 0.4.0 | MoveMore config with `sentimo_p2_d3_v1_int8` (P2+D3, dynamic INT8), the registry default. Same window contract and post-processing as 0.3.0. |

The engine config stays on the native counter; `scripts/sync_resources.py` writes the MoveMore
config with the registry's `measurement_config_version` and learned backend, so the two regimes
never share a baseline.
