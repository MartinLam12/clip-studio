"""W3-S1: loudness bins from a real audio file through ffmpeg (argv only)."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest

from app import proc
from app.analysis import signals as sig

from .conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not installed")


def test_decode_then_loudness_finds_the_loud_bin(tmp_path) -> None:
    # 40 s AAC: quiet tone, with a loud 5 s burst at [20, 25) s.
    src = tmp_path / "a.m4a"
    expr = "if(between(t,20,25),0.6,0.02)*sin(2*PI*330*t)"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc='{expr}':s=48000:d=40", "-c:a", "aac", "-b:a", "128k", str(src)],
                   check=True, timeout=60)
    wav = tmp_path / "audio16k.wav"
    sig.decode_pcm16k(proc.run, src, wav, timeout_s=60)
    db = sig.loudness_bins(wav, 40_000)
    assert len(db) == 8
    assert np.isfinite(db).all()
    assert int(np.argmax(db)) == 4
    assert db[4] - np.median(db) > 25  # 0.6 vs 0.02 is ~29.5 dB

    s = sig.compute_signals(40_000, audio_db=db, chat_times_ms=None)
    assert s.audio.active
    z = np.where(s.audio.mask, s.audio.values, -np.inf)
    assert int(np.argmax(z)) == 4


def test_decode_failure_is_an_error(tmp_path) -> None:
    bad = tmp_path / "bad.m4a"
    bad.write_bytes(b"not audio")
    with pytest.raises(sig.SignalsError):
        sig.decode_pcm16k(proc.run, bad, tmp_path / "out.wav", timeout_s=30)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad.m4a"]  # no partial or .part file
