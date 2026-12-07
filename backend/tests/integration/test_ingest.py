"""The ingest stage through the worker: T14 (rejected before download) and T15 (chat may fail).

yt-dlp and chat are faked (no network); ffmpeg/ffprobe are real, on tiny
generated files.
"""

import json
import shutil
import subprocess
import threading
from collections import namedtuple
from pathlib import Path

import pytest
from sqlmodel import select

from app import db, jobs, media, proc
from app.files import sha256_file
from app.ingest_stage import IngestStage, chat_status, request_ingest
from app.media import ChatMessage, ChatUnavailable
from app.models import Asset, Job, Vod
from app.worker import Worker
from tests.dbutil import migrated_engine
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

URL = "https://www.twitch.tv/videos/2947333708"
DURATION_S = 3


@pytest.fixture(scope="module")
def media_files(tmp_path_factory):
    d = tmp_path_factory.mktemp("ingest_media")
    audio = d / "audio_only.mp4"
    video = d / "lowest.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", f"sine=f=440:d={DURATION_S}",
                    "-c:a", "aac", "-b:a", "64k", str(audio)], check=True, timeout=60)
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", f"testsrc2=s=284x160:r=30:d={DURATION_S}",
                    "-f", "lavfi", "-i", f"sine=f=880:d={DURATION_S}", "-shortest",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "64k", str(video)],
                   check=True, timeout=60)
    return {"audio": audio, "video": video}


def twitch_info(**over):
    info = {
        "extractor_key": "TwitchVod", "id": "v2947333708", "title": "stream",
        "webpage_url": URL, "original_url": URL, "live_status": "was_live", "duration": DURATION_S,
        "formats": [
            {"format_id": "Audio_Only", "vcodec": "none", "acodec": "mp4a.40.2", "tbr": 160, "ext": "mp4"},
            {"format_id": "160p30", "vcodec": "avc1", "acodec": "mp4a.40.2", "height": 160, "tbr": 300, "ext": "mp4"},
            {"format_id": "1080p60", "vcodec": "avc1", "acodec": "mp4a.40.2", "height": 1080, "tbr": 6000, "ext": "mp4"},
        ],
    }
    info.update(over)
    return info


class FakeYtDlp:
    """Stands in for yt-dlp (no network); anything else (ffmpeg) really runs."""

    def __init__(self, info, files, *, download_stderr=None):
        self.info = info
        self.files = files
        self.download_stderr = download_stderr
        self.calls: list[list[str]] = []

    @property
    def ytdlp_calls(self):
        return [a for a in self.calls if a[1:3] == ["-m", "yt_dlp"]]

    @property
    def downloads(self):
        return [a for a in self.ytdlp_calls if "--load-info-json" in a]

    def __call__(self, argv, *, timeout_s=None):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        self.calls.append(argv)
        if argv[1:3] != ["-m", "yt_dlp"]:
            return proc.run(argv, timeout_s=timeout_s)
        for flag in ("--ignore-config", "--no-cookies", "--no-cookies-from-browser"):
            assert flag in argv
        if "--dump-single-json" in argv:
            return proc.Completed(0, json.dumps(self.info), "")
        assert "--load-info-json" in argv
        if self.download_stderr is not None:
            return proc.Completed(1, "", self.download_stderr)
        fmt = argv[argv.index("-f") + 1]
        out = Path(argv[argv.index("-o") + 1].replace("%(ext)s", "mp4"))
        shutil.copyfile(self.files["audio" if fmt == "Audio_Only" else "video"], out)
        return proc.Completed(0, f"{out}\n", "")


class FakeChat:
    def __init__(self, messages=None, error=None):
        self.messages = messages
        self.error = error
        self.calls = []

    def fetch(self, video_id, *, cancel):
        self.calls.append(video_id)
        if self.error is not None:
            raise self.error
        return self.messages


def run_ingest(tmp_path, ytdlp, chat, *, reserve=0, url=URL):
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        vod_id, job_id = request_ingest(s, url)
    stage = IngestStage(chat=chat, run=ytdlp, disk_reserve_bytes=reserve)
    with Worker(data, stages={"ingest": stage}, heartbeat_s=0.2) as w:
        assert w.run_once()
    s = db.session(engine)
    return data, s, s.get(Vod, vod_id), s.get(Job, job_id)


