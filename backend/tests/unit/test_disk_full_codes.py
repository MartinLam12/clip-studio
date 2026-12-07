"""T44 (unit part): disk-full is recognised and is never a transient error."""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from app import media, proc
from app.worker import disk_full_error, is_disk_full

ENOSPC_STDERR = "ERROR: unable to write data: [Errno 28] No space left on device"


@pytest.mark.parametrize("text,expected", [
    ("[out#0/mp4] Error writing trailer: No space left on device", True),
    ("write failed: Disk quota exceeded", True),
    ("HTTP Error 503: Service Unavailable", False),
    ("", False),
])
def test_says_disk_full(text, expected):
    assert proc.says_disk_full(text) is expected


def test_is_disk_full_errnos():
    assert is_disk_full(OSError(errno.ENOSPC, "No space left on device"))
    assert is_disk_full(OSError(errno.EDQUOT, "Disk quota exceeded"))
    assert not is_disk_full(OSError(errno.EACCES, "Permission denied"))
    assert not is_disk_full(ValueError("no space"))


def test_disk_full_error_is_clear_and_not_transient():
    e = disk_full_error("export", "[Errno 28] No space left on device")
    assert e.code == "disk_full" and not e.transient
    assert "disk is full" in e.message and "export" in e.message and "retry" in e.message


def test_ytdlp_disk_full_is_not_transient():
    # "timed out" would otherwise mark it transient; disk-full wins.
    res = proc.Completed(returncode=1, stdout="", stderr=f"fragment timed out\n{ENOSPC_STDERR}")
    e = media._ytdlp_error("download", res)
    assert e.code == "disk_full" and not e.transient and "disk is full" in e.message


def test_extract_audio_disk_full(tmp_path: Path):
    def run(argv, **kw):
        return proc.Completed(returncode=1, stdout="", stderr="Error writing trailer: No space left on device")

    with pytest.raises(media.MediaError) as info:
        media.extract_audio(run, tmp_path / "in.mp4", tmp_path / "out.m4a", timeout_s=5)
    assert info.value.code == "disk_full" and not info.value.transient


class _Ctx:
    """Just enough JobContext for the pipeline helpers: a runner and a tmp dir."""

    def __init__(self, tmp_dir: Path, run):
        self.tmp_dir, self._run, self.data_dir = tmp_dir, run, tmp_dir
        self.cancel = None

    def run(self, argv, *, timeout_s=None):
        return self._run(argv, timeout_s=timeout_s)


def _full_disk_ffmpeg(argv, **kw):
    return proc.Completed(returncode=1, stdout="", stderr="Error opening output: No space left on device")


def test_cut_window_disk_full_stops_the_job(tmp_path: Path):
    from app.pipeline import cut_window
    from app.worker import JobError

    with pytest.raises(JobError) as info:
        cut_window(_Ctx(tmp_path, _full_disk_ffmpeg), tmp_path / "a.m4a", 0, 1000, tmp_path / "w.wav")
    assert info.value.code == "disk_full" and not info.value.transient


def test_transcribe_windows_does_not_hide_disk_full_as_asr_warning(tmp_path: Path):
    """A full disk while cutting windows fails the job; it is never cached as a captionless window."""
    from app.pipeline import WindowsTranscriber
    from app.worker import JobError

    class NeverCalled:
        name, model = "fake", "fake"

        def transcribe(self, *a, **kw):
            raise AssertionError("ASR must not run")

    t = WindowsTranscriber(NeverCalled())
    with pytest.raises(JobError) as info:
        t.transcribe(_Ctx(tmp_path, _full_disk_ffmpeg), tmp_path / "a.m4a", [(0, 1000)], duration_ms=1000)
    assert info.value.code == "disk_full"


def test_section_download_disk_full_is_not_transient(tmp_path: Path):
    from app.models import Vod
    from app.pipeline import YtDlpSections
    from tests.fakes import URL, FakeYtDlp

    fake = FakeYtDlp({"video": tmp_path / "v.mp4", "audio": tmp_path / "a.m4a"})

    def run(argv, *, timeout_s=None):
        if "--download-sections" in argv:
            return proc.Completed(1, "", "ERROR: unable to write data: [Errno 28] No space left on device")
        return fake(argv, timeout_s=timeout_s)

    vod = Vod(id="vod_x", source_url=URL, platform="twitch", state="ready")
    with pytest.raises(media.MediaError) as info:
        YtDlpSections(run=run, disk_reserve_bytes=0).fetch(_Ctx(tmp_path, run), vod, 0, 10_000, tmp_path)
    assert info.value.code == "disk_full" and not info.value.transient
