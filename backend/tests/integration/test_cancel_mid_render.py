"""T43: cancel a generation mid-render (docs/SPEC.md "Test plan", "Worker loop > Cancel").

  T43  Cancel a generation mid-render -> the process group exits; ready clips remain.

Manual generation with two clips through the API and the worker. yt-dlp,
chat and ASR are faked (tests/fakes.py); ffmpeg, the renderer and the
exporter are real. Clip A renders to ready; while clip B's ffmpeg is writing
its partial file, POST /generations/{id}/cancel. The worker sees the flag on
its next heartbeat, stops B's process group, removes B's temp output and
marks it cancelled. A stays ready and downloadable.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, proc
from app.main import create_app
from app.render_stage import RenderStage
from app.models import Asset, Clip, Export, Generation, Job, Render
from app.worker import Worker
from tests.fakes import URL, extract_audio, fake_stages
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

HEARTBEAT_S = 0.2
# A: short, renders first. B: 25 s, long enough to cancel while ffmpeg writes.
INTERVALS = [{"start_ms": 2_000, "end_ms": 4_000}, {"start_ms": 3_000, "end_ms": 28_000}]


def wait_for(cond, timeout: float, step: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return False


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def render_job(engine, clip_id: str) -> Job | None:
    with db.session(engine) as s:
        return s.exec(select(Job).where(Job.stage == "render", Job.clip_id == clip_id)).first()


class RecordingRender(RenderStage):
    """The real render stage; records why a run was cancelled."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def run(self, ctx):
        try:
            return super().run(ctx)
        except proc.Cancelled as e:
            self.errors.append(str(e))
            raise


@pytest.fixture
def vod_media(fixtures, tmp_path):
    fx_dir, fx = fixtures
    video = fx_dir / fx["facecam_layout"]["file"]
    return {"video": video, "audio": extract_audio(video, tmp_path / "audio_only.mp4")}


def test_t43_cancel_generation_mid_render(vod_media, tmp_path):
    data = tmp_path / "data"
    _, stages = fake_stages(vod_media, render=RecordingRender())
    with api_client(create_app(data)) as client, Worker(data, stages=stages, heartbeat_s=HEARTBEAT_S) as w:
        res = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                                "intervals": INTERVALS}, headers={"Idempotency-Key": "t43"})
        assert res.status_code == 202, res.text
        gen_id = res.json()["generation_id"]
        clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
        a, b = clips[0]["id"], clips[1]["id"]

        # Run jobs until A's render is ready; B's render is the next job (FIFO).
        for _ in range(10):
            assert w.run_once(), "pipeline stopped before A was ready"
            job = render_job(w.engine, a)
            if job is not None and job.status == "succeeded":
                break
        else:
            pytest.fail("A never rendered")
        b_job = render_job(w.engine, b)
        assert b_job is not None and b_job.status == "pending"

        # Claim B's render in a worker thread and wait until ffmpeg writes output.
        tmp = data / "tmp" / str(b_job.id)
        partial = tmp / "render" / "video.partial.mp4"
        seen: dict = {}

        def ffmpeg_writing() -> bool:
            try:
                if partial.stat().st_size > 0:
                    seen["pgid"] = json.loads((tmp / "pgid").read_text())["pgid"]
                    return True
            except (OSError, ValueError):
                pass
            return False

        claimed: list[bool] = []
        runner = threading.Thread(target=lambda: claimed.append(w.run_once()), name="t43-worker")
        runner.start()
        try:
            assert wait_for(ffmpeg_writing, timeout=60), "B's render never started writing"
            pgid = seen["pgid"]
            assert group_alive(pgid)

            res = client.post(f"/generations/{gen_id}/cancel")
            assert res.status_code == 202, res.text
            assert (res.json()["state"], res.json()["stage"]) == ("running", "cancelling")
            # The heartbeat sees the flag and the group exits (TERM) well
            # before a 25 s render could finish on its own.
            assert wait_for(lambda: not group_alive(pgid), timeout=HEARTBEAT_S + 2.5), \
                "ffmpeg's process group was not stopped by the cancel"
            runner.join(timeout=30)
            assert not runner.is_alive(), "the worker did not end B's job"
        finally:
            runner.join(timeout=60)
        assert claimed == [True]
        # ffmpeg itself was cut short, not just caught by the pre-publish check.
        assert stages["render"].errors == ["ffmpeg cancelled"]

        # Partial output is gone: no temp folder, no partial file, nothing published for B.
        assert not tmp.exists()
        assert not list(data.rglob("*.partial*"))
        with db.session(w.engine) as s:
            job = s.get(Job, b_job.id)
            assert (job.status, job.error_code) == ("cancelled", "cancelled")
            b_render = s.exec(select(Render).where(Render.job_id == b_job.id)).one()
            assert (b_render.status, b_render.asset_id) == ("cancelled", None)
            assert not list((data / "media").glob(f"*/clips/{b}/*/*"))
            clip_a, clip_b = s.get(Clip, a), s.get(Clip, b)
            assert (clip_b.status, clip_b.ready_render_id) == ("cancelled", None)
            assert clip_a.status in ("ready", "needs_attention") and clip_a.ready_render_id is not None
            a_asset = s.get(Asset, s.get(Render, clip_a.ready_render_id).asset_id)
            gen = s.get(Generation, gen_id)
            assert gen.state == "cancelled" and gen.finished_at is not None
            assert s.exec(select(Job).where(Job.status.in_(("pending", "running")))).all() == []
            # Stop new jobs: A's export had not started, so it is cancelled too.
            assert s.exec(select(Export)).one().status == "cancelled"
        assert w.run_once() is False  # nothing left to start

        # A stays downloadable: its render file (with Range) and the ZIP.
        view = client.get(f"/generations/{gen_id}").json()
        assert view["state"] == "cancelled" and view["counts"]["ready"] == 1  # ready includes warnings
        clips = {c["id"]: c for c in client.get(f"/generations/{gen_id}/clips").json()["clips"]}
        assert clips[b]["render"] is None
        url = clips[a]["render"]["url"]
        full = client.get(url)
        assert full.status_code == 200
        assert hashlib.sha256(full.content).hexdigest() == a_asset.sha256
        part = client.get(url, headers={"Range": "bytes=0-99"})
        assert part.status_code == 206 and part.content == full.content[:100]
        zipped = client.get(f"/generations/{gen_id}/download-all")
        assert zipped.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zipped.content)) as z:
            videos = [n for n in z.namelist() if n.endswith(".mp4")]
            assert len(videos) == 1 and z.read(videos[0]) == full.content
            assert z.testzip() is None
        assert Path(data / a_asset.relative_path).is_file()
