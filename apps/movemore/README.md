# MoveMore app

`movemore` serves two web apps on top of the engine:

| App | Command | Port | For |
|---|---|---|---|
| MoveMore | `imm-movemore` | 8766 | A person's day, week and month views, goals, activities and diary; or a care team's ward view (care mode) |
| Dashboard | `imm-dashboard` | 8765 | Live Movesense stream, uploads, every daily metric and the index per person |

MoveMore counts steps with the Sentimo student ([model card](../../MODEL_CARD.md)); the dashboard
uses the engine's native counter.

## Run (from the repository root)

```sh
make setup        # engine, app and Bluetooth support
make app          # MoveMore on http://127.0.0.1:8766
make dashboard    # dashboard on http://127.0.0.1:8765
```

Both store data in `.local/workspace` and read recordings from `recordings/`; `--workspace` and
`--recordings` override them.

## Your sensor in the app

Settings → Add a recording imports a folder written by `imm-logger sync` or `imm-record`.
Importing the same folder again adds only the new data. The Sensor page (radio icon) runs the
logger for you: status, sync (with an optional erase after a verified import) and start. The
[Movesense guide](../../docs/movesense.md) describes the logger itself.

## Activities and goals

Log activities by hand (walks, cycling, gym, swimming and more). Steps that the wrist records during
cycling, swimming, strength training or yoga are removed from the displayed step count, because
those movements are not walking. Goals default to 6,000 steps a day, 150 brisk minutes a week,
no sitting stretch longer than 60 minutes, a regular sleep onset and two strength sessions a
week; Settings changes them.

## Care mode

For care teams, `#/care` shows each wearer's triage level (attention, watch or as usual), a 28-day
index grid and the reasons in plain words. Levels come from fixed rules, never from a language
model.

## Reprocessing

`imm-reprocess --workspace <dir> --resident <id> --upload-id <id> --recording <path>` recomputes
an upload from its original recording with the current config. The new revision is appended and
linked; the earlier upload and personal notes stay.

## Access from other devices

MoveMore binds to 127.0.0.1. With `--host 0.0.0.0` it prints a LAN URL and QR code that carry
an access key (`?key=…`); the browser keeps it as a cookie, and every API request from another
device needs it. Loopback requests need no key. Traffic is plain HTTP, so use this only on a
trusted network. The dashboard has no access key; keep it on localhost, its default.

## Coaching (optional)

The coach is off by default; Settings has one switch for the personal coach and one for care
mode. It needs `uv sync --package movemore --extra coach` and `ANTHROPIC_API_KEY` for the server.
Numbers are computed locally and the model only words them. With the coach on, MoveMore sends to
the Anthropic API:

| Task | Sent |
|---|---|
| Weekly review | The week's fact sheet: daily metrics, goals, logged activities, diary text and tags, weekly note, tag patterns |
| Diary tags | The text of a diary note when it is saved |
| Care-note tags (care mode) | The text of a staff note |
| Shift handover (care mode) | Flagged residents under pseudonyms (R01, R02, …) with triage reasons, step and index changes, care-plan progress and the last 7 days of staff notes |

Raw sensor data is never sent; diary and note text is sent as written. Without credentials or the
extra, the app uses its rule-based texts.
