"""T16 · ASR on windows: word times are in VOD time and inside their window (W2-A2).

Real ffmpeg cuts each window from a generated AAC "VOD"; a scripted backend
stands in for whisper.cpp (CI never runs a real ASR model).
"""

from __future__ import annotations

import subprocess
import threading
import wave
from pathlib import Path

import pytest

from app.analysis.asr import AsrError, FakeAsr, RawWord
from app.pipeline import WindowsTranscriber
from app.proc import Cancelled
from app.worker import JobContext

VOD_MS = 60_000
WINDOWS = [(5_000, 15_000), (20_000, 30_000), (50_000, VOD_MS)]


@pytest.fixture(scope="module")
def vod_audio(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("t16") / "audio.m4a"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={VOD_MS // 1000}",
                    "-ac", "2", "-ar", "48000", "-c:a", "aac", "-f", "mp4", str(out)], check=True)
    return out


def ctx_for(tmp_path: Path, cancel: threading.Event | None = None) -> JobContext:
    tmp = tmp_path / "job"
    tmp.mkdir()
    return JobContext(job=None, data_dir=tmp_path, tmp_dir=tmp, cancel=cancel or threading.Event(), engine=None)  # type: ignore[arg-type]


class Script:
    """A word each second of the window file, plus one in its last 500 ms; the 2nd window fails."""

    def __init__(self) -> None:
        self.files: list[tuple[int, int, int, int]] = []  # (rate, channels, width, ms) per call

    def __call__(self, wav: Path, duration_ms: int) -> list[RawWord]:
        with wave.open(str(wav)) as w:
            self.files.append((w.getframerate(), w.getnchannels(), w.getsampwidth(), duration_ms))
        if len(self.files) == 2:
            raise AsrError("model crashed on window 2")
        words = [RawWord(f"r{t}", t / 1000, (t + 300) / 1000) for t in range(0, 9_001, 1_000)]
        return [*words, RawWord("tail", 9.6, 9.9)]


def test_t16_words_are_in_vod_time_and_inside_their_window(tmp_path, vod_audio):
    script = Script()
    ctx = ctx_for(tmp_path)
    t = WindowsTranscriber(FakeAsr(script)).transcribe(ctx, vod_audio, WINDOWS, duration_ms=VOD_MS)

    # One ASR call per window, each on its own 16 kHz mono 16-bit WAV of the window's length.
    assert len(script.files) == 3
    for (rate, ch, width, ms), (a, b) in zip(script.files, WINDOWS):
        assert (rate, ch, width) == (16_000, 1, 2)
        assert abs(ms - (b - a)) <= 50
    assert list(ctx.tmp_dir.glob("*.wav")) == []  # cut files are removed

    # The failing window is failed with its reason; the others are transcribed.
    assert [(w.start_ms, w.end_ms) for w in t.windows] == [WINDOWS[0], WINDOWS[2]]
    assert [(f.start_ms, f.end_ms) for f in t.failed] == [WINDOWS[1]]
    assert "model crashed on window 2" in t.failed[0].error

    # Every word is in VOD time (window start + file time) and inside its window.
    for w in t.words:
        a, b = next((a, b) for a, b in WINDOWS if a <= w.start_ms < b)
        assert (a, b) != WINDOWS[1]
        assert a <= w.start_ms <= w.end_ms <= b
        if w.text.startswith("r"):
            assert w.start_ms == a + int(w.text[1:])

    # Window-tail rule: the cut-off window loses its last-500-ms word; the one at the VOD end keeps it.
    tails = [w.start_ms for w in t.words if w.text == "tail"]
    assert tails == [50_000 + 9_600]
    assert sum(1 for w in t.words if WINDOWS[0][0] <= w.start_ms < WINDOWS[0][1]) == 10


def test_identity_is_the_backends(tmp_path):
    from app.analysis.asr import WhisperCppAsr

    assert WindowsTranscriber(WhisperCppAsr(dtw=False)).identity() == {
        "backend": "whisper.cpp", "model": "large-v3-turbo", "language": "en", "dtw": False}
    assert WindowsTranscriber(FakeAsr()).identity() == {"backend": "fake", "model": "fake-1"}


def test_cut_failure_fails_only_that_window(tmp_path, vod_audio):
    t = WindowsTranscriber(FakeAsr(lambda wav, ms: [])).transcribe(
        ctx_for(tmp_path), vod_audio, [(0, 5_000), (70_000, 80_000)], duration_ms=VOD_MS)
    assert [(w.start_ms, w.end_ms) for w in t.windows] == [(0, 5_000)]
    assert [(f.start_ms, f.end_ms) for f in t.failed] == [(70_000, 80_000)]  # past the audio: empty cut


def test_cancel_is_not_turned_into_a_failed_window(tmp_path, vod_audio):
    ev = threading.Event()
    ev.set()
    with pytest.raises(Cancelled):
        WindowsTranscriber(FakeAsr()).transcribe(ctx_for(tmp_path, ev), vod_audio, [(0, 5_000)], duration_ms=VOD_MS)
