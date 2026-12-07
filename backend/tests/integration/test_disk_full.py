"""T44: injected disk-full (docs/SPEC.md "Test plan", "Worker loop > Retries", "Disk", "Atomic files").

  T44  Injected disk-full -> clear error; no partial export or ready row.

A one-clip manual generation runs through the API and the worker (network and
ASR faked; ffmpeg, renderer and exporter real). Disk-full is injected at
different points:

* ffmpeg runs out of space while writing the render (ENOSPC on stderr),
* Python hits ENOSPC writing the render manifest before publish,
* the export copy into tmp/ hits ENOSPC half way,
* the pre-render check finds less free space than the estimate plus reserve.

Each time the job fails with a disk code and a message that says what
happened. It is not retried by itself (disk-full waits for you), nothing
partial is left anywhere under data/, no render/export becomes ready and
nothing is published. A manual retry once space is back succeeds.
"""

from __future__ import annotations

import errno
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, proc, render_stage
from app import export as export_mod
from app import renderer
from app.main import create_app
from app.models import Asset, Clip, Export, Job, Render
from app.render_stage import RenderStage
from app.worker import Worker
from tests.fakes import URL, extract_audio, fake_stages
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

INTERVALS = [{"start_ms": 2_000, "end_ms": 4_000}]
ENOSPC_TEXT = "[out#0/mp4 @ 0x1] Error writing trailer: No space left on device"


@pytest.fixture
def vod_media(fixtures, tmp_path):
    fx_dir, fx = fixtures
    video = fx_dir / fx["facecam_layout"]["file"]
    return {"video": video, "audio": extract_audio(video, tmp_path / "audio_only.mp4")}


def run_all(w: Worker, limit: int = 30) -> None:
    for _ in range(limit):
        if not w.run_once():
            return
    pytest.fail("worker never went idle")


def start(client: TestClient, key: str) -> tuple[str, str]:
    res = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                            "intervals": INTERVALS}, headers={"Idempotency-Key": key})
    assert res.status_code == 202, res.text
    gen_id = res.json()["generation_id"]
    clip_id = client.get(f"/generations/{gen_id}/clips").json()["clips"][0]["id"]
    return gen_id, clip_id


def jobs_of(w: Worker, stage: str) -> list[Job]:
    with db.session(w.engine) as s:
        return list(s.exec(select(Job).where(Job.stage == stage).order_by(Job.id)).all())


def assert_nothing_partial(data: Path) -> None:
    assert not list(data.rglob("*.partial*")), "a partial file was left behind"
    tmp = data / "tmp"
    assert not tmp.exists() or not [p for p in tmp.iterdir() if p.name.isdigit()], "a job temp folder was left"


def assert_render_failed_cleanly(w: Worker, client: TestClient, data: Path, gen_id: str, clip_id: str,
                                 code: str) -> Job:
    renders = jobs_of(w, "render")
    assert len(renders) == 1, "disk-full must not be retried automatically"
    job = renders[0]
    assert (job.status, job.error_code) == ("failed", code)
    assert "disk" in job.error_message.lower()
    with db.session(w.engine) as s:
        render = s.exec(select(Render).where(Render.job_id == job.id)).one()
        assert (render.status, render.asset_id) == ("failed", None)
        clip = s.get(Clip, clip_id)
        assert (clip.status, clip.ready_render_id) == ("failed", None)
        assert s.exec(select(Asset).where(Asset.kind == "render")).all() == []
        assert s.exec(select(Export)).all() == []
        assert s.exec(select(Job).where(Job.status.in_(("pending", "running")))).all() == []
    assert not list((data / "media").glob(f"*/clips/{clip_id}/*/*")), "something was published"
    assert not (data / "outbox").exists() or not list((data / "outbox").iterdir())
    assert_nothing_partial(data)

    # The error is visible through the API, with its code and message.
    view = client.get(f"/generations/{gen_id}").json()
    assert view["state"] == "failed"
    errs = [e for e in view["errors"] if e["stage"] == "render"]
    assert errs and errs[0]["code"] == code and "disk" in errs[0]["message"].lower()
    clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
    assert clips[0]["status"] == "failed" and clips[0]["render"] is None
    return job


def retry_and_finish(w: Worker, client: TestClient, job_id: int, gen_id: str, clip_id: str) -> None:
    res = client.post(f"/jobs/{job_id}/retry")
    assert res.status_code == 202, res.text
    run_all(w)
    with db.session(w.engine) as s:
        clip = s.get(Clip, clip_id)
        assert clip.status in ("ready", "needs_attention") and clip.ready_render_id is not None
        assert s.exec(select(Export)).one().status == "ready"
    assert client.get(f"/generations/{gen_id}").json()["state"] == "completed"


