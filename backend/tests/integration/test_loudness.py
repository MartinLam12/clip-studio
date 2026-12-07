"""W4-A1: rendered clips measure -14 ±1 LUFS integrated with a true peak <= -1 dBTP.

docs/SPEC.md "Layout and visual style > Audio". Every case renders through
``render()`` and measures the published MP4 (after AAC encoding) with ffmpeg's
EBU R128 meter, parsed here independently of the app's own parser.
"""

import json
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from app.renderer import render
from tests.integration.conftest import HAVE_FFMPEG
from tests.integration.test_renderer import assert_valid_output, beep_onset_s, decode_audio, flash_frames
from tests.specs import make_spec, with_source_gain

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

TARGET_LUFS = -14.0
TOLERANCE_LU = 1.0
MAX_TRUE_PEAK = -1.0


def loudness(path: Path) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) of a file's audio."""
    res = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", str(path), "-vn",
                          "-af", "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    summary = res.stderr[res.stderr.rindex("Summary:"):]
    i = re.search(r"I:\s+(\S+) LUFS", summary).group(1)
    tp = re.search(r"Peak:\s+(\S+) dBFS", summary).group(1)
    return float(i), float(tp)


def assert_on_target(path: Path) -> tuple[float, float]:
    i, tp = loudness(path)
    assert abs(i - TARGET_LUFS) <= TOLERANCE_LU, f"integrated {i} LUFS"
    assert tp <= MAX_TRUE_PEAK, f"true peak {tp} dBTP"
    return i, tp


