"""Workspace persistence: residents, uploads, daily tables, notes, care plans and workouts."""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

import pandas as pd
from distrimuse_imu_mobility.config import MetricsConfig
from distrimuse_imu_mobility.metrics.steps import steps_per_minute
from distrimuse_imu_mobility.pipeline import compute_index, compute_recording
from distrimuse_imu_mobility.schema import AccelRecording

from movemore.settings import AppPaths
from movemore.summary_utils import (
    slugify,
)

Progress = Callable[[float, str], None]


@dataclass
class WorkspaceStorage:
    root: Path
    cfg: MetricsConfig

    def resident_dir(self, rid: str) -> Path:
        """The folder of one resident; ``rid`` must be a single path component."""
        if not rid or rid in {".", ".."} or Path(rid).name != rid:
            raise ValueError(f"invalid resident identifier {rid!r}")
        return self.root / rid

    @classmethod
    def default(cls, cfg: MetricsConfig, root: Path | None = None) -> Self:
        path = AppPaths.resolve(workspace=root).workspace
        path.mkdir(parents=True, exist_ok=True)
        return cls(path, cfg)

    def import_recording(
        self,
        rec: AccelRecording,
        resident_name: str,
        progress: Progress | None = None,
        note: str = "",
        assume_worn: bool = False,
        parent_upload_id: str | None = None,
        resident_id: str | None = None,
    ) -> str:
        report = progress or (lambda f, m: None)
        rid = resident_id or slugify(resident_name)
        upload_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f") + "-" + uuid.uuid4().hex[:4]
        folder = self.resident_dir(rid) / "uploads" / upload_id
        folder.mkdir(parents=True, exist_ok=True)
        report(0.1, f"computing metrics for {rec.duration_s / 86400:.1f} days")
        res = compute_recording(rec, self.cfg, assume_worn=assume_worn)
        report(0.8, "saving")
        res.daily.drop(columns=["subject_id"]).to_parquet(folder / "daily.parquet")
        minutes = res.minutes[["enmo_mg", "wear"]].copy()
        minutes["steps"] = steps_per_minute(res.step_windows).reindex(minutes.index).fillna(0)
        minutes.to_parquet(folder / "minutes.parquet")
        res.nights.to_parquet(folder / "nights.parquet")
        res.bouts.to_parquet(folder / "bouts.parquet")
        (folder / "upload.json").write_text(
            json.dumps(
                {
                    "upload_id": upload_id,
                    "source": rec.source,
                    "note": note,
                    "start": str(rec.data.index[0]),
                    "end": str(rec.data.index[-1]),
                    "fs": rec.fs,
                    "calibrated": res.calibration.applied,
                    "assumed_worn": assume_worn,
                    "config_version": self.cfg.version,
                    "steps_backend": str(res.daily.steps_backend.iloc[0])
                    if len(res.daily)
                    else None,
                    "model_sha256": (
                        str(res.daily.steps_model_sha256.iloc[0])
                        if len(res.daily) and "steps_model_sha256" in res.daily
                        else None
                    ),
                    "input_sha256": hashlib.sha256(
                        pd.util.hash_pandas_object(rec.data, index=True).to_numpy().tobytes()
                    ).hexdigest(),
                    "parent_upload_id": parent_upload_id,
                },
                indent=2,
            )
        )
        meta_path = self.resident_dir(rid) / "meta.json"
        meta = (
            json.loads(meta_path.read_text())
            if meta_path.exists()
            else {"id": rid, "name": resident_name, "created": datetime.now(UTC).isoformat()}
        )
        meta_path.write_text(json.dumps(meta, indent=2))
        report(0.9, "updating index")
        self.reindex(rid)
        report(1.0, "done")
        return rid

    def reprocess_recording(self, rec: AccelRecording, rid: str, upload_id: str) -> str:
        """Append a measurement revision; preserve every previous upload and all notes."""
        if (
            rid in {".", ".."}
            or upload_id in {".", ".."}
            or Path(rid).name != rid
            or Path(upload_id).name != upload_id
        ):
            raise ValueError("resident and upload identifiers must be single path components")
        folder = self.resident_dir(rid) / "uploads" / upload_id
        parent = json.loads((folder / "upload.json").read_text())
        if parent.get("source") in {"generated", "daily_table"} or not (
            parent.get("input_sha256") or (parent.get("start") and parent.get("end"))
        ):
            raise ValueError("this upload has no original recording reference to reprocess")
        digest = hashlib.sha256(
            pd.util.hash_pandas_object(rec.data, index=True).to_numpy().tobytes()
        ).hexdigest()
        if parent.get("input_sha256") and parent["input_sha256"] != digest:
            raise ValueError("supplied recording does not match the original upload")
        for key, value in [("start", rec.data.index[0]), ("end", rec.data.index[-1])]:
            if parent.get(key) and pd.Timestamp(parent[key]) != value:
                raise ValueError(f"recording {key} differs from original upload")
        meta = json.loads((self.resident_dir(rid) / "meta.json").read_text())
        before = set(self._uploads(rid))
        self.import_recording(
            rec,
            meta["name"],
            note=f"Reprocessed upload {upload_id}",
            assume_worn=bool(parent.get("assumed_worn", False)),
            parent_upload_id=upload_id,
            resident_id=rid,
        )
        return next(iter(set(self._uploads(rid)) - before)).name

    def import_tables(
        self,
        resident_name: str,
        tables: dict[str, pd.DataFrame],
        note: str,
        meta_extra: dict[str, Any] | None = None,
    ) -> str:
        """Store ready-made daily/minutes/nights/bouts tables as one person (e.g. a demo ward).

        Replaces whatever that person had before, then recomputes the index.
        """
        rid = slugify(resident_name)
        if (self.resident_dir(rid)).exists():
            shutil.rmtree(self.resident_dir(rid))
        folder = self.resident_dir(rid) / "uploads" / "generated"
        folder.mkdir(parents=True)
        for name, frame in tables.items():
            frame.to_parquet(folder / f"{name}.parquet")
        (folder / "upload.json").write_text(
            json.dumps({"upload_id": "generated", "note": note, "source": "generated"})
        )
        meta = {
            "id": rid,
            "name": resident_name,
            "created": datetime.now(UTC).isoformat(),
            "note": note,
            **(meta_extra or {}),
        }
        (self.resident_dir(rid) / "meta.json").write_text(json.dumps(meta, indent=2))
        self.reindex(rid)
        return rid

    def import_daily_only(self, daily: pd.DataFrame, resident_name: str, note: str) -> str:
        """Seed a resident from a daily table alone (e.g. a simulated long history)."""
        rid = slugify(resident_name)
        folder = self.resident_dir(rid) / "uploads" / "daily-only"
        folder.mkdir(parents=True, exist_ok=True)
        daily.drop(columns=["subject_id"], errors="ignore").to_parquet(folder / "daily.parquet")
        (folder / "upload.json").write_text(
            json.dumps({"upload_id": "daily-only", "note": note, "source": "daily_table"})
        )
        (self.resident_dir(rid) / "meta.json").write_text(
            json.dumps(
                {
                    "id": rid,
                    "name": resident_name,
                    "created": datetime.now(UTC).isoformat(),
                    "note": note,
                },
                indent=2,
            )
        )
        self.reindex(rid)
        return rid

    def reindex(self, rid: str) -> None:
        daily = self.daily(rid)
        # One index baseline per measurement regime (config version, step backend, model):
        # a change of counter or model must not read as a change in the person. Rows without
        # provenance form one regime of their own.
        if len(daily):
            regimes = (
                daily.reindex(columns=["config_version", "steps_backend", "steps_model_sha256"])
                .astype(object)
                .fillna("legacy")
            )
            groups = daily.groupby([regimes[c] for c in regimes.columns], sort=False)
            idx = pd.concat(
                [
                    compute_index(group.assign(subject_id=rid), self.cfg).drop(columns="subject_id")
                    for _, group in groups
                ]
            ).sort_index()
        else:
            idx = compute_index(daily.assign(subject_id=rid), self.cfg).drop(columns="subject_id")
        idx.to_parquet(self.resident_dir(rid) / "index.parquet")

    def delete(self, rid: str) -> None:
        shutil.rmtree(self.resident_dir(rid))

    def care_notes(self, rid: str) -> list[dict[str, Any]]:
        path = self.resident_dir(rid) / "care_notes.json"
        items: list[dict[str, Any]] = json.loads(path.read_text()) if path.exists() else []
        return sorted(items, key=lambda n: (n["date"], n.get("time", "")), reverse=True)

    def _save_care_notes(self, rid: str, items: list[dict[str, Any]]) -> None:
        (self.resident_dir(rid) / "care_notes.json").write_text(json.dumps(items, indent=2))

    def add_care_note(self, rid: str, note: dict[str, Any]) -> dict[str, Any]:
        item = {"id": uuid.uuid4().hex[:10], "tags": [], "tag_source": None, **note}
        self._save_care_notes(rid, [*self.care_notes(rid), item])
        return item

    def update_care_note(self, rid: str, note_id: str, **changes: Any) -> dict[str, Any] | None:
        items = self.care_notes(rid)
        for n in items:
            if n["id"] == note_id:
                n.update(changes)
                self._save_care_notes(rid, items)
                return n
        return None

    def delete_care_note(self, rid: str, note_id: str) -> bool:
        items = self.care_notes(rid)
        kept = [n for n in items if n["id"] != note_id]
        self._save_care_notes(rid, kept)
        return len(kept) < len(items)

    def care_plan(self, rid: str) -> dict[str, Any]:
        path = self.resident_dir(rid) / "care_plan.json"
        plan: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
        return plan

    def save_care_plan(self, rid: str, plan: dict[str, Any]) -> None:
        (self.resident_dir(rid) / "care_plan.json").write_text(json.dumps(plan, indent=2))

    def workouts(self, rid: str) -> list[dict[str, Any]]:
        path = self.resident_dir(rid) / "workouts.json"
        items: list[dict[str, Any]] = json.loads(path.read_text()) if path.exists() else []
        return sorted(items, key=lambda w: (w["date"], w["start"]))

    def add_workout(self, rid: str, workout: dict[str, Any]) -> dict[str, Any]:
        item = {"id": uuid.uuid4().hex[:10], **workout}
        items = [*self.workouts(rid), item]
        (self.resident_dir(rid) / "workouts.json").write_text(json.dumps(items, indent=2))
        return item

    def delete_workout(self, rid: str, workout_id: str) -> bool:
        items = self.workouts(rid)
        kept = [w for w in items if w["id"] != workout_id]
        (self.resident_dir(rid) / "workouts.json").write_text(json.dumps(kept, indent=2))
        return len(kept) < len(items)

    def _uploads(self, rid: str) -> list[Path]:
        return sorted((self.resident_dir(rid) / "uploads").glob("*"))

    def _concat(self, rid: str, name: str) -> pd.DataFrame:
        frames = [pd.read_parquet(p / name) for p in self._uploads(rid) if (p / name).exists()]
        if not frames:
            return pd.DataFrame()
        out = pd.concat(frames)
        return out[~out.index.duplicated(keep="last")].sort_index()

    def daily(self, rid: str) -> pd.DataFrame:
        d = self._concat(rid, "daily.parquet")
        d.index = pd.DatetimeIndex(d.index).normalize()
        return d[~d.index.duplicated(keep="last")]

    def residents(self) -> list[dict[str, Any]]:
        out = []
        for meta_path in sorted(self.root.glob("*/meta.json")):
            meta = json.loads(meta_path.read_text())
            rid = meta["id"]
            daily = self.daily(rid)
            idx_path = self.resident_dir(rid) / "index.parquet"
            scored = 0
            last_index = None
            if idx_path.exists():
                idx = pd.read_parquet(idx_path)
                s = idx["mobility_index"].dropna()
                scored, last_index = len(s), (float(s.iloc[-1]) if len(s) else None)
            out.append(
                {
                    **meta,
                    "days": len(daily),
                    "valid_days": int(daily["valid_day"].sum()) if len(daily) else 0,
                    "first_day": str(daily.index.min().date()) if len(daily) else None,
                    "last_day": str(daily.index.max().date()) if len(daily) else None,
                    "scored_days": scored,
                    "last_index": last_index,
                    "has_minutes": any(
                        (p / "minutes.parquet").exists() for p in self._uploads(rid)
                    ),
                }
            )
        return out

    def _concat_bouts(self, rid: str) -> pd.DataFrame:
        frames = [
            pd.read_parquet(p / "bouts.parquet")
            for p in self._uploads(rid)
            if (p / "bouts.parquet").exists()
        ]
        frames = [f for f in frames if len(f)]
        if not frames:
            return pd.DataFrame()
        # the same folder imported again (after another sync) repeats the bouts it already had
        return pd.concat(frames, ignore_index=True).drop_duplicates(subset=["start", "end"])