def test_t44_ffmpeg_out_of_space(vod_media, tmp_path, monkeypatch):
    """ffmpeg writes part of the video, then fails with ENOSPC."""
    data = tmp_path / "data"
    real_run = proc.run
    calls: list[Path] = []

    def full_disk_ffmpeg(argv, **kw):
        out = Path(argv[-1].removeprefix("file:"))
        if argv[0] == "ffmpeg" and out.name == "video.partial.mp4":
            calls.append(out)
            out.write_bytes(b"\0" * 65536)  # what ffmpeg wrote before the disk filled
            return proc.Completed(returncode=1, stdout="", stderr=f"frame=  12\n{ENOSPC_TEXT}\n")
        return real_run(argv, **kw)

    _, stages = fake_stages(vod_media)
    with api_client(create_app(data)) as client, Worker(data, stages=stages, heartbeat_s=0.2) as w:
        gen_id, clip_id = start(client, "t44-ffmpeg")
        monkeypatch.setattr(renderer.proc, "run", full_disk_ffmpeg)
        run_all(w)
        assert len(calls) == 1, "the render command was not intercepted"
        job = assert_render_failed_cleanly(w, client, data, gen_id, clip_id, "disk_full")
        assert "no space left on device" in job.error_message.lower()

        monkeypatch.setattr(renderer.proc, "run", real_run)
        retry_and_finish(w, client, job.id, gen_id, clip_id)


