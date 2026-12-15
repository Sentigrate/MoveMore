"""Safe zip extraction for downloaded datasets and uploaded recordings."""

from __future__ import annotations

import zipfile
from pathlib import Path


def extract_zip(archive: Path, target: Path) -> None:
    """Extract ``archive`` into ``target``, rejecting members that escape it or are symlinks."""
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if not (target / member.filename).resolve().is_relative_to(target.resolve()):
                raise ValueError(f"unsafe archive member: {member.filename}")
            if member.external_attr >> 16 & 0o170000 == 0o120000:
                raise ValueError(f"symlink archive member: {member.filename}")
        bundle.extractall(target)
