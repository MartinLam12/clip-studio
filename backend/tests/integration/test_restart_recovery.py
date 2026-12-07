"""W6-R1: restart recovery end to end (docs/SPEC.md "Worker loop > One worker",
"State transitions", "API and routes"; T11 and T12 cover the worker alone).

A manual generation with two clips goes through the real API and a real
worker *process* (tests/fake_worker.py: yt-dlp, chat and ASR faked; ffmpeg,
renderer and exporter real). Clip A renders to ready. While clip B's ffmpeg
is writing, the worker is SIGKILLed. Then:

* before a restart nothing of B is served or ready, and A stays downloadable;
* a new worker process marks B's job interrupted, stops the ffmpeg group the
  dead worker left behind and removes its temp files;
* GET /generations/{id} shows the right status: ``partial``, one ready, one
  failed, an ``interrupted`` error on B's render, retryable;
* POST /generations/{id}/retry re-renders only B, and the generation ends
  ``completed`` with both clips downloadable.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from sqlmodel import select

from app import db
from app.main import create_app
from app.models import Asset, Clip, Generation, Job, Render
from tests.apiclient import api_client
from tests.fakes import URL
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

BACKEND = Path(__file__).resolve().parents[2]
HEARTBEAT_S = 0.2
# A: short, renders first. B: 52 s, long enough that its ffmpeg is still
# running when the new worker starts.
INTERVALS = [{"start_ms": 2_000, "end_ms": 4_000}, {"start_ms": 3_000, "end_ms": 55_000}]


def wait_for(cond, timeout: float, step: float = 0.05) -> bool:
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


def start_worker(data: Path, fixtures: Path, log: Path) -> subprocess.Popen:
    with log.open("ab") as out:
        return subprocess.Popen(
            [sys.executable, "-m", "tests.fake_worker", "--data-dir", str(data), "--fixtures-dir", str(fixtures),
             "--heartbeat-s", str(HEARTBEAT_S), "--manual-only"],
            cwd=BACKEND, stdout=out, stderr=subprocess.STDOUT)


def stop_worker(worker: subprocess.Popen) -> None:
    if worker.poll() is None:
        worker.send_signal(signal.SIGTERM)
        try:
            worker.wait(timeout=60)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=10)


def render_jobs(engine, clip_id: str) -> list[Job]:
    with db.session(engine) as s:
        return list(s.exec(select(Job).where(Job.stage == "render", Job.clip_id == clip_id).order_by(Job.id)).all())


def test_w6_r1_restart_recovery_end_to_end(fixtures, tmp_path):
    fx_dir, _ = fixtures
    data = tmp_path / "data"
    log = tmp_path / "worker.log"
    workers: list[subprocess.Popen] = []
    seen: dict = {}  # B's running render: job_id, tmp, pgid
    engine = None

    def logs() -> str:
        return log.read_text(errors="replace")[-4000:] if log.exists() else ""

    try:
        with api_client(create_app(data)) as client:
            engine = db.make_engine(data / "app.db")
            res = client.post("/generations", json={"source_url": URL, "permission_confirmed": True,
                                                    "mode": "manual", "intervals": INTERVALS},
                              headers={"Idempotency-Key": "w6-r1"})
            assert res.status_code == 202, res.text
            gen_id = res.json()["generation_id"]
            clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
            a, b = clips[0]["id"], clips[1]["id"]

            workers.append(start_worker(data, fx_dir, log))
            first = workers[0]

            # Wait until A has a ready video and B's ffmpeg is writing its partial file.
            def b_rendering() -> bool:
                assert first.poll() is None, f"worker exited early:\n{logs()}"
                clips = {c["id"]: c for c in client.get(f"/generations/{gen_id}/clips").json()["clips"]}
                if clips[a]["render"] is None:
                    return False
                running = [j for j in render_jobs(engine, b) if j.status == "running"]
                if not running:
                    return False
                tmp = data / "tmp" / str(running[0].id)
                try:
                    if (tmp / "render" / "video.partial.mp4").stat().st_size > 0:
                        seen.update(job_id=running[0].id, tmp=tmp,
                                    pgid=json.loads((tmp / "pgid").read_text())["pgid"])
                        return True
                except (OSError, ValueError):
                    pass
                return False

            assert wait_for(b_rendering, timeout=120), f"B's render never started writing\n{logs()}"
            # Kill the worker only, at once; its ffmpeg (own process group) is left behind.
            os.kill(first.pid, signal.SIGKILL)
            first.wait(timeout=10)
            b_job, tmp, pgid = seen["job_id"], seen["tmp"], seen["pgid"]
            assert group_alive(pgid), "ffmpeg should outlive a SIGKILLed worker"

            # Before a restart: B is still "running" in the DB, but nothing of it is
            # served or ready; A stays downloadable.
            a_url = client.get(f"/generations/{gen_id}/clips").json()["clips"][0]["render"]["url"]
            a_bytes = client.get(a_url).content
            assert len(a_bytes) > 0
            view = client.get(f"/generations/{gen_id}").json()
            assert (view["state"], view["stage"]) == ("running", "render")
            listed = {c["id"]: c for c in client.get(f"/generations/{gen_id}/clips").json()["clips"]}
            assert listed[b]["status"] == "rendering" and listed[b]["render"] is None
            with db.session(engine) as s:
                assert s.get(Job, b_job).status == "running"
                assert s.exec(select(Render).where(Render.clip_id == b, Render.status == "ready")).all() == []
                b_render = s.exec(select(Render).where(Render.job_id == b_job)).one()
            assert client.get(f"/renders/{b_render.id}/file").status_code == 409  # not ready: never served
            assert not list((data / "media").glob(f"*/clips/{b}/*/*/video.mp4"))

            # Restart: a new worker process recovers. B's ffmpeg is still
            # running, so only the recovery can stop it.
            assert group_alive(pgid), "B's ffmpeg ended on its own before the restart; make B longer"
            workers.append(start_worker(data, fx_dir, log))

            def interrupted() -> bool:
                with db.session(engine) as s:
                    return s.get(Job, b_job, populate_existing=True).status == "interrupted"

            assert wait_for(interrupted, timeout=60), f"restart did not mark B's job interrupted\n{logs()}"
            assert wait_for(lambda: not group_alive(pgid), timeout=10), "the orphan ffmpeg group was not stopped"
            assert not tmp.exists()
            # Let A's export (if it was still queued) finish: the generation settles.
            assert wait_for(lambda: client.get(f"/generations/{gen_id}").json()["state"] == "partial", timeout=60), \
                f"generation did not settle as partial: {client.get(f'/generations/{gen_id}').json()}\n{logs()}"

            # Reopening the generation shows the right status.
            view = client.get(f"/generations/{gen_id}").json()
            assert view["stage"] == "done" and view["retryable"] is True
            counts = view["counts"]
            assert (counts["selected"], counts["ready"], counts["failed"]) == (2, 1, 1)
            assert [(e["job_id"], e["stage"], e["clip_id"], e["code"]) for e in view["errors"]] == \
                [(b_job, "render", b, "interrupted")]
            listed = {c["id"]: c for c in client.get(f"/generations/{gen_id}/clips").json()["clips"]}
            assert listed[b]["status"] == "failed" and listed[b]["render"] is None
            assert listed[b]["error"]["code"] == "interrupted"
            assert listed[b]["retry"] == {"job_id": b_job, "stage": "render"}
            assert listed[a]["status"] in ("ready", "needs_attention") and listed[a]["retry"] is None
            assert client.get(a_url).content == a_bytes
            with db.session(engine) as s:
                old = s.exec(select(Render).where(Render.job_id == b_job)).one()
                assert (old.status, old.asset_id) == ("failed", None)
            assert not list(data.rglob("*.partial*"))

            # Retry: only B's render runs again; the generation completes.
            res = client.post(f"/generations/{gen_id}/retry")
            assert res.status_code == 202, res.text
            assert [(r["retry_of"], r["stage"], r["clip_id"]) for r in res.json()["retried"]] == \
                [(b_job, "render", b)]
            assert wait_for(lambda: client.get(f"/generations/{gen_id}").json()["state"] == "completed",
                            timeout=120), f"retry did not complete: {client.get(f'/generations/{gen_id}').json()}\n{logs()}"

            view = client.get(f"/generations/{gen_id}").json()
            assert view["errors"] == [] and view["retryable"] is False
            assert view["counts"]["ready"] == 2 and view["counts"]["failed"] == 0
            listed = {c["id"]: c for c in client.get(f"/generations/{gen_id}/clips").json()["clips"]}
            assert listed[a]["render"]["url"] == a_url  # A was not re-rendered
            assert client.get(a_url).content == a_bytes
            b_video = client.get(listed[b]["render"]["url"])
            assert b_video.status_code == 200 and len(b_video.content) > 0
            assert all(c["export"] and c["export"]["status"] == "ready" for c in listed.values())
            with db.session(engine) as s:
                b_jobs = render_jobs(engine, b)
                assert [(j.status, j.attempt) for j in b_jobs] == [("interrupted", 1), ("succeeded", 2)]
                clip_b = s.get(Clip, b)
                new = s.get(Render, clip_b.ready_render_id)
                assert new.job_id == b_jobs[1].id and new.status == "ready"
                assert hashlib.sha256(b_video.content).hexdigest() == s.get(Asset, new.asset_id).sha256
                gen = s.get(Generation, gen_id)
                assert gen.state == "completed" and gen.finished_at is not None
            zipped = client.get(f"/generations/{gen_id}/download-all")
            assert zipped.status_code == 200
            with zipfile.ZipFile(io.BytesIO(zipped.content)) as z:
                assert len([n for n in z.namelist() if n.endswith(".mp4")]) == 2
    finally:
        for w in workers:
            stop_worker(w)
        # A failure before the restart would leave B's ffmpeg running.
        if "pgid" in seen and group_alive(seen["pgid"]):
            os.killpg(seen["pgid"], signal.SIGKILL)
        if engine is not None:
            engine.dispose()
