"""Installed resources and explicit application data paths."""

from __future__ import annotations

import os
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from distrimuse_imu_mobility.config import MetricsConfig, load_config

RESOURCE_ROOT = Path(str(files("movemore").joinpath("resources")))
STATIC = Path(str(files("movemore").joinpath("static")))


@dataclass(frozen=True)
class AppPaths:
    workspace: Path
    recordings: Path

    @classmethod
    def resolve(
        cls, workspace: Path | str | None = None, recordings: Path | str | None = None
    ) -> AppPaths:
        default_root = (
            Path.cwd() / ".local" if (Path.cwd() / "models/registry.json").exists() else Path.cwd()
        )
        return cls(
            Path(workspace or os.environ.get("IMM_WORKSPACE") or default_root / "workspace")
            .expanduser()
            .resolve(),
            Path(recordings or os.environ.get("IMM_RECORDINGS") or default_root / "recordings")
            .expanduser()
            .resolve(),
        )


def app_config(path: Path | str | None = None, *, personal: bool = True) -> MetricsConfig:
    """An explicit YAML retains engine semantics; bundled defaults resolve their own model."""
    if path is not None:
        return load_config(path)
    name = "metrics_movemore.yaml" if personal else "metrics.yaml"
    cfg = load_config(RESOURCE_ROOT / "configs" / name)
    if cfg.steps.learned_model:
        model = RESOURCE_ROOT / cfg.steps.learned_model
        cfg = cfg.model_copy(
            update={"steps": cfg.steps.model_copy(update={"learned_model": str(model)})}
        )
    return cfg
