"""W1-F1: scripts/make_fixtures.sh produces the fixtures it documents in fixtures.json."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "make_fixtures.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg/ffprobe not installed",
)


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("fixtures")
    res = subprocess.run(["bash", str(SCRIPT), str(out)], timeout=600, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return out, json.loads((out / "fixtures.json").read_text())


def probe(path: Path) -> dict:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    return json.loads(res.stdout)


def frame_rgb(path: Path, t: float, w: int, h: int) -> np.ndarray:
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{t}", "-i", str(path), "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True, timeout=60,
    )
    return np.frombuffer(res.stdout, dtype=np.uint8).reshape(h, w, 3).astype(int)


def audio_rms(path: Path, start: float, dur: float) -> float:
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start}", "-t", f"{dur}", "-i", str(path),
         "-vn", "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
        check=True, capture_output=True, timeout=60,
    )
    a = np.frombuffer(res.stdout, dtype=np.float32)
    return float(np.sqrt(np.mean(a**2))) if a.size else 0.0


NAMES = ["bars", "flash_beep", "silent", "facecam_layout"]


def test_no_temp_files_left(fixtures):
    out, _ = fixtures
    assert sorted(p.name for p in out.iterdir()) == sorted([f"{n}.mp4" for n in NAMES] + ["fixtures.json"])


@pytest.mark.parametrize("name", NAMES)
def test_streams_and_duration(fixtures, name):
    out, meta = fixtures
    info = meta[name]
    p = probe(out / info["file"])
    video = [s for s in p["streams"] if s["codec_type"] == "video"]
    audio = [s for s in p["streams"] if s["codec_type"] == "audio"]
    assert len(video) == 1
    v = video[0]
    assert v["codec_name"] == "h264"
    assert (v["width"], v["height"]) == (meta["width"], meta["height"])
    assert v["r_frame_rate"] == f"{meta['fps']}/1"
    assert int(v["nb_read_frames"]) == info["duration_s"] * meta["fps"]
    assert abs(float(p["format"]["duration"]) - info["duration_s"]) < 0.1
    if info["audio"]:
        assert len(audio) == 1 and audio[0]["codec_name"] == "aac"
    else:
        assert audio == []


def test_bars_quadrant_markers(fixtures):
    out, meta = fixtures
    img = frame_rgb(out / "bars.mp4", 1.0, meta["width"], meta["height"])
    markers = meta["bars"]["markers"]
    assert len({tuple(m["rgb"]) for m in markers.values()}) == 8
    # One marker centred in each quadrant, so a crop of any region sees at least one.
    centres = {(m["x"] + m["w"] // 2, m["y"] + m["h"] // 2) for k, m in markers.items() if k.startswith("q_")}
    w, h = meta["width"], meta["height"]
    assert centres == {(w // 4, h // 4), (3 * w // 4, h // 4), (w // 4, 3 * h // 4), (3 * w // 4, 3 * h // 4)}
    for corner, m in markers.items():
        cy, cx = m["y"] + m["h"] // 2, m["x"] + m["w"] // 2
        got = img[cy - 10 : cy + 10, cx - 10 : cx + 10].reshape(-1, 3).mean(axis=0)
        assert np.all(np.abs(got - m["rgb"]) < 30), (corner, got)
        # The marker must stand out from the picture just inside the frame next to it.
        nx = m["x"] + m["w"] + 20 if m["x"] == 0 else m["x"] - 30
        beside = img[cy - 5 : cy + 5, nx : nx + 10].reshape(-1, 3).mean(axis=0)
        assert np.abs(beside - m["rgb"]).max() > 100, (corner, beside)


def beep_onset(path: Path, around: float) -> float:
    """Time of the first sample above 0.1 in the 100 ms before and after `around`."""
    start = around - 0.1
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start}", "-t", "0.2", "-i", str(path),
         "-vn", "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
        check=True, capture_output=True, timeout=60,
    )
    a = np.abs(np.frombuffer(res.stdout, dtype=np.float32))
    idx = np.flatnonzero(a > 0.1)
    assert idx.size, "no beep found"
    return start + idx[0] / 48000


def test_flash_and_beep_together(fixtures):
    out, meta = fixtures
    f = meta["flash_beep"]
    path = out / f["file"]
    fps, w, h = meta["fps"], meta["width"], meta["height"]
    n_flash = round(f["event_length_s"] * fps)

    def frame(n: int) -> np.ndarray:  # seek half a frame early so frame n is the first kept
        return frame_rgb(path, (n - 0.5) / fps, w, h)

    for t in f["events_s"]:
        first = round(t * fps)
        assert frame(first - 1).mean() < 30
        assert frame(first).mean() > 200
        assert frame(first + n_flash - 1).mean() > 200
        assert frame(first + n_flash).mean() < 30
        assert abs(beep_onset(path, t) - t) < 0.005
        assert audio_rms(path, t + 0.01, 0.08) > 0.3
        assert audio_rms(path, t + f["event_length_s"] + 0.02, 0.2) < 0.01
        assert audio_rms(path, t - 0.5, 0.3) < 0.01


def test_facecam_moves_at_layout_change(fixtures):
    out, meta = fixtures
    f = meta["facecam_layout"]
    path = out / f["file"]

    def region(img, box):
        return img[box["y"] : box["y"] + box["h"], box["x"] : box["x"] + box["w"]]

    before = frame_rgb(path, f["layout_change_s"] - 5, meta["width"], meta["height"])
    after = frame_rgb(path, f["layout_change_s"] + 5, meta["width"], meta["height"])
    # smptebars is time-invariant: the facecam box is identical wherever it is.
    cam_before = region(before, f["facecam_before"])
    cam_after = region(after, f["facecam_after"])
    assert np.abs(cam_before - cam_after).mean() < 5
    # The facecam left its old place and was not there before.
    assert np.abs(region(after, f["facecam_before"]) - cam_before).mean() > 20
    assert np.abs(region(before, f["facecam_after"]) - cam_before).mean() > 20
