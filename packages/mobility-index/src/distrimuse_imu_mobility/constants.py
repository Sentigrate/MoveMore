"""Physical and device constants."""

import os

# m/s² per g. The Movesense pipeline (and the harmonised training data) divides by 9.81; public
# datasets that state standard gravity are converted with 9.80665. Both are kept so that results
# stay bit-identical.
GRAVITY = 9.81
STANDARD_GRAVITY = 9.80665
MOVESENSE_FS = 104.0  # Hz, native LSM6DSx rate of the wrist sensor (IMU6/104)

# Serial to connect to when none is given; unset means the first Movesense found.
DEFAULT_MOVESENSE_SERIAL = os.environ.get("IMM_MOVESENSE_SERIAL") or None
