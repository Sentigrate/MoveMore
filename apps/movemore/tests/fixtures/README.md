# Golden fixtures

Synthetic acceleration and invented application metadata; no personal data.

- `golden/workspace` is a stored workspace. Its API responses must equal `golden/expected.json`,
  and reading it must not change any file.
- `golden/*.parquet` are the exact `compute_recording` outputs for the synthetic recording built in
  `test_extraction.py`; the native pipeline must reproduce them to a relative tolerance of 1e-9.
