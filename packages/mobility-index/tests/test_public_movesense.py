"""Archive boundaries and integrity checks for the new dataset downloader."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from distrimuse_imu_mobility.io import archive
from distrimuse_imu_mobility.io import public_movesense as public


def test_extract_rejects_traversal_and_symlinks(tmp_path):
    for member in ["../outside.csv", "link.csv"]:
        bad = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad, "w") as bundle:
            info = zipfile.ZipInfo(member)
            if member == "link.csv":
                info.external_attr = 0o120777 << 16
            bundle.writestr(info, "outside")
        with pytest.raises(ValueError):
            archive.extract_zip(bad, tmp_path / "data")
    assert not (tmp_path / "outside.csv").exists()


def test_borealis_downloads_original_format_for_provider_checksum(tmp_path, monkeypatch):
    payload = b"participant_id,age_group\n1,80-84\n"
    checksum = hashlib.md5(payload).hexdigest()
    record = {
        "data": {
            "latestVersion": {
                "files": [
                    {
                        "restricted": False,
                        "dataFile": {
                            "id": 1,
                            "filename": "participants.tab",
                            "originalFileName": "participants.csv",
                            "md5": checksum,
                            "filesize": len(payload),
                        },
                    }
                ]
            }
        }
    }
    monkeypatch.setattr(public, "data_root", lambda: tmp_path)
    monkeypatch.setattr(public, "_json", lambda _: record)
    urls = []

    def open_url(url, timeout):
        urls.append(url)
        return io.BytesIO(payload)

    monkeypatch.setattr(public.urllib.request, "urlopen", open_url)
    root = public.download_public("mobi_g")
    assert urls == ["https://borealisdata.ca/api/access/datafile/1?format=original"]
    assert (root / "participants.csv").read_bytes() == payload
    manifest = json.loads((root / "download_manifest.json").read_text())
    assert manifest[0]["status"] == "verified"
    # Cached, verified files do not make another request.
    public.download_public("mobi_g")
    assert len(urls) == 1


def test_corrupt_download_never_promoted(tmp_path, monkeypatch):
    record = {
        "files": [
            {
                "key": "example.csv",
                "links": {"self": "https://example.org"},
                "checksum": "md5:" + "0" * 32,
                "size": 10,
            }
        ]
    }
    monkeypatch.setattr(public, "data_root", lambda: tmp_path)
    monkeypatch.setattr(public, "_json", lambda _: record)
    monkeypatch.setattr(public.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"corrupt"))
    with pytest.raises(ValueError, match="checksum mismatch"):
        public.download_public("gaitsav")
    assert not (tmp_path / "movesense_public/gaitsav/example.csv").exists()


def test_gaitsav_uses_uniform_gyro_grid_without_enmo(tmp_path):
    import runpy

    import numpy as np
    import pandas as pd

    pytest.importorskip("sklearn")
    namespace = runpy.run_path(
        str(Path(__file__).resolve().parents[3] / "research/scripts/explore_public_movesense.py")
    )
    loader = namespace["gaitsav"]
    # A jittery, oversampled clock with duplicate timestamps.
    times = np.round(np.arange(2600) / 104, 3)
    times[1] = times[0]
    path = tmp_path / "extracted"
    path.mkdir()
    pd.DataFrame(
        {
            "UTC": times * 1000,
            "Gyroscope X": 10 + times,
            "Gyroscope Y": times * 0,
            "Gyroscope Z": times * 0,
        }
    ).to_csv(path / "001_shoe_left.csv", index=False)
    loader.__globals__["dataset_path"] = lambda _: tmp_path
    calls = []
    original = loader.__globals__["describe_signal"]

    def checked_signal(a, fs, *, acceleration=True):
        assert not acceleration
        assert fs == 100
        assert a.shape == (1000, 3)
        assert np.allclose(np.diff(a[:, 0]), 0.01, atol=1e-6)
        calls.append(len(a))
        return original(a, fs, acceleration=acceleration)

    loader.__globals__["describe_signal"] = checked_signal
    frame, metadata = loader()
    assert len(frame) == 1
    assert "enmo_mg" not in frame
    assert metadata["duplicate_timestamp_rows"] == 1
    assert calls == [1000, 1000]
