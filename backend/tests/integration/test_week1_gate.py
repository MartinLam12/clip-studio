"""W1-G: the Week 1 gate script renders one clip per preset through the worker process and exports them.

docs/SPEC.md "Build plan > Week 1": three valid 1080x1920 clips from a local
fixture and hand-written specs, one per preset.
"""

import json
import subprocess
import sys

import pytest

from app.files import sha256_file
from tests.integration.conftest import HAVE_FFMPEG, REPO

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

GATE = REPO / "scripts" / "week1_gate.py"
PRESETS = {"stacked-facecam", "talking-head", "safe-fit-blur"}


def run_gate(fixtures_dir, data_dir):
    return subprocess.run([sys.executable, str(GATE), "--fixtures", str(fixtures_dir), "--data-dir", str(data_dir)],
                          capture_output=True, text=True, timeout=900)


def test_gate_exports_one_valid_clip_per_preset_through_the_worker(fixtures, tmp_path):
    fx_dir, _ = fixtures
    data = tmp_path / "gate"
    res = run_gate(fx_dir, data)
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
    report = json.loads(res.stdout)
    assert report == json.loads((data / "gate_report.json").read_text())
    assert report["ok"] and report["result"] == "ready"
    assert set(report["clips"]) == PRESETS

    # Every job ran in the worker process: one render and one export per clip, all succeeded.
    by_stage = {}
    for j in report["jobs"]:
        by_stage.setdefault(j["stage"], []).append(j)
    assert {s: len(js) for s, js in by_stage.items()} == {"render": 3, "export": 3}
    assert all(j["status"] == "succeeded" for j in report["jobs"])
    assert "worker started" in (data / "worker.log").read_text()

    for preset, clip in report["clips"].items():
        assert clip["problems"] == [], preset
        assert clip["probe"] == {"video_codec": "h264", "audio_codec": "aac", "width": 1080, "height": 1920,
                                 "frame_rate": "30", "frames": 300}
        folder = data / clip["export_dir"]
        manifest = json.loads((folder / "manifest.json").read_text())
        assert manifest["preset"] == {"id": preset, "version": 1}
        assert manifest["files"]["clip.mp4"]["sha256"] == sha256_file(folder / "clip.mp4")
    assert not list(data.rglob("*.partial*"))


def test_gate_refuses_a_non_empty_data_dir(fixtures, tmp_path):
    fx_dir, _ = fixtures
    data = tmp_path / "gate"
    data.mkdir()
    (data / "keep.txt").write_text("x")
    res = run_gate(fx_dir, data)
    assert res.returncode == 2 and "non-empty" in res.stderr
    assert sorted(p.name for p in data.iterdir()) == ["keep.txt"]
