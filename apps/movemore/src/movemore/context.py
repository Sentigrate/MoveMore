"""Per-application services and persisted selection/settings."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from movemore.coach.llm import CoachLLM
from movemore.jobs import ImportJobs
from movemore.schemas import GOALS
from movemore.summaries import Workspace


@dataclass
class AppContext:
    ws: Workspace
    token: str
    person: str | None
    rec_root: Path
    jobs: ImportJobs
    llm: CoachLLM
    custom_llm: bool = False

    @property
    def state_path(self) -> Path:
        return self.ws.root / "movemore.json"

    def load_state(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text()) if self.state_path.exists() else {}

    def save_state(self, **changes: Any) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({**self.load_state(), **changes}, indent=2))

    def selected(self) -> str | None:
        people = self.ws.residents()
        chosen = self.person or self.load_state().get("person")
        if chosen in {p["id"] for p in people}:
            return str(chosen)
        dated = [p for p in people if p.get("last_day")]
        return str(max(dated, key=lambda p: p["last_day"])["id"]) if dated else None

    def need_person(self) -> str:
        rid = self.selected()
        if rid is None:
            raise HTTPException(404, "no data yet: import a recording first")
        return rid

    def goals_for(self, rid: str) -> dict[str, float]:
        saved = self.load_state().get("goals", {}).get(rid, {})
        return {k: float(saved.get(k, spec["default"])) for k, spec in GOALS.items()}

    def coach_enabled(self) -> bool:
        return bool(self.load_state().get("coach", {}).get("enabled", False))

    def care_enabled(self) -> bool:
        return bool(self.load_state().get("coach", {}).get("care_enabled", False))

    def diary_tags_for(self, rid: str) -> dict[str, Any]:
        return dict(self.load_state().get("diary_tags", {}).get(rid, {}))
