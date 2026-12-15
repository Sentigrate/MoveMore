"""DistriMuSe annotation label values used by the internal v35 dataset.

Copied (not imported) from the DistriMuSe label taxonomy so this repo stays standalone. Only the
integer codes matter here: they are what the v35 parquet columns store. If the taxonomy changes
upstream, update these values and the v35 adapter together.
"""

from __future__ import annotations

from enum import IntEnum


class BigMovementClass(IntEnum):
    """``big_movement`` column. −1 in the data means unlabelled."""

    NOT_MOVING = 0
    WALK = 1
    SIT_DOWN = 2
    LAY_DOWN = 3
    TURN = 4  # in-bed turn; also covers restless/anxious in-bed movement
    SIT_UP = 5
    STAND_UP = 6
    FALLING = 7
    HAND = 8


class StateClass(IntEnum):
    """``state`` column (posture). −2 = not applicable, −1 = unlabelled."""

    STANDING = 0
    SITTING = 1
    LYING = 2