def test_t44_enospc_writing_render_manifest(vod_media, tmp_path, monkeypatch):
    """The video is done; writing its manifest in tmp/ fails with ENOSPC before publish."""
    data = tmp_path / "data"
    real_write = render_stage.write_synced

    def full_disk_write(path: Path, content: str) -> None:
        partial = path.with_name(path.name + ".partial")
        partial.write_text(content[: len(content) // 2])
        raise OSError(errno.ENOSPC, "No space left on device", str(partial))

    _, stages = fake_stages(vod_media)
    with api_client(create_app(data)) as client, Worker(data, stages=stages, heartbeat_s=0.2) as w:
        gen_id, clip_id = start(client, "t44-manifest")
        monkeypatch.setattr(render_stage, "write_synced", full_disk_write)
        run_all(w)
        job = assert_render_failed_cleanly(w, client, data, gen_id, clip_id, "disk_full")
        assert "manifest.json.partial" in job.error_message  # the write that failed is named

        monkeypatch.setattr(render_stage, "write_synced", real_write)
        retry_and_finish(w, client, job.id, gen_id, clip_id)


def test_t44_enospc_during_export_copy(vod_media, tmp_path, monkeypatch):
    """The render is ready; its export copy runs out of space half way."""
    data = tmp_path / "data"
    real_copy = shutil.copyfile

    def full_disk_copy(src, dst, *a, **kw):
        if Path(dst).name == export_mod.VIDEO_FILE + ".partial":
            Path(dst).write_bytes(Path(src).read_bytes()[: Path(src).stat().st_size // 2])
            raise OSError(errno.ENOSPC, "No space left on device", str(dst))
        return real_copy(src, dst, *a, **kw)

    _, stages = fake_stages(vod_media)
    with api_client(create_app(data)) as client, Worker(data, stages=stages, heartbeat_s=0.2) as w:
        gen_id, clip_id = start(client, "t44-export")
        monkeypatch.setattr(export_mod.shutil, "copyfile", full_disk_copy)
        run_all(w)

        exports = jobs_of(w, "export")
        assert len(exports) == 1, "disk-full must not be retried automatically"
        job = exports[0]
        assert (job.status, job.error_code) == ("failed", "disk_full")
        assert "disk is full" in job.error_message and "clip.mp4.partial" in job.error_message
        with db.session(w.engine) as s:
            exp = s.exec(select(Export)).one()
            assert exp.status == "failed"
            # The render itself is untouched: still ready and still the clip's video.
            clip = s.get(Clip, clip_id)
            render = s.get(Render, exp.render_id)
            assert render.status == "ready" and clip.ready_render_id == render.id
            assert s.exec(select(Job).where(Job.status.in_(("pending", "running")))).all() == []
        assert not (data / "outbox").exists() or not list((data / "outbox").iterdir()), \
            "a partial export was published"
        assert_nothing_partial(data)
        errs = [e for e in client.get(f"/generations/{gen_id}").json()["errors"] if e["stage"] == "export"]
        assert errs and errs[0]["code"] == "disk_full"
        assert client.get(f"/exports/{exp.id}/file").status_code != 200

        monkeypatch.setattr(export_mod.shutil, "copyfile", real_copy)
        res = client.post(f"/jobs/{job.id}/retry")
        assert res.status_code == 202, res.text
        run_all(w)
        with db.session(w.engine) as s:
            assert s.exec(select(Export)).one().status == "ready"
        assert (data / "outbox" / exp.id / export_mod.VIDEO_FILE).is_file()


def test_t44_disk_full_on_rerender_keeps_prior_ready_render(vod_media, tmp_path, monkeypatch):
    """An edit whose render runs out of space keeps the clip's earlier video and its export."""
    data = tmp_path / "data"
    real_run = proc.run

    def full_disk_ffmpeg(argv, **kw):
        out = Path(argv[-1].removeprefix("file:"))
        if argv[0] == "ffmpeg" and out.name == "video.partial.mp4":
            out.write_bytes(b"\0" * 4096)
            return proc.Completed(returncode=1, stdout="", stderr=ENOSPC_TEXT)
        return real_run(argv, **kw)

    _, stages = fake_stages(vod_media)
    with api_client(create_app(data)) as client, Worker(data, stages=stages, heartbeat_s=0.2) as w:
        gen_id, clip_id = start(client, "t44-rerender")
        run_all(w)
        before = client.get(f"/clips/{clip_id}").json()
        with db.session(w.engine) as s:
            old_render_id = s.get(Clip, clip_id).ready_render_id
            old_export = s.exec(select(Export)).one()
            old_asset = s.get(Asset, s.get(Render, old_render_id).asset_id)
        old_bytes = (data / old_asset.relative_path).read_bytes()
        outbox_before = sorted(p.name for p in (data / "outbox").iterdir())

        edit = before["spec"]
        edit["segments"][0]["source_out_ms"] -= 500
        res = client.post(f"/clips/{clip_id}/specs", json={"base_revision": before["current_revision"], "spec": edit})
        assert res.status_code == 202, res.text
        monkeypatch.setattr(renderer.proc, "run", full_disk_ffmpeg)
        run_all(w)

        with db.session(w.engine) as s:
            job = s.get(Job, res.json()["job_id"])
            assert (job.status, job.error_code) == ("failed", "disk_full")
            new_render = s.exec(select(Render).where(Render.job_id == job.id)).one()
            assert (new_render.status, new_render.asset_id) == ("failed", None)
            clip = s.get(Clip, clip_id)
            assert clip.ready_render_id == old_render_id and clip.status in ("ready", "needs_attention")
            assert s.exec(select(Export)).one().status == old_export.status == "ready"
            assert len(s.exec(select(Asset).where(Asset.kind == "render")).all()) == 1
        assert (data / old_asset.relative_path).read_bytes() == old_bytes
        assert sorted(p.name for p in (data / "outbox").iterdir()) == outbox_before
        assert not list((data / "media").glob(f"*/clips/{clip_id}/*/{new_render.id}"))
        assert_nothing_partial(data)
        card = client.get(f"/generations/{gen_id}/clips").json()["clips"][0]
        assert card["render"]["id"] == old_render_id
        assert client.get(card["render"]["url"]).content == old_bytes


def test_t44_render_disk_check_before_ffmpeg(vod_media, tmp_path, monkeypatch):
    """Not enough free space for the estimate plus the reserve: fail before ffmpeg starts."""
    data = tmp_path / "data"
    real_run = proc.run
    renders_started: list[list[str]] = []

    def watch(argv, **kw):
        if argv[0] == "ffmpeg" and argv[-1].endswith("video.partial.mp4"):
            renders_started.append(argv)
        return real_run(argv, **kw)

    _, stages = fake_stages(vod_media, render=RenderStage(disk_reserve_bytes=1 << 62))
    with api_client(create_app(data)) as client, Worker(data, stages=stages, heartbeat_s=0.2) as w:
        gen_id, clip_id = start(client, "t44-check")
        monkeypatch.setattr(renderer.proc, "run", watch)
        run_all(w)
        assert renders_started == []
        job = assert_render_failed_cleanly(w, client, data, gen_id, clip_id, "disk_space")
        assert "reserve" in job.error_message

        stages["render"].disk_reserve_bytes = 0
        retry_and_finish(w, client, job.id, gen_id, clip_id)
