"""Regression: a clip ending at the VOD end, where the video stops before the audio.

gen_02e7f3b8f659288a clip #12 (VOD 2949545691): the VOD length is the probed
audio, 10 552 469 ms; Twitch's video stopped at 10 552 082 ms, so packaging
failed with "fetched section has video from ... to 10552082 ms; the clip needs
10532469-10552469 ms". Now the clip ends where the video does, with a warning.
"""

from __future__ import annotations

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db
from app.main import create_app
from app.media import probe_audio
from app.models import ClipSpecRow, Vod
from app.pipeline import END_CLAMPED, _Video
from tests.fakes import URL, fake_stages
from tests.integration.conftest import HAVE_FFMPEG
from tests.integration.test_manual_pipeline import run_worker

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
AUDIO_TAIL_S = 0.4  # how far the audio runs past the video (387 ms on the real VOD)


@pytest.fixture(scope="module")
def short_video_media(fixtures, tmp_path_factory):
    fx_dir, fx = fixtures
    video = fx_dir / fx["facecam_layout"]["file"]
    audio = tmp_path_factory.mktemp("vod_end") / "audio_only.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(video), "-map", "0:a:0",
                    "-af", f"apad=pad_dur={AUDIO_TAIL_S}", "-c:a", "aac", str(audio)], check=True, timeout=60)
    return {"video": video, "audio": audio}


def test_clip_at_the_vod_end_is_cut_to_the_video_end_with_a_warning(short_video_media, tmp_path):
    vod_ms = round(probe_audio(short_video_media["audio"]).duration_s * 1000)  # what ingest stores
    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        gen_id = client.post("/generations", json={
            "source_url": URL, "permission_confirmed": True, "mode": "manual",
            "intervals": [{"start_ms": vod_ms - 12_000, "end_ms": vod_ms}]},
            headers={"Idempotency-Key": "vod-end"}).json()["generation_id"]
        _, stages = fake_stages(short_video_media)
        run_worker(data, stages)
        [clip] = client.get(f"/generations/{gen_id}/clips").json()["clips"]

    assert clip["status"] != "failed", clip
    [warn] = [w for w in clip["warnings"] if w["code"] == END_CLAMPED]
    assert "ms before its audio" in warn["message"]
    with db.session(db.make_engine(data / "app.db")) as s:
        vod = s.exec(select(Vod)).one()
        assert vod.duration_ms == vod_ms  # the VOD length is the probed audio, not yt-dlp's 60 s
        spec = json.loads(s.exec(select(ClipSpecRow)).one().spec_json)
    [seg] = spec["segments"]
    # Ends where the video stops: ~0.4 s before the audio, never past it, and keeps its start.
    assert seg["source_in_ms"] == vod_ms - 12_000
    assert vod_ms - 600 <= seg["source_out_ms"] <= vod_ms - 300


def video(offset_ms=0, start=0, end=60_000) -> _Video:
    return _Video("ast", "s" * 64, offset_ms, {"video_start_ms": start, "video_end_ms": end})


@pytest.mark.parametrize(("start", "end", "vod", "expected"), [
    (40_000, 60_400, 60_400, 60_000),   # the real case: ends at the VOD end, video 400 ms short
    (40_000, 60_900, 61_000, 60_000),   # within 1 s of the VOD end
    (40_000, 59_900, 61_000, None),     # more than 1 s before the VOD end: a real gap, still an error
    (40_000, 60_400, None, None),       # VOD length unknown
    (55_000, 60_400, 60_400, None),     # would be shorter than 10 s
    (40_000, 60_000, 60_400, None),     # already covered: nothing to clamp
    (40_000, 61_000, 60_400, None),     # past the VOD end: the interval itself is wrong
])
def test_clamped_end_rule(start, end, vod, expected):
    assert video().clamped_end(start, end, vod) == expected


def test_clamp_needs_the_video_to_cover_the_start():
    assert video(start=45_000).clamped_end(40_000, 60_400, 60_400) is None