def test_ingest_audio_only_with_chat(tmp_path, media_files):
    ytdlp = FakeYtDlp(twitch_info(), media_files)
    chat = FakeChat([ChatMessage(500, "first"), ChatMessage(2500, "{\\b1}not a tag", "nightbot")])
    data, s, vod, job = run_ingest(tmp_path, ytdlp, chat)

    assert job.status == "succeeded", job.error_message
    assert (vod.state, vod.platform) == ("ready", "twitch")
    assert abs(vod.duration_ms - DURATION_S * 1000) <= 100  # from the probe, not yt-dlp's whole seconds
    assert ytdlp.downloads[0][ytdlp.downloads[0].index("-f") + 1] == "Audio_Only"
    assert chat.calls == ["2947333708"]

    audio = s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind == "audio")).one()
    path = data / audio.relative_path
    assert audio.relative_path == f"media/{vod.id}/audio/{audio.id}.m4a"
    assert sha256_file(path) == audio.sha256 and path.stat().st_size == audio.size_bytes
    info = media.probe_audio(path)
    assert info.codec == "aac" and abs(info.duration_s - DURATION_S) < 0.1
    meta = json.loads(audio.metadata_json)
    assert meta["source"] == "audio_only" and meta["chat"]["available"] is True

    chat_asset = s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind == "chat")).one()
    assert chat_asset.relative_path == f"media/{vod.id}/chat/{chat_asset.id}.json"
    body = json.loads((data / chat_asset.relative_path).read_text())
    assert body["messages"] == [{"t_ms": 500, "text": "first", "author": None},
                                {"t_ms": 2500, "text": "{\\b1}not a tag", "author": "nightbot"}]
    assert sha256_file(data / chat_asset.relative_path) == chat_asset.sha256
    assert chat_status(s, vod.id)["available"] is True
    assert not (data / "tmp" / str(job.id)).exists()


def test_t15_chat_failure_continues(tmp_path, media_files):
    ytdlp = FakeYtDlp(twitch_info(), media_files)
    chat = FakeChat(error=ChatUnavailable("Twitch returned errors: failed integrity check"))
    data, s, vod, job = run_ingest(tmp_path, ytdlp, chat)

    assert job.status == "succeeded", job.error_message
    assert vod.state == "ready"
    assets = s.exec(select(Asset).where(Asset.vod_id == vod.id)).all()
    assert [a.kind for a in assets] == ["audio"]  # no chat asset, not an empty one
    status = chat_status(s, vod.id)
    assert status == {"available": False, "reason": "Twitch returned errors: failed integrity check"}
    assert not list((data / "media" / vod.id).glob("chat/*"))


def test_fallback_lowest_video_extracts_audio(tmp_path, media_files):
    info = twitch_info()
    info["formats"] = [f for f in info["formats"] if f["format_id"] != "Audio_Only"]
    ytdlp = FakeYtDlp(info, media_files)
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]))

    assert job.status == "succeeded", job.error_message
    assert ytdlp.downloads[0][ytdlp.downloads[0].index("-f") + 1] == "160p30"
    audio = s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind == "audio")).one()
    assert json.loads(audio.metadata_json)["source"] == "lowest_video"
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "json",
                          str(data / audio.relative_path)], capture_output=True, text=True, check=True)
    assert [st["codec_type"] for st in json.loads(out.stdout)["streams"]] == ["audio"]
    # Empty chat is available with zero messages, not missing.
    assert chat_status(s, vod.id) == {"available": True, "reason": None,
                                      "asset_id": json.loads(audio.metadata_json)["chat"]["asset_id"],
                                      "messages": 0}


@pytest.mark.parametrize("over", [
    {"webpage_url": "https://evil.example/videos/2947333708"},
    {"webpage_url": "https://www.twitch.tv/videos/1"},
    {"original_url": "https://127.0.0.1/videos/2947333708"},
    {"extractor_key": "Generic"},
])
def test_t14_off_list_redirect_rejected_before_download(tmp_path, media_files, over):
    ytdlp = FakeYtDlp(twitch_info(**over), media_files)
    chat = FakeChat([])
    data, s, vod, job = run_ingest(tmp_path, ytdlp, chat)

    assert (job.status, job.error_code) == ("failed", "url_rejected")
    assert "url_redirect" in job.error_message
    assert ytdlp.downloads == [] and chat.calls == []
    assert vod.state == "failed"
    assert s.exec(select(Asset)).all() == []
    assert not (data / "media").exists() or not any((data / "media").rglob("*.*"))


