"""File-based evaluation reports.

Each evaluation writes to ``.local/reports/<dataset>/`` under the current directory
(``IMM_REPORTS_ROOT`` overrides the root):

* ``summary.json`` — headline numbers, the metrics-config version, and the run timestamp
* ``metrics_config.json`` — the full frozen config the numbers were produced with
* ``*.csv`` — per-participant / per-window tables for error analysis
* ``*.png`` — figures
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from distrimuse_imu_mobility.config import MetricsConfig

REPORTS_ROOT = Path(os.environ.get("IMM_REPORTS_ROOT", Path.cwd() / ".local/reports"))


def jsonable(v: Any) -> Any:
    """``v`` with numpy scalars, timestamps and missing values made JSON-safe (missing → None)."""
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [jsonable(x) for x in v]
    if v is None or v is pd.NaT or (np.isscalar(v) and not isinstance(v, str) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and not np.isfinite(v):
        return None
    return v


@dataclass
class Report:
    dataset: str
    cfg: MetricsConfig
    root: Path = REPORTS_ROOT

    @property
    def dir(self) -> Path:
        d = self.root / self.dataset
        d.mkdir(parents=True, exist_ok=True)
        return d

    def summary(self, results: dict[str, Any], params: dict[str, Any] | None = None) -> Path:
        payload = {
            "dataset": self.dataset,
            "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "metrics_config_version": self.cfg.version,
            "params": params or {},
            "results": results,
        }
        (self.dir / "metrics_config.json").write_text(self.cfg.model_dump_json(indent=2))
        path = self.dir / "summary.json"
        path.write_text(json.dumps(jsonable(payload), indent=2))
        return path

    def table(self, frame: pd.DataFrame, name: str) -> Path:
        path = self.dir / f"{name}.csv"
        frame.to_csv(path)
        return path

    def figure(self, fig: Any, name: str) -> Path:
        path = self.dir / f"{name}.png"
        fig.savefig(path, dpi=130, bbox_inches="tight")
        import matplotlib.pyplot as plt

        plt.close(fig)
        return path