def make_source(path: Path, audio_expr: str, seconds: int) -> Path:
    """A 1920x1080 60 fps source (the specs' canonical size) with a synthetic audio track."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"color=c=gray:size=1920x1080:rate=60:duration={seconds}",
         "-f", "lavfi", "-i", f"aevalsrc=exprs='{audio_expr}':sample_rate=48000:duration={seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(path)],
        check=True, capture_output=True, timeout=300,
    )
    return path


# (fixture key, segments, source duration ms, preset): every preset, every fixture with audio.
FIXTURE_CASES = [
    ("bars", [(0, 10_000)], 10_000, "stacked-facecam"),  # steady quiet tone, -21.8 LUFS
    ("flash_beep", [(0, 15_000)], 15_000, "talking-head"),  # three 100 ms beeps in silence
    ("facecam_layout", [(20_000, 40_000)], 60_000, "safe-fit-blur"),  # across the layout change
    ("facecam_layout", [(5_000, 12_000), (33_000, 45_000)], 60_000, "stacked-facecam"),  # a cut
    ("flash_beep", [(2_000, 14_000)], 15_000, "safe-fit-blur"),
]


@pytest.mark.parametrize("key, segments, duration_ms, preset", FIXTURE_CASES,
                         ids=[f"{c[0]}-{c[1][0][0]}-{c[3]}" for c in FIXTURE_CASES])
def test_rendered_fixture_clips_are_at_minus_14_lufs(fixtures, tmp_path, key, segments, duration_ms, preset):
    out, meta = fixtures
    spec = make_spec(preset, segments, duration_ms=duration_ms)
    result = render(spec, out / meta[key]["file"], tmp_path / "work")
    frames = sum(b - a for a, b in segments) * 30 // 1000
    assert_valid_output(result.video_path, frames)
    i, tp = assert_on_target(result.video_path)
    # What the renderer measured and recorded agrees with the independent meter.
    record = json.loads(result.command_path.read_text())["loudness"]
    assert record["target_lufs"] == -14 and record["on_target"] is True
    assert abs(record["pre_encode_lufs"] - i) <= 0.5 and record["gain_db"] is not None


@pytest.fixture(scope="module")
def hard_sources(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("loudness_sources")
    return {
        # Quiet noise-like bed (~-38 LUFS) with a full-scale 5 ms click every 2 s: reaching -14
        # needs ~+24 dB, so the clicks must be limited hard. One-pass loudnorm misses this.
        "quiet_peaky": make_source(
            d / "quiet_peaky.mp4",
            "0.02*sin(2*PI*220*t)*sin(2*PI*3*t)+0.02*sin(2*PI*1330*t)"
            "+0.99*lt(mod(t,2),0.005)*sin(2*PI*2000*t)", 20),
        # Hot, clipped square wave near 0 dBFS: must come down without overshoot.
        "hot": make_source(d / "hot.mp4", "0.98*sgn(sin(2*PI*150*t))", 12),
        # Speech-like bursts: 300 ms on, 200 ms off, rising and falling level.
        "bursts": make_source(
            d / "bursts.mp4",
            "(0.05+0.25*abs(sin(2*PI*0.1*t)))*lt(mod(t,0.5),0.3)*sin(2*PI*(180+40*sin(2*PI*5*t))*t)", 20),
    }


@pytest.mark.parametrize("name", ["quiet_peaky", "hot", "bursts"])
def test_hard_sources_are_at_minus_14_lufs(hard_sources, tmp_path, name):
    src = hard_sources[name]
    seconds = 20 if name != "hot" else 12
    spec = make_spec("talking-head", [(1_000, (seconds - 1) * 1000)], duration_ms=seconds * 1000)
    result = render(spec, src, tmp_path / "work")
    assert_on_target(result.video_path)
    assert np.isfinite(decode_audio(result.video_path)).all()


def test_source_gain_does_not_move_the_normalized_level(fixtures, tmp_path):
    out, meta = fixtures
    # +12 dB pushes the -21.8 LUFS tone to about -9.8 first.
    spec = with_source_gain(make_spec("talking-head", [(0, 10_000)]), 12.0)
    result = render(spec, out / meta["bars"]["file"], tmp_path / "work")
    assert_on_target(result.video_path)


def test_source_gain_applies_when_normalize_is_off(fixtures, tmp_path):
    out, meta = fixtures
    src = out / meta["bars"]["file"]
    spec = with_source_gain(make_spec("talking-head", [(0, 10_000)], normalize=False), -6.0)
    result = render(spec, src, tmp_path / "work")
    assert abs(loudness(result.video_path)[0] - (loudness(src)[0] - 6.0)) <= 0.3


def test_normalize_off_keeps_the_source_level(fixtures, tmp_path):
    out, meta = fixtures
    src = out / meta["bars"]["file"]
    spec = make_spec("talking-head", [(0, 10_000)], normalize=False)
    result = render(spec, src, tmp_path / "work")
    assert abs(loudness(result.video_path)[0] - loudness(src)[0]) <= 0.3
    assert json.loads(result.command_path.read_text())["loudness"] is None


def test_silent_audio_stays_silent(fixtures, tmp_path):
    # flash_beep is digital silence before its first beep at 3 s: no gain, no limiter, no noise.
    out, meta = fixtures
    spec = make_spec("talking-head", [(0, 2_900)], duration_ms=15_000)
    result = render(spec, out / meta["flash_beep"]["file"], tmp_path / "work")
    assert np.abs(decode_audio(result.video_path)).max() == 0
    record = json.loads(result.command_path.read_text())["loudness"]
    assert record["gain_db"] is None
    # Gated-out silence: ffmpeg reports -70 LUFS (or -inf), stored as null when not finite.
    assert record["input_lufs"] is None or record["input_lufs"] <= -70


def test_limiter_keeps_audio_in_sync_with_video(fixtures, tmp_path):
    # The limiter looks ahead 5 ms; its latency is compensated, so the beep stays on the flash.
    out, meta = fixtures
    spec = make_spec("talking-head", [(2_000, 8_000)], duration_ms=15_000)
    result = render(spec, out / meta["flash_beep"]["file"], tmp_path / "work")
    assert json.loads(result.command_path.read_text())["loudness"]["gain_db"] is not None
    assert flash_frames(result.video_path)[:3] == [30, 31, 32]  # flash at VOD 3.0 s
    assert abs(beep_onset_s(result.video_path) - 1.0) < 1 / 30
    # Sample-level: the same clip without the limiter starts its beep within 1 ms of this one,
    # so the 5 ms lookahead is compensated, not added as delay.
    plain = render(make_spec("talking-head", [(2_000, 8_000)], duration_ms=15_000, normalize=False),
                   out / meta["flash_beep"]["file"], tmp_path / "plain")
    assert abs(beep_onset_s(result.video_path) - beep_onset_s(plain.video_path)) < 0.001
