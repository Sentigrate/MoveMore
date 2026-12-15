"""Include locally staged research weights in an authorized wheel, never in source Git."""

import hashlib
import json
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        resources = Path(self.root) / "src/movemore/resources/models"
        for path in resources.glob("*.onnx"):
            card = json.loads(path.with_suffix(".card.json").read_text())
            if hashlib.sha256(path.read_bytes()).hexdigest() != card["sha256"]:
                raise ValueError(
                    "Staged model differs from its card; regenerate application resources"
                )
            build_data["force_include"][str(path)] = f"movemore/resources/models/{path.name}"
