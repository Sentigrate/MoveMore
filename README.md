# MoveMore

**Count steps and follow everyday mobility with a Movesense wrist sensor.** MoveMore is open-source
software in three parts:
- a logger that records days of wrist acceleration on the sensor;
- **Sentimo student**, a step-counting model with 6 kB of 8-bit weights;
- a web app that turns each week into a daily mobility profile.

MoveMore accompanies the manuscript *Sentimo: From Wrist Motion to Step Counts and Interpretable
Mobility Profiles* (Sentigrate, KU Leuven, Ghent University – imec and Televic). It was developed in
the European [DistriMuSe](https://distrimuse.eu/) project.

![MoveMore day, week, care plan and ward views](docs/images/movemore-app.jpg)
*Day, week, care plan and ward views. Demo data: real NHANES recordings with fictional residents.*

| | |
|---|---|
| Sensor | [Movesense Flash](https://www.movesense.com/) (tested with firmware 1.0.1), worn on the wrist |
| Computer | macOS, Linux or a Raspberry Pi with Bluetooth LE; Python 3.14 via [uv](https://docs.astral.sh/uv/) |
| Recording | 26 Hz acceleration on the sensor's flash memory, about 3 days per sync |
| Model | Sentimo student, 5,912 parameters, 8-bit ONNX ([model card](MODEL_CARD.md)) |
| Licence | Apache-2.0 for code and the student weights |

## What you get

- **Recording without a phone nearby.** `imm-logger` starts, checks, stops, syncs and erases
  on-sensor logging over Bluetooth. It talks to the sensor directly with the Movesense GATT
  SensorData Protocol. Each sync is verified before anything is erased.
- **A step counter tested beyond healthy walkers.** The student counts steps in 10-second windows
  and labels each window as rest, walking or other activity. Step-count error was 14.0 % on
  held-out OxWalk participants. On 100 Mobilise-D participants in six patient cohorts it was 25.5 %,
  against 38.5 % for a rule-based counter.
- **A daily mobility profile.** Volume (steps, acceleration), capacity (peak 30-minute cadence),
  continuity (sustained walks, fragmentation), daily rhythm and sleep, each compared with a
  reference. The app shows these as goals per day, week and month, with an optional care-team view
  across several wearers.

## Quickstart

```sh
git clone https://github.com/Sentigrate/MoveMore.git && cd MoveMore
make setup                                  # Python 3.14, engine, app, Bluetooth support
uv run imm-logger start --rate 26           # tap the sensor to wake it; logging starts
uv run imm-logger sync --out recordings/week1 --erase   # a few days later
make app                                    # http://127.0.0.1:8766, Settings → Add a recording
```

Without a sensor, `make dashboard` and its Live → Simulator source show the live pipeline. The
[Movesense guide](docs/movesense.md) covers live streaming, multi-day recording near a laptop
or Raspberry Pi, the folder format and the protocol.

## The model

The Sentimo student was distilled from a transformer pretrained on about 19,000 hours of unlabeled
wrist acceleration, then quantized to 8-bit weights. It runs with ONNX Runtime on the computer that
syncs the sensor.

![Sentimo: training and distillation, the daily mobility profile, step-count error and the index in NHANES](docs/images/sentimo-overview.png)
*Figure 1 of the manuscript. (a) Pretraining, fine-tuning and distillation into the 8-bit student.
(b) From a day of wrist motion to the daily profile. (c) Step-count error per person. (d) The index
in 2,893 older adults from NHANES. The wristband is an AI-generated illustration.*

![Model size against OxWalk step error](docs/images/model-size-vs-error.png)
*The 8-bit student fits the 32 kB weight budget for the sensor; its error is 14.0 % against 9.8 % for
the teacher.*

The [model card](MODEL_CARD.md) lists its training data, results and limits. The main limits:

- Error is highest in people with slow or assisted gait. On Mobilise-D it was highest after
  proximal femoral fracture.
- It counts more steps during hand activities (for example brushing teeth) than the larger teacher
  model.
- It is a research tool, not a medical device.

## Roadmap

The student's weights fit the 32 kB budget we set for the Movesense Flash (nRF52832, 64 kB RAM). The
next step is running it on the sensor itself, so the sensor reports steps and walking bouts rather
than raw acceleration. That still needs measurements of firmware size, peak RAM, inference time and
battery life. We would welcome collaboration on this with Movesense developers.

## Repository

| Path | Contents |
|---|---|
| `packages/mobility-index` | Engine: Movesense Bluetooth and logger, preprocessing, step backends, daily metrics, index |
| `apps/movemore` | MoveMore web app (`imm-movemore`) and the research dashboard (`imm-dashboard`) |
| `models` | Sentimo student ONNX file and its card |
| `docs` | Movesense guide, measures, metrics and configuration |

`make test` runs the test suite; [CONTRIBUTING](CONTRIBUTING.md) explains how to propose changes.

## Citation and acknowledgements

Please cite the manuscript ([CITATION.cff](CITATION.cff)). The work was supported by the EU, the
Chips Joint Undertaking and its members through DistriMuSe (Horizon Europe grant 101139769). VLAIO
co-funded Sentigrate's participation (grant HBC.2023.0829).

Movesense is a trademark of Movesense Ltd. This project is not affiliated with or endorsed by
Movesense. MoveMore is not a medical device and gives no medical advice.
