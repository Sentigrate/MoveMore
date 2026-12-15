"""Live step detection, live metrics and the stream engine."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from distrimuse_imu_mobility.backends.native.peak_steps import detect_steps
from distrimuse_imu_mobility.config import MetricsConfig, PreprocessingConfig
from distrimuse_imu_mobility.pipeline import preprocess
from distrimuse_imu_mobility.streaming.engine import StreamEngine
from distrimuse_imu_mobility.streaming.sources import Chunk, SimulatedSource
from distrimuse_imu_mobility.testing import make_recording, still, walking

FS = 104.0
T0_US = 1_790_000_000_000_000


def _chunks(acc: np.ndarray, gap_after: int | None = None) -> list[Chunk]:
    t = T0_US + np.round(np.arange(len(acc)) * 1e6 / FS).astype(np.int64)
    if gap_after is not None:
        t[gap_after:] += 30_000_000
    out = []
    for i in range(0, len(acc), 8):
        sl = slice(i, i + 8)
        brk = gap_after is not None and i == gap_after
        out.append(Chunk(t[sl], t[sl], acc[sl], np.zeros((len(t[sl]), 3)), brk))
    return out


def _walk_signal(rng: np.random.Generator) -> np.ndarray:
    n = int(FS)
    return np.concatenate(
        [
            still(30 * n, rng, noise_g=0.004),
            walking(60 * n, FS, rng),
            still(30 * n, rng, noise_g=0.004),
        ]
    )


def test_online_steps_match_offline_counter(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(1)
    acc = _walk_signal(rng)
    eng = StreamEngine(cfg)
    for c in _chunks(acc):
        eng.process(c)
    fast = cfg.model_copy(update={"preprocessing": PreprocessingConfig(resample_hz=50.0)})
    rec, _ = preprocess(make_recording(acc, FS), fast)
    offline = int(detect_steps(rec, cfg.steps)["steps"].sum())
    assert offline == pytest.approx(1.8 * 60, rel=0.06)
    assert eng.detector.total_steps == pytest.approx(offline, rel=0.05)


def test_bout_events_fire_once_with_summary(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(2)
    eng = StreamEngine(cfg)
    q = eng.subscribe()
    for c in _chunks(_walk_signal(rng)):
        eng.process(c)
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    starts = [e for e in events if e["type"] == "bout_start"]
    ends = [e for e in events if e["type"] == "bout_end"]
    assert len(starts) == 1 and len(ends) == 1
    assert 45 <= ends[0]["duration_s"] <= 70
    assert ends[0]["cadence_spm"] == pytest.approx(108, abs=12)
    steps = [e for e in events if e["type"] == "step"]
    gaps = np.diff([e["t"] for e in steps]) / 1000
    assert np.median(gaps) == pytest.approx(1 / 1.8, abs=0.05)
    assert any(e["type"] == "state" for e in events)
    assert any(e["type"] == "samples" for e in events) or eng.snapshot()["samples"]["t"]


def test_stream_break_resets_detector_without_phantom_steps(cfg: MetricsConfig) -> None:
    rng = np.random.default_rng(3)
    acc = np.concatenate([still(20 * int(FS), rng), still(20 * int(FS), rng)])
    eng = StreamEngine(cfg)
    for c in _chunks(acc, gap_after=20 * int(FS)):
        eng.process(c)
    assert eng.detector.total_steps == 0


def test_engine_with_simulator_emits_steps_and_snapshot(cfg: MetricsConfig) -> None:
    async def run() -> list[dict[str, object]]:
        eng = StreamEngine(cfg)
        q = eng.subscribe()
        await eng.start(SimulatedSource(speed=60.0))
        await asyncio.sleep(2.5)  # ≈ 150 s of simulated time: still → walk → gestures
        snap = eng.snapshot()
        await eng.stop()
        events = []
        while not q.empty():
            events.append(q.get_nowait())
        assert snap["status"]["state"] in ("streaming", "stopped")
        return events

    events = asyncio.run(run())
    kinds = {e["type"] for e in events}
    assert {"status", "samples", "state", "step"} <= kinds


@pytest.mark.data
def test_live_pipeline_on_real_oxwalk_participant(cfg: MetricsConfig) -> None:
    """Replay a real annotated hour through the streaming engine (skipped without OxWalk)."""
    import pandas as pd

    from distrimuse_imu_mobility.io.base import DatasetMissing, dataset_path

    try:
        path = dataset_path("oxwalk") / "Wrist_100Hz" / "P01_wrist100.csv"
    except DatasetMissing:
        pytest.skip("OxWalk not available")
    true_steps = int(pd.read_csv(path, usecols=["annotation"])["annotation"].sum())

    async def run() -> int:
        from distrimuse_imu_mobility.streaming.sources import ReplaySource

        eng = StreamEngine(cfg)
        async for c in ReplaySource(path, speed=1e6).stream(lambda s, i: None):
            eng.process(c)
        return eng.detector.total_steps

    assert asyncio.run(run()) == pytest.approx(true_steps, rel=0.10)


def test_online_detector_emits_each_step_once(cfg: MetricsConfig) -> None:
    """Every peak shows up in ten overlapping 10 s windows; it is emitted once."""
    from distrimuse_imu_mobility.streaming.steps_online import OnlineStepDetector

    rng = np.random.default_rng(3)
    acc = walking(int(60 * FS), FS, rng)
    t = T0_US + np.round(np.arange(len(acc)) * 1e6 / FS).astype(np.int64)
    det = OnlineStepDetector(cfg.steps)
    steps = []
    for i in range(0, len(acc), 8):
        steps += det.push(t[i : i + 8], acc[i : i + 8])[0]
    times = np.array([s.t_us for s in steps])
    assert det.total_steps == len(times) > 0
    assert (np.diff(times) >= cfg.steps.min_peak_distance_s * 1e6).all()
    # 1.8 steps/s over 7–58 s: the first window ends at 10 s, the stable zone trails it by 2–3 s
    assert len(times) == pytest.approx(1.8 * 51, rel=0.05)
