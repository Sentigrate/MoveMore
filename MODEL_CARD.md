# Model card: Sentimo student (`sentimo_edge_s_int8`)

| | |
|---|---|
| File | `models/sentimo_edge_s_int8.onnx` (8-bit weights, about 6 kB of weights, 5,912 parameters) |
| Input | `acc_g`, shape (batch, 260, 3): 10 s of wrist acceleration in g at 26 Hz, no normalization |
| Outputs | `context_probs` (rest, walking, other activity) and `steps` (expected steps in the window) |
| Post-processing | Window counts clipped to a 210 steps/min ceiling and summed (`expected_capped`) |
| Runtime | ONNX Runtime on the computer that syncs the sensor |
| Licence | Apache-2.0 |
| Intended use | Research on daily mobility from a wrist-worn Movesense sensor; personal self-tracking |
| Not for | Diagnosis, treatment or any other medical decision |

## How it was made

1. **Teacher (Sentimo).** A six-layer transformer pretrained by masked reconstruction of the
   acceleration waveform and spectrum on about 19,000 hours of unlabeled wrist recordings: NHANES
   2011–14 (100 participants), and training participants from Capture-24, OxWalk, WISDM and PAMAP2.
   It was fine-tuned to count steps and recognize activity context on these datasets and on
   consented recordings from Ghent University's HomeLab.
2. **Student.** A dilated depthwise-separable convolutional network distilled from the teacher's
   context probabilities and step counts. Distillation used the labeled training windows plus
   additional unlabeled training windows. The student was fine-tuned with quantization-aware
   training and exported with per-channel 8-bit quantization (percentile calibration).
3. **Selection.** Of three distillation seeds, the one with the lowest validation objective was
   exported. Test participants were never used for training or selection.

Mobilise-D data were used only for evaluation. No Mobilise-D data, Sensori weights or OxWearables
code are part of the model or this repository.

## Results

| Test | Measure | Student | Comparator |
|---|---|---|---|
| OxWalk, 12 held-out people | Error of each person's step total (%) | 14.0 ± 1.5 (3 seeds) | Teacher 9.8 |
| Mobilise-D, 100 people, six cohorts | Error of each person's step total (%) | 25.5 ± 1.9 | Rule-based counter 38.5; teacher 19.3 |
| Mobilise-D | Signed bias (%) | −14.8 | Teacher −10.9 |
| Mobilise-D | Steps counted outside reference walking bouts (per min) | 2.0 | Teacher 1.2 |
| Mobilise-D | Walking-window F1 | 0.75 | Teacher 0.73 |

Error is the mean over people of |estimated − reference| / reference for each person's total.

## Limits

- Error was highest in the proximal femoral fracture cohort, as for every counter tested. People
  who walk slowly or with a walking aid are likely to be undercounted.
- During hand activities (for example brushing teeth or washing up) the student counts more false
  steps than the teacher. Cycling is also counted as steps.
- The test sets are small, and the OxWalk and Mobilise-D results come from different sensors than
  the Movesense.
- Firmware size, RAM use and inference time on the Movesense itself have not been measured; the
  model currently runs on the syncing computer.

## Citation

See [CITATION.cff](CITATION.cff). Training datasets: OxWalk, Capture-24, WISDM and PAMAP2
(CC BY 4.0) and NHANES 2011–14 (US public-use data); please cite their providers when you use the
results.
