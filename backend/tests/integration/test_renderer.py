"""W1-R1: real renders of the W1-F1 fixtures (T06, T07, crop mapping, timestamp seeking)."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from app.media import probe
from app.renderer import RenderError, render
from tests.integration.conftest import HAVE_FFMPEG
from tests.specs import make_spec, preset_layers

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

PRESETS = ["stacked-facecam", "talking-head", "safe-fit-blur"]
W, H, FPS = 1080, 1920, 30


def decode(path: Path, *, scale: tuple[int, int] = (W, H), t: float | None = None, frames: int | None = None):
    """Decoded RGB frames, shape (n, h, w, 3)."""
    argv = ["ffmpeg", "-v", "error"]
    if t is not None:
        argv += ["-ss", f"{t}"]
    argv += ["-i", str(path)]
    if frames is not None:
        argv += ["-frames:v", str(frames)]
    argv += ["-vf", f"scale={scale[0]}:{scale[1]}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    res = subprocess.run(argv, check=True, capture_output=True, timeout=120)
    return np.frombuffer(res.stdout, dtype=np.uint8).reshape(-1, scale[1], scale[0], 3).astype(int)


def decode_audio(path: Path) -> np.ndarray:
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
        check=True, capture_output=True, timeout=120,
    )
    return np.frombuffer(res.stdout, dtype=np.float32)


def assert_valid_output(path: Path, frames: int) -> None:
    info = probe(path, count_frames=True)
    assert info.video_codec == "h264"
    assert info.audio_codec == "aac"
    assert (info.width, info.height) == (W, H)
    assert info.frame_rate == FPS
    assert info.video_frames == frames
    # Audio is exactly as long as the video (1600 samples per frame at 48 kHz),
    # allowing for one AAC frame of encoder padding.
    samples = decode_audio(path).size
    assert abs(samples - frames * 1600) <= 1024, (samples, frames * 1600)
    res = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0 and res.stderr.strip() == "", res.stderr


def close(rgb, expected, tol=45) -> bool:
    return bool(np.all(np.abs(np.asarray(rgb) - np.asarray(expected)) < tol))


@pytest.fixture(scope="module")
def bars_renders(fixtures, tmp_path_factory) -> dict[str, Path]:
    """T06: the 10 s bars fixture rendered once per preset."""
    out, meta = fixtures
    paths = {}
    for preset in PRESETS:
        work = tmp_path_factory.mktemp(preset)
        result = render(make_spec(preset, [(0, 10_000)]), out / meta["bars"]["file"], work)
        paths[preset] = result.video_path
    return paths


@pytest.mark.parametrize("preset", PRESETS)
def test_t06_ten_second_render_per_preset(bars_renders, preset):
    path = bars_renders[preset]
    assert_valid_output(path, 300)
    # Only the published file and its command remain: no partial output.
    assert sorted(p.name for p in path.parent.iterdir()) == ["command.json", "video.mp4"]


def test_t07_blurred_safe_fit_has_picture_top_and_bottom(bars_renders):
    path = bars_renders["safe-fit-blur"]
    for t in (1.0, 5.0, 9.0):
        [img] = decode(path, t=t, frames=1)
        for band in (img[:100], img[-100:]):
            # Not one flat colour: real variation across the band.
            assert band.reshape(-1, 3).std(axis=0).max() > 8, t
            # And it is the blurred fill, not sharp picture: the bars' hard edges are smeared.
            assert np.abs(np.diff(band, axis=1)).max() < 60, t
        # The strip in the middle stays sharp.
        assert np.abs(np.diff(img[700:1200], axis=1)).max() > 150


def test_stacked_maps_face_and_gameplay_crops(bars_renders):
    [img] = decode(bars_renders["stacked-facecam"], t=1.0, frames=1)
    # Face slot (0-730): the face crop holds part of the blue bottom-right corner marker.
    assert close(img[600, 800], (0, 0, 255))
    # Gameplay slot (730-1920): the four quadrant markers at the crop's edges.
    assert close(img[1027, 30], (0, 0, 0))
    assert close(img[1027, 1040], (255, 255, 0))
    assert close(img[1622, 30], (255, 0, 255))
    assert close(img[1622, 1040], (0, 255, 255))


def test_safe_fit_strip_maps_the_whole_source(bars_renders):
    [img] = decode(bars_renders["safe-fit-blur"], t=1.0, frames=1)
    # Source scaled by 0.5625 into a strip at y=656.
    assert close(img[808, 810], (255, 255, 0))  # q_top_right at (1440, 270)
    assert close(img[1111, 270], (255, 0, 255))  # q_bottom_left at (480, 810)


def test_talking_head_maps_its_crop_to_the_full_frame(fixtures, tmp_path):
    out, meta = fixtures
    # 96x170 crop centred on the cyan quadrant marker at (1440, 810).
    crop = {"x": 0.725, "y": 0.671296, "w": 0.05, "h": 0.157407}
    layers = [{**preset_layers("talking-head")[0], "source_crop": crop}]
    result = render(make_spec("talking-head", [(0, 1_000)], layers=layers), out / meta["bars"]["file"], tmp_path)
    assert_valid_output(result.video_path, 30)
    [img] = decode(result.video_path, t=0.5, frames=1)
    assert close(img[960, 540], (0, 255, 255))


def test_silent_source_gets_an_aac_track(fixtures, tmp_path):
    out, meta = fixtures
    spec = make_spec("safe-fit-blur", [(1_000, 3_000)], duration_ms=30_000)
    result = render(spec, out / meta["silent"]["file"], tmp_path)
    assert_valid_output(result.video_path, 60)
    assert np.abs(decode_audio(result.video_path)).max() == 0


@pytest.mark.parametrize("segment", [(0, 1_000), (0, 2_000), (500, 2_900)])
def test_short_all_silent_audio_is_normalized_to_silence(fixtures, tmp_path, segment):
    # The flash fixture's audio is digital silence before the first beep at 3 s.
    # (The single-pass loudnorm used before W4-A1 turned short silence into NaN,
    # which the AAC encoder refused; silence now gets no gain at all.)
    out, meta = fixtures
    spec = make_spec("talking-head", [segment], duration_ms=15_000)
    result = render(spec, out / meta["flash_beep"]["file"], tmp_path)
    assert_valid_output(result.video_path, (segment[1] - segment[0]) * 30 // 1000)
    assert np.abs(decode_audio(result.video_path)).max() == 0


def test_normalize_keeps_a_loud_tone(fixtures, tmp_path):
    out, meta = fixtures
    spec = make_spec("talking-head", [(2_000, 4_000)], duration_ms=15_000)  # beep at 3.0-3.1 s
    result = render(spec, out / meta["flash_beep"]["file"], tmp_path)
    audio = decode_audio(result.video_path)
    assert np.isfinite(audio).all() and np.abs(audio).max() > 0.1


@pytest.fixture(scope="module")
def section(fixtures, tmp_path_factory) -> Path:
    """flash_beep.mp4 cut like a yt-dlp section: content starts 1 s into the requested range.

    Its pts keep the gap (video starts at 1.0 s, audio at ~0.98 s), as section files do.
    The file is treated as a section requested at VOD 100 s, so the flash at file 3.0 s
    is at VOD 103.0 s.
    """
    out, meta = fixtures
    path = tmp_path_factory.mktemp("section") / "section.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(out / meta["flash_beep"]["file"]), "-copyts",
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000",
         str(path)],
        check=True, capture_output=True, timeout=120,
    )
    info = probe(path)
    assert info.video_start_s == pytest.approx(1.0, abs=0.02)
    return path


def flash_frames(path: Path) -> list[int]:
    frames = decode(path, scale=(54, 96))
    return [i for i, f in enumerate(frames) if f.mean() > 128]


def beep_onset_s(path: Path) -> float:
    a = np.abs(decode_audio(path))
    return float(np.flatnonzero(a > 0.25 * a.max())[0] / 48000)


def test_section_file_is_seeked_by_timestamp(section, tmp_path):
    spec = make_spec("talking-head", [(102_000, 104_000)], offset_ms=100_000, duration_ms=14_000)
    result = render(spec, section, tmp_path)
    assert_valid_output(result.video_path, 60)
    # VOD 103.0 s is output 1.0 s: frames 30-32 white (100 ms flash at 30 fps).
    assert flash_frames(result.video_path) == [30, 31, 32]
    assert abs(beep_onset_s(result.video_path) - 1.0) < 1 / FPS


def test_segments_concatenate_in_order(section, tmp_path):
    # 1.0 s, then 0.5 s from 102.9 s: the flash at 103.0 s lands at output 1.1 s = frame 33.
    spec = make_spec("stacked-facecam", [(101_500, 102_500), (102_900, 103_400)], offset_ms=100_000,
                     duration_ms=14_000)
    result = render(spec, section, tmp_path)
    assert_valid_output(result.video_path, 45)
    assert flash_frames(result.video_path) == [33, 34, 35]
    assert abs(beep_onset_s(result.video_path) - 1.1) < 1 / FPS


def test_segment_before_section_content_fails_before_rendering(section, tmp_path):
    spec = make_spec("talking-head", [(100_200, 102_000)], offset_ms=100_000, duration_ms=14_000)
    with pytest.raises(RenderError):
        render(spec, section, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_missing_source_fails_explicitly(tmp_path):
    with pytest.raises(RenderError, match="missing"):
        render(make_spec("talking-head", [(0, 1_000)]), tmp_path / "nope.mp4", tmp_path / "work")
