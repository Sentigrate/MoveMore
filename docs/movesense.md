# Movesense: streaming, recording, logging

The engine talks to the sensor directly over Bluetooth LE with the Movesense GATT SensorData
Protocol (`distrimuse_imu_mobility.devices.movesense.gsp`); no phone app or SDK is involved.
Run commands from this workspace after `make setup`, which installs the `device` extra.

## Setup

On macOS, give the terminal Bluetooth permission (System Settings → Privacy & Security →
Bluetooth) and run natively; containers cannot reach the adapter. Tap the sensor to wake it, then:

```sh
uv run --no-sync imm-devices
```

Each line shows `Movesense <serial>`, the address and the RSSI. `--serial` matches the end of the
name (for example `000123`); without it, or `IMM_MOVESENSE_SERIAL`, the first sensor found is used.

## Live streaming

`make dashboard`, open <http://127.0.0.1:8765>, go to Live, choose Movesense (Bluetooth), enter
the serial if needed and start. The page shows the measured rate (about 104 Hz), the acceleration,
each detected step about 3 s after it happens (the detector waits for a complete 10 s window, the
same rule as the daily metrics), walks of 10 s or more, posture changes and restless episodes.
The Simulator source exercises the page without a sensor; Replay plays a recording or CSV at
1–20× speed. Record to disk saves the session under the recordings folder.

## Multi-day recording over Bluetooth

Keep a laptop or Raspberry Pi within range (about 10 m indoors) of where the wearer spends most
time and sleeps:

```sh
caffeinate -i uv run --no-sync imm-record --serial 000123 --out recordings/week1
```

- It reconnects after the wearer leaves and re-enters range; time out of range is a gap and reads
  as non-wear, so plan for at least 16 h in range per day.
- A status line every minute shows rate, hours recorded and gaps. Ctrl-C stops; the same command
  resumes the same recording.
- Data is flushed every 60 s and compacted to one parquet file per hour, so a crash loses at most
  a minute. At 104 Hz a day takes at most about 180 MB.
- `--rate 52` or `--rate 26` lowers the sensor's sampling cost; the analysis resamples to 50 Hz,
  so all metrics still work. Continuous streaming drains the coin cell quickly; check the gaps on
  day one.

On Linux, run it as a systemd service:

```ini
[Unit]
Description=Movesense recorder
After=bluetooth.target

[Service]
WorkingDirectory=/opt/MoveMore
ExecStart=/usr/local/bin/uv run --no-sync --package distrimuse-imu-mobility-index imm-record --serial 000123 --out recordings/week1
Restart=always

[Install]
WantedBy=multi-user.target
```

## On-sensor logging (Movesense Flash)

A Movesense Flash logs acceleration to its own memory with the radio idle, so it needs no
computer nearby. Sync it afterwards:

```sh
uv run --no-sync imm-logger start --rate 26
uv run --no-sync imm-logger status
uv run --no-sync imm-logger stop
uv run --no-sync imm-logger sync --out recordings/week1
uv run --no-sync imm-logger sync --out recordings/week1 --erase
```

- Rates are 13, 26 or 52 Hz. At 26 Hz a sample takes about 15 bytes, so 128 MB holds about
  3 days; sync before then.
- A sleeping sensor advertises only after a tap; every command waits (`--wait`, default 30 s).
- `sync` needs the log stopped. It keeps the raw download under `<out>/raw/`, decodes it into the
  same folder format as `imm-record`, and records imported logs in `logger_sync.json`, so a second
  sync never duplicates data.
- `--erase` runs only after every log on the sensor is imported, and cannot be undone. Run
  `sync --erase` before the next `start`: a stop and start append to the same log, so otherwise
  every sync downloads the whole log again.
- Keep syncing into one folder per sensor rate; 26 Hz logger and 104 Hz recorder folders do not
  mix.
- The sensor serves one download per boot; `sync` reboots it when needed and asks for a tap.
- `--json` prints one JSON object per line with an `event` key (`waiting`, `status`, `logging`,
  `stopped`, `found`, `progress`, `reboot`, `log`, `erased`, `done`, `error`); the MoveMore
  Sensor page runs the logger this way.

## From recording to index

Import a recording folder or zip in MoveMore (Settings → Add a recording) or the dashboard
(Upload). Importing the same folder again adds only the new data. From the command line:

```sh
uv run --no-sync imm-compute file recordings/week1 --subject p01 --out outputs/week1_daily.parquet
uv run --no-sync imm-index outputs/week1_daily.parquet --out outputs/week1_index.parquet --explain
```

Daily metrics need at least 16 h of wear per day, so a one-hour recording has no daily values; use
Live → Replay for it. The trailing index needs 7 earlier valid days, so a single week shows the
provisional index ([metrics](metrics.md#metric-8-composite-index)).

## Recording folder

```
recordings/<name>/
  session.json                  device, timezone, start, last sample, gaps, sample count
  samples-YYYYmmddTHH.parquet   time_utc_ns, acc_x/y/z (g), gyr_x/y/z (deg/s)
  parts/                        ≤ 60 s chunks of the current hour
```

`load_any` also reads the DistriMuSe collection CSV (`timestamp` in µs, m/s²), `imu-samples-v1`
JSONL and any `time,x,y,z` CSV or parquet; units are detected from the median magnitude.

## Protocol

| What | Value |
|---|---|
| Write characteristic | `34800001-7185-4d5d-b431-630e7050e8f0` |
| Notify characteristic | `34800002-7185-4d5d-b431-630e7050e8f0` |
| Subscribe | `[0x01, ref] + "/Meas/IMU6/104"` |
| Clock | `PUT_UTC` (`[0x08, ref, <Q µs>]`), then `GET /Time/Detailed` for the UTC anchor of the sensor's millisecond clock |
| Data packet | `[0x02, ref, <I t0_ms>, float32 …]`: 8 × acceleration (m/s²), then 8 × gyroscope (deg/s) |
| Split packets | Part 1 (`0x02`) and part 2 (`0x03`, 2-byte header stripped), or whole |

The decoder is tested against packets captured from a real recording
(`packages/mobility-index/tests/fixtures/movesense_imu9_raw.hex`).