def test_disk_check_fails_before_download(tmp_path, media_files, monkeypatch):
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(media.shutil, "disk_usage", lambda p: Usage(10 * 1024**3, 0, 1024**3))
    ytdlp = FakeYtDlp(twitch_info(), media_files)
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]), reserve=media.DISK_RESERVE_BYTES)

    assert (job.status, job.error_code) == ("failed", "disk_space")
    assert "reserve" in job.error_message
    assert ytdlp.downloads == []
    assert vod.state == "failed"
    assert s.exec(select(Job).where(Job.id != job.id)).all() == []  # no automatic retry


def test_transient_download_error_retries_and_keeps_importing(tmp_path, media_files):
    ytdlp = FakeYtDlp(twitch_info(), media_files, download_stderr="ERROR: HTTP Error 503: Service Unavailable")
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]))

    assert (job.status, job.error_code) == ("failed", "download_failed")
    retry = s.exec(select(Job).where(Job.id != job.id)).one()
    assert (retry.status, retry.attempt, retry.vod_id) == ("pending", 2, vod.id)
    assert vod.state == "importing"


def test_short_audio_is_incomplete(tmp_path, media_files):
    ytdlp = FakeYtDlp(twitch_info(duration=60), media_files)
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]))
    assert (job.status, job.error_code) == ("failed", "audio_incomplete")
    assert s.exec(select(Asset)).all() == []


def test_corrupt_audio_fails_decode_check(tmp_path, media_files):
    # Same duration in the container, but the middle of the stream is garbage.
    bad = tmp_path / "corrupt.mp4"
    raw = bytearray(media_files["audio"].read_bytes())
    mdat = raw.find(b"mdat")
    assert mdat > 0
    for i in range(mdat + 200, min(len(raw) - 200, mdat + 6000)):
        raw[i] = 0xFF
    bad.write_bytes(bytes(raw))
    ytdlp = FakeYtDlp(twitch_info(), {**media_files, "audio": bad})
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]))
    assert (job.status, job.error_code) == ("failed", "audio_invalid")
    assert s.exec(select(Asset)).all() == []
    assert vod.state == "importing"  # transient: a retry downloads again


def test_live_vod_refused(tmp_path, media_files):
    ytdlp = FakeYtDlp(twitch_info(live_status="is_live"), media_files)
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]))
    assert (job.status, job.error_code) == ("failed", "vod_live")
    assert ytdlp.downloads == []


def test_manual_retry_of_failed_ingest_reopens_vod(tmp_path, media_files):
    ytdlp = FakeYtDlp(twitch_info(live_status="is_live"), media_files)
    data, s, vod, job = run_ingest(tmp_path, ytdlp, FakeChat([]))
    assert vod.state == "failed"
    jobs.retry(s, job.id)
    assert s.get(Vod, vod.id, populate_existing=True).state == "importing"


def test_cancel_pending_ingest_fails_vod(tmp_path):
    engine = migrated_engine(tmp_path / "data")
    with db.session(engine) as s:
        vod_id, job_id = request_ingest(s, URL)
        assert jobs.request_cancel(s, job_id) == "cancelled"
        assert s.get(Vod, vod_id, populate_existing=True).state == "failed"


def test_cancel_during_chat_publishes_nothing(tmp_path, media_files):
    class CancelledChat:
        def fetch(self, video_id, *, cancel):
            raise proc.Cancelled("chat download cancelled")

    data, s, vod, job = run_ingest(tmp_path, FakeYtDlp(twitch_info(), media_files), CancelledChat())
    assert job.status == "cancelled"
    assert vod.state == "failed"
    assert s.exec(select(Asset)).all() == []


def test_recover_removes_unrecorded_ingest_files(tmp_path):
    data = tmp_path / "data"
    migrated_engine(data)
    orphan = data / "media" / "vod_x" / "audio" / "ast_0123456789abcdef.m4a"
    orphan.parent.mkdir(parents=True)
    orphan.write_bytes(b"x")
    other = data / "media" / "vod_x" / "audio" / "notes.txt"
    other.write_text("keep")
    with Worker(data, stages={}):
        pass
    assert not orphan.exists() and other.exists()
