"""Shared fixtures; signal factories live in :mod:`distrimuse_imu_mobility.testing`."""

from __future__ import annotations

import pytest

from distrimuse_imu_mobility.config import MetricsConfig, load_config


@pytest.fixture(scope="session")
def cfg() -> MetricsConfig:
    return load_config()
