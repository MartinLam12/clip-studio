"""T12: the worker is killed mid-render; nothing is served, no ready row; retry renders."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from sqlmodel import select

from app import db, jobs
from app.models import Asset, Clip, Job, Render
from app.render_stage import sha256_file
from app.worker import Worker
from tests.dbutil import add_source_asset, make_clip, migrated_engine
from tests.specs import make_spec

BACKEND = Path(__file__).resolve().parents[2]


def wait_for(cond, timeout, step=0.05):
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


def snapshot(engine, job_id):
    with db.session(engine) as s:
        job = s.get(Job, job_id, populate_existing=True)
        render = s.exec(select(Render).where(Render.job_id == job_id)).first()
        clip = s.get(Clip, "clp_test", populate_existing=True)
        return job, render, clip


def test_t12_worker_killed_mid_render(tmp_path, fixtures):
    fx_dir, _ = fixtures
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        make_clip(s)
        sha = add_source_asset(s, data, fx_dir / "facecam_layout.mp4")
        spec = make_spec("stacked-facecam", [(0, 30_000)], duration_ms=60_000).model_dump(mode="json")
        spec["source"]["sha256"] = sha
        _, job_id = jobs.add_spec_revision(s, "clp_test", spec)

    worker = subprocess.Popen([sys.executable, "-m", "app.worker", "--data-dir", str(data), "--heartbeat-s", "0.2"],
                              cwd=BACKEND, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tmp = data / "tmp" / str(job_id)
    partial = tmp / "render" / "video.partial.mp4"
    pgid = None
    try:
        assert wait_for(lambda: partial.exists() and partial.stat().st_size > 0, timeout=60), "render never started"
        pgid = json.loads((tmp / "pgid").read_text())["pgid"]
        os.kill(worker.pid, signal.SIGKILL)  # the worker only; its ffmpeg group is left behind
        worker.wait(timeout=10)
        assert group_alive(pgid), "ffmpeg should outlive a SIGKILLed worker (its own group)"

        # Nothing is published or marked ready.
        job, render, clip = snapshot(engine, job_id)
        assert job.status == "running"
        assert render.status == "running" and render.asset_id is None
        assert clip.ready_render_id is None
        assert list((data / "media").rglob("video.mp4")) == []
        with db.session(engine) as s:
            assert s.exec(select(Asset).where(Asset.kind == "render")).all() == []

        # Restart: the orphan ffmpeg group is stopped, the job is interrupted, temp files go.
        with Worker(data) as w:
            assert wait_for(lambda: not group_alive(pgid), timeout=10)
            job, render, clip = snapshot(engine, job_id)
            assert job.status == "interrupted"
            assert render.status == "failed"
            assert (clip.status, clip.ready_render_id) == ("failed", None)
            assert not tmp.exists()

            # Retry renders into a new render row and publishes atomically.
            with db.session(w.engine) as s:
                retry_id = jobs.retry(s, job_id)
                assert s.get(Clip, "clp_test", populate_existing=True).status == "rendering"
            assert w.run_once() is True

        job2, render2, clip = snapshot(engine, retry_id)
        assert job2.status == "succeeded", job2.error_message
        assert render2.status == "ready" and render2.id != render.id
        assert (clip.status, clip.ready_render_id) == ("ready", render2.id)
        with db.session(engine) as s:
            asset = s.get(Asset, render2.asset_id)
        video = data / asset.relative_path
        assert video.parent == data / "media" / "vod_test" / "clips" / "clp_test" / "1" / render2.id
        assert sha256_file(video) == asset.sha256 and video.stat().st_size == asset.size_bytes
        manifest = json.loads((video.parent / "manifest.json").read_text())
        assert manifest["output"]["sha256"] == asset.sha256
        assert manifest["output"]["frames"] == 900
        assert json.loads(render2.manifest_json) == manifest
        assert (video.parent / "command.json").exists()
        assert sorted(p.name for p in video.parent.iterdir()) == ["command.json", "manifest.json", "video.mp4"]
        assert not list(data.rglob("*.partial*"))
        assert not (data / "tmp" / str(retry_id)).exists()
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait()
        if pgid is not None and group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)
        engine.dispose()


def test_render_job_with_mismatched_source_fails_cleanly(tmp_path, fixtures):
    fx_dir, _ = fixtures
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        make_clip(s)
        add_source_asset(s, data, fx_dir / "bars.mp4")
        spec = make_spec("talking-head", [(0, 2_000)]).model_dump(mode="json")
        spec["source"]["sha256"] = "c" * 64  # not the file's hash
        _, job_id = jobs.add_spec_revision(s, "clp_test", spec)
    with Worker(data) as w:
        assert w.run_once()
    job, render, clip = snapshot(engine, job_id)
    assert (job.status, job.error_code) == ("failed", "asset_mismatch")
    assert render.status == "failed" and clip.status == "failed"
    assert list((data / "media").rglob("video.mp4")) == []
    engine.dispose()
