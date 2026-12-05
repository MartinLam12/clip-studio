"""Manual mode end to end through the API and the worker: T20 and T22.

docs/SPEC.md "Test plan":
  T20  Manual mode with 5 intervals; same request sent twice -> 5 clips; the
       second request returns the same generation.
  T22  One of 5 renders fails -> the other 4 export and appear in the gallery.

yt-dlp (metadata, audio, sections), chat and ASR are faked; ffmpeg, the
renderer and the exporter are real. The "VOD" is the 60 s facecam fixture;
a section download cuts it with ffmpeg so file pts start at the section start,
as Twitch section files do (VOD time = offset_ms + file pts).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import db, proc
from app.analysis.asr import AsrResult, AsrWord
from app.caption_words import Transcript
from app.export import ExportStage
from app.ingest_stage import IngestStage
from app.main import create_app
from app.media import ChatUnavailable, probe
from app.models import Asset, ClipSpecRow, Job
from app.pipeline import PackageStage, TranscribeStage, YtDlpSections
from app.render_stage import RenderStage
from app.worker import JobError, Worker
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

URL = "https://www.twitch.tv/videos/2947333708"
VOD_S = 60
FACE = {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278}  # the fixture's facecam before 30 s
GAME = {"x": 0.245, "y": 0.0, "w": 0.51, "h": 1.0}
# Five 2-2.5 s clips before the fixture's layout change at 30 s.
INTERVALS = [
    {"start_ms": 2_000, "end_ms": 4_000, "hook_text": "He did NOT see that coming"},
    {"start_ms": 6_000, "end_ms": 8_000},
    {"start_ms": 10_000, "end_ms": 12_500, "hook_text": "Chat was right {again}"},
    {"start_ms": 15_000, "end_ms": 17_000, "hook_text": "  "},
    {"start_ms": 20_000, "end_ms": 22_000, "hook_text": "Wait for it"},
]


@pytest.fixture(scope="module")
def vod_media(fixtures, tmp_path_factory):
    fx_dir, fx = fixtures
    video = fx_dir / fx["facecam_layout"]["file"]
    d = tmp_path_factory.mktemp("vod_media")
    audio = d / "audio_only.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(video), "-map", "0:a:0", "-c:a", "copy",
                    str(audio)], check=True, timeout=60)
    return {"video": video, "audio": audio}


def twitch_info():
    return {
        "extractor_key": "TwitchVod", "id": "v2947333708", "title": "stream", "webpage_url": URL,
        "original_url": URL, "live_status": "was_live", "duration": VOD_S,
        "formats": [
            {"format_id": "Audio_Only", "vcodec": "none", "acodec": "mp4a.40.2", "tbr": 160, "ext": "mp4"},
            {"format_id": "360p30", "vcodec": "avc1", "acodec": "mp4a.40.2", "height": 360, "fps": 30, "tbr": 700},
            {"format_id": "1080p60", "vcodec": "avc1", "acodec": "mp4a.40.2", "height": 1080, "fps": 60,
             "tbr": 6000},
        ],
    }


class FakeYtDlp:
    """yt-dlp without the network: metadata, the audio download and section downloads."""

    def __init__(self, media):
        self.media = media
        self.sections: list[tuple[str, str]] = []

    def __call__(self, argv, *, timeout_s=None):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        if argv[1:3] != ["-m", "yt_dlp"]:
            return proc.run(argv, timeout_s=timeout_s)
        for flag in ("--ignore-config", "--no-cookies", "--no-cookies-from-browser"):
            assert flag in argv
        if "--dump-single-json" in argv:
            return proc.Completed(0, json.dumps(twitch_info()), "")
        assert "--load-info-json" in argv
        fmt = argv[argv.index("-f") + 1]
        out = Path(argv[argv.index("-o") + 1].replace("%(ext)s", "mp4"))
        if "--download-sections" not in argv:
            assert fmt == "Audio_Only"
            shutil.copyfile(self.media["audio"], out)
            return proc.Completed(0, f"{out}\n", "")
        section = argv[argv.index("--download-sections") + 1]
        self.sections.append((fmt, section))
        a, b = (int(x) for x in section.lstrip("*").split("-"))
        res = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", str(a), "-t", str(b - a),
                              "-i", str(self.media["video"]), "-c:v", "libx264", "-preset", "ultrafast",
                              "-c:a", "aac", str(out)], capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, res.stderr
        return proc.Completed(0, f"{out}\n", "")


class NoChat:
    def fetch(self, video_id, *, cancel):
        raise ChatUnavailable("chat replay is off")


class FakeTranscriber:
    """A word every 400 ms in each window, in VOD time."""

    def __init__(self):
        self.calls: list[list[tuple[int, int]]] = []

    def identity(self):
        return {"backend": "fake", "model": "every-400ms"}

    def transcribe(self, ctx, audio_path, windows):
        assert audio_path.is_file()
        self.calls.append(list(windows))
        results = []
        for a, b in windows:
            words = tuple(AsrWord(text=f"w{t // 100}", start_ms=t - a, end_ms=t - a + 300)
                          for t in range(a - a % 400 + 400, b - 300, 400))
            results.append((a, b, AsrResult(words=words, backend="fake", model="every-400ms")))
        return Transcript.from_windows(results)


class FailingRender(RenderStage):
    def __init__(self, fail_clip: dict):
        self.fail_clip = fail_clip

    def run(self, ctx):
        if ctx.job.clip_id == self.fail_clip.get("id"):
            raise JobError("render_failed", "injected render failure")
        return super().run(ctx)


def run_worker(data: Path, stages: dict, max_jobs: int = 60) -> int:
    n = 0
    with Worker(data, stages=stages, heartbeat_s=0.5) as w:
        while w.run_once():
            n += 1
            assert n < max_jobs, "pipeline did not settle"
    return n


def stages_for(vod_media, *, transcriber=None, render=None):
    yt = FakeYtDlp(vod_media)
    return yt, {
        "ingest": IngestStage(chat=NoChat(), run=yt, disk_reserve_bytes=0),
        "transcribe": TranscribeStage(transcriber),
        "package": PackageStage(fetcher=YtDlpSections(run=yt, disk_reserve_bytes=0)),
        "render": render or RenderStage(),
        "export": ExportStage(),
    }


def body(**over):
    b = {"source_url": URL, "permission_confirmed": True, "mode": "manual", "intervals": INTERVALS}
    b.update(over)
    return b


@pytest.fixture(scope="module")
def t20(vod_media, tmp_path_factory):
    """One manual generation with a confirmed stacked profile, run to the end."""
    data = tmp_path_factory.mktemp("t20") / "data"
    with TestClient(create_app(data)) as client:
        prof = client.post("/profiles", json={
            "name": "Lacy", "face_rect": FACE, "game_rect": GAME, "source_width": 1920, "source_height": 1080,
            "default_preset": "stacked-facecam", "confirmed": True, "rights_confirmed": True,
            "credit": "twitch.tv/lacy"}).json()
        req = body(overrides={"profile_id": prof["id"]})
        first = client.post("/generations", json=req, headers={"Idempotency-Key": "t20"})
        transcriber = FakeTranscriber()
        yt, stages = stages_for(vod_media, transcriber=transcriber)
        jobs_run = run_worker(data, stages)
        second = client.post("/generations", json=req, headers={"Idempotency-Key": "t20"})
        yield {"client": client, "data": data, "first": first, "second": second, "yt": yt,
               "transcriber": transcriber, "jobs_run": jobs_run, "request": req}


def test_t20_five_clips_rendered_and_exported(t20):
    client, first = t20["client"], t20["first"]
    assert first.status_code == 202, first.text
    gen_id = first.json()["generation_id"]
    assert first.json()["created"] is True

    gen = client.get(f"/generations/{gen_id}").json()
    assert gen["state"] == "completed", gen
    assert gen["stage"] == "done"
    assert gen["counts"] == {"selected": 5, "ready": 5, "warning": 0, "failed": 0}
    assert gen["errors"] == []

    clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
    assert [c["rank"] for c in clips] == [1, 2, 3, 4, 5]
    assert [(c["start_ms"], c["end_ms"]) for c in clips] == [(i["start_ms"], i["end_ms"]) for i in INTERVALS]
    assert [c["hook_text"] for c in clips] == ["He did NOT see that coming", None, "Chat was right {again}", None,
                                              "Wait for it"]
    for c in clips:
        assert c["status"] == "ready", c
        assert c["preset"] == "stacked-facecam"
        assert c["warnings"] == []
        assert c["render"]["url"] == f"/renders/{c['render']['id']}/file"
        assert c["export"]["status"] == "ready"


def test_t20_same_request_returns_same_generation(t20):
    first, second = t20["first"].json(), t20["second"]
    assert second.status_code == 202
    assert second.json() == {**first, "created": False}
    with db.session(db.make_engine(t20["data"] / "app.db")) as s:
        assert len(s.exec(select(Job).where(Job.stage == "ingest")).all()) == 1
        assert len(s.exec(select(Job).where(Job.stage == "transcribe")).all()) == 1
        assert len(s.exec(select(Job).where(Job.stage == "render")).all()) == 5
        assert all(j.status == "succeeded" for j in s.exec(select(Job)).all())
    assert len(t20["client"].get("/generations").json()["generations"]) == 1


def test_t20_pipeline_details(t20):
    """Windows-only ASR, padded section reuse, packaged spec contents."""
    # One merged ±60 s window, clamped to the VOD.
    assert t20["transcriber"].calls == [[(0, VOD_S * 1000)]]
    # Sections come from the best <=1080p rendition, padded 5 s, reused when they cover the next clip.
    assert t20["yt"].sections == [("1080p60", "*0-9"), ("1080p60", "*5-18"), ("1080p60", "*15-27")]
    with db.session(db.make_engine(t20["data"] / "app.db")) as s:
        sections = s.exec(select(Asset).where(Asset.kind == "section")).all()
        assert sorted(a.offset_ms for a in sections) == [0, 5_000, 15_000]
        specs = {r.clip_id: json.loads(r.spec_json) for r in s.exec(select(ClipSpecRow)).all()}
    gen_id = t20["first"].json()["generation_id"]
    clips = t20["client"].get(f"/generations/{gen_id}/clips").json()["clips"]
    spec = specs[clips[0]["id"]]
    assert spec["revision"] == 1
    assert spec["layers"][0]["source_crop"] == FACE and spec["layers"][1]["source_crop"] == GAME
    assert spec["overlays"][0]["text"] == "He did NOT see that coming"
    assert spec["meta"]["credit"] == "twitch.tv/lacy"
    words = spec["captions"]["words"]
    assert words and all(0 <= w["start_offset_ms"] < w["end_offset_ms"] <= 2_000 for w in words)
    assert specs[clips[1]["id"]]["overlays"] == []


def test_t20_files_served_with_range(t20):
    client = t20["client"]
    gen_id = t20["first"].json()["generation_id"]
    clip = client.get(f"/generations/{gen_id}/clips").json()["clips"][2]

    full = client.get(clip["render"]["url"])
    assert full.status_code == 200
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["accept-ranges"] == "bytes"
    part = client.get(clip["render"]["url"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == full.content[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(full.content)}"

    exported = client.get(clip["export"]["url"])
    assert exported.status_code == 200 and exported.content == full.content
    assert "attachment" in exported.headers["content-disposition"]
    meta = client.get(clip["export"]["url"], params={"file": "metadata.txt"})
    assert meta.status_code == 200 and "Credit: twitch.tv/lacy" in meta.text
    manifest = client.get(clip["export"]["url"], params={"file": "manifest.json"}).json()
    assert manifest["spec_revision"] == 1 and manifest["clip_id"] == clip["id"]

    path = t20["data"] / "tmp" / "check.mp4"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(exported.content)
    info = probe(path, count_frames=True)
    assert (info.width, info.height, info.video_codec, info.audio_codec) == (1080, 1920, "h264", "aac")
    assert info.video_frames == 75  # 2.5 s at 30 fps


class Unpublished(FakeYtDlp):
    def __call__(self, argv, *, timeout_s=None):
        if "--dump-single-json" in argv:
            return proc.Completed(1, "", "ERROR: [twitch:vod] 2947333708: Video does not exist")
        return super().__call__(argv, timeout_s=timeout_s)


def test_failed_ingest_fails_every_clip(vod_media, tmp_path):
    data = tmp_path / "data"
    with TestClient(create_app(data)) as client:
        gen_id = client.post("/generations", json=body(), headers={"Idempotency-Key": "k"}).json()["generation_id"]
        _, stages = stages_for(vod_media)
        stages["ingest"] = IngestStage(chat=NoChat(), run=Unpublished(vod_media), disk_reserve_bytes=0)
        run_worker(data, stages)
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "failed" and gen["stage"] == "done"
        assert gen["counts"] == {"selected": 5, "ready": 0, "warning": 0, "failed": 5}
        assert [e["code"] for e in gen["errors"]] == ["source_unavailable"]
        clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
        assert [c["status"] for c in clips] == ["failed"] * 5


class CrashingAsr:
    def identity(self):
        return {"backend": "crash"}

    def transcribe(self, ctx, audio_path, windows):
        raise RuntimeError("model ran out of memory")


def test_asr_crash_is_a_warning_not_a_failure(vod_media, tmp_path):
    """The transcriber raises: every window is marked failed and packaging still starts."""
    data = tmp_path / "data"
    with TestClient(create_app(data)) as client:
        gen_id = client.post("/generations", json=body(intervals=INTERVALS[:2]),
                             headers={"Idempotency-Key": "k"}).json()["generation_id"]
        _, stages = stages_for(vod_media, transcriber=CrashingAsr())
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:
            assert w.run_once() and w.run_once()  # ingest, then transcribe; packaging stays queued
        with db.session(db.make_engine(data / "app.db")) as s:
            transcribe = s.exec(select(Job).where(Job.stage == "transcribe")).one()
            assert transcribe.status == "succeeded"
            assert len(s.exec(select(Job).where(Job.stage == "package", Job.status == "pending")).all()) == 2
            words = s.exec(select(Asset).where(Asset.kind == "words")).one()
            saved = json.loads((data / words.relative_path).read_text())["transcript"]
        assert saved["words"] == [] and saved["windows"] == []
        assert [f["error"] for f in saved["failed"]] == ["ASR failed: RuntimeError: model ran out of memory"]
        assert client.get(f"/generations/{gen_id}").json()["state"] == "running"


def test_t22_one_render_fails_others_export(vod_media, tmp_path):
    """No profile and no ASR backend: safe fit with warnings; one injected render failure."""
    data = tmp_path / "data"
    fail_clip: dict = {}
    with TestClient(create_app(data)) as client:
        res = client.post("/generations", json=body(), headers={"Idempotency-Key": "t22"})
        assert res.status_code == 202, res.text
        gen_id = res.json()["generation_id"]
        fail_clip["id"] = client.get(f"/generations/{gen_id}/clips").json()["clips"][2]["id"]
        _, stages = stages_for(vod_media, render=FailingRender(fail_clip))
        run_worker(data, stages)

        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "partial", gen
        assert gen["counts"] == {"selected": 5, "ready": 4, "warning": 4, "failed": 1}
        assert [(e["stage"], e["clip_id"], e["code"]) for e in gen["errors"]] == [
            ("render", fail_clip["id"], "render_failed")]

        clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
        assert len(clips) == 5
        for c in clips:
            if c["id"] == fail_clip["id"]:
                assert c["status"] == "failed"
                assert c["render"] is None and c["export"] is None
                assert c["error"]["message"] == "injected render failure"
                continue
            assert c["status"] == "needs_attention"
            assert c["preset"] == "safe-fit-blur"
            assert {w["code"] for w in c["warnings"]} == {"asr_failed", "layout_safe_fit"}
            assert c["export"]["status"] == "ready"
            assert client.get(c["export"]["url"]).status_code == 200
            assert client.get(c["render"]["url"], headers={"Range": "bytes=0-9"}).status_code == 206
