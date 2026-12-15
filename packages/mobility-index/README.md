# Mobility index engine

`distrimuse-imu-mobility-index` turns wrist accelerometer recordings into daily mobility metrics
(wear, volume, steps, bouts, fragmentation, rhythm, sleep, nocturnal unrest) and a personal-baseline
mobility index. It needs NumPy, SciPy and pandas only; models and Bluetooth are optional extras.

## Install

From the workspace root, `make setup` installs the engine with MoveMore, and `make research-setup`
installs everything. Extras:

| Extra | Adds | For |
|---|---|---|
| `learned` | onnxruntime | The learned ONNX step and context backend |
| `device` | bleak | Movesense streaming, recording and logging over Bluetooth LE |

## Commands

| Command | Does |
|---|---|
| `imm-compute` | Daily metrics for a dataset or one recording (`imm-compute file <path> --out daily.parquet`) |
| `imm-index` | Personal index from a daily table, with `--explain` for the one-line summary |
| `imm-download` | Fetches a public dataset into the data root |
| `imm-devices` | Lists nearby Movesense sensors |
| `imm-record` | Records a Movesense over Bluetooth for hours or days |
| `imm-logger` | Starts, stops and syncs on-sensor logging on a Movesense Flash |

Every command has `--help`. Movesense use is in [movesense](../../docs/movesense.md).

## Python API

```python
from distrimuse_imu_mobility import compute_index, compute_recording, load_any, load_config
from distrimuse_imu_mobility.index.composite import explain

cfg = load_config()  # engine config; pass a path for another YAML
rec = load_any("recordings/week1", subject="p01")  # folder, zip, CSV or parquet → AccelRecording
result = compute_recording(rec, cfg)  # RecordingResult: minutes, step windows, bouts, nights
index = compute_index(result.daily, cfg)  # one row per day: mobility_index, sub-scores, status
print(explain(index.iloc[-1]))
```

`__all__` also exports `AccelRecording` (the input type), `MetricsConfig` and `RecordingResult`.

`distrimuse_imu_mobility.testing` builds synthetic recordings with known metric values
(`make_recording`, `still`, `walking`, `postures`, `synthetic_days`, `minute_frame`) for tests
that need no data on disk.

## Documentation

- [Architecture](../../docs/architecture.md): package boundaries and data flow
- [Metrics](../../docs/metrics.md): definitions, versions, changelog
- [Design](../../docs/design.md): why these signals
- [Datasets](../../docs/datasets.md) and [configuration](../../docs/configuration.md)
- [Models](../../docs/models.md): the learned backend's contract
