"""W1-E1 export: T13 plus validation, retry, cancel and restart cleanup."""

import json

import pytest
from sqlmodel import select

from app import db, jobs
from app.export import ExportStage, ExportStateError, metadata_text, request_export
from app.files import sha256_file
from app.media import probe
from app.models import Asset, Clip, Export, Job, Render
from app.worker import Worker
from tests.dbutil import add_source_asset, make_clip, migrated_engine
from tests.specs import make_spec

META = {
    "title": "He did NOT\nsee that",
    "description": "Line one\nLine two {not ass}",
    "hashtags": ["clips", "#twitch"],
    "credit": "Lacy (twitch.tv/lacy)",
}


def spec_dict(sha, *, meta=None):
    spec = make_spec("talking-head", [(1_000, 3_000)]).model_dump(mode="json")
    spec["source"]["sha256"] = sha
    if meta is not None:
        spec["meta"] = dict(meta)
    return spec


@pytest.fixture
def setup(tmp_path, fixtures):
    """A migrated data dir with a clip, a source asset and revision 1 queued for render."""
    fx_dir, _ = fixtures
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        make_clip(s)
        sha = add_source_asset(s, data, fx_dir / "bars.mp4")
        _, render_job = jobs.add_spec_revision(s, "clp_test", spec_dict(sha, meta=META))
    yield data, engine, sha, render_job
    engine.dispose()


def export_rows(engine):
    with db.session(engine) as s:
        return s.exec(select(Export)).all(), s.exec(select(Job).where(Job.stage == "export")).all()


def render_and_export(data):
    with Worker(data) as w:
        assert w.run_once()  # render
        assert w.run_once()  # export, queued by the render's success
        assert not w.run_once()


def test_t13_manifest_pins_revision_credit_and_sha_and_repeat_returns_same_export(setup):
    data, engine, _, render_job = setup
    render_and_export(data)

    with db.session(engine) as s:
        render = s.exec(select(Render).where(Render.job_id == render_job)).one()
        asset = s.get(Asset, render.asset_id)
        exp = s.exec(select(Export).where(Export.render_id == render.id)).one()
        job = s.exec(select(Job).where(Job.stage == "export")).one()
    assert (job.status, job.run_key, job.clip_id) == ("succeeded", f"export:{render.id}", "clp_test")
    assert exp.status == "ready" and exp.relative_dir == f"outbox/{exp.id}"

    out = data / exp.relative_dir
    assert sorted(p.name for p in out.iterdir()) == ["clip.mp4", "manifest.json", "metadata.txt"]
    manifest = json.loads((out / "manifest.json").read_text())
    assert json.loads(exp.manifest_json) == manifest
    assert manifest["export_id"] == exp.id and manifest["render_id"] == render.id
    assert manifest["spec_revision"] == 1 and manifest["clip_id"] == "clp_test"
    assert manifest["credit"] == META["credit"]
    clip_sha = sha256_file(out / "clip.mp4")
    assert manifest["files"]["clip.mp4"]["sha256"] == clip_sha == asset.sha256
    assert manifest["files"]["clip.mp4"]["size_bytes"] == (out / "clip.mp4").stat().st_size
    assert manifest["files"]["clip.mp4"]["frames"] == 60
    assert manifest["files"]["metadata.txt"]["sha256"] == sha256_file(out / "metadata.txt")
    assert manifest["spec_content_hash"] == json.loads(render.manifest_json)["spec_content_hash"]
    assert manifest["source"]["sha256"] == json.loads(render.manifest_json)["source"]["sha256"]

    info = probe(out / "clip.mp4", count_frames=True)
    assert (info.width, info.height, info.video_frames) == (1080, 1920, 60)
    assert (info.video_codec, info.audio_codec) == ("h264", "aac")

    meta_txt = (out / "metadata.txt").read_text()
    assert meta_txt == (
        "Title: He did NOT see that\n"
        "Credit: Lacy (twitch.tv/lacy)\n"
        "Hashtags: #clips #twitch\n"
        "Description:\n"
        "Line one\nLine two {not ass}\n"
    )

    # Repeat export: the same export, no new row, job or folder; files untouched.
    before = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in out.iterdir()}
    with db.session(engine) as s:
        again, new_job = request_export(s, render.id)
    assert (again.id, again.status, new_job) == (exp.id, "ready", None)
    assert json.loads(again.manifest_json) == manifest
    exports, export_jobs = export_rows(engine)
    assert len(exports) == 1 and len(export_jobs) == 1
    assert sorted(p.name for p in (data / "outbox").iterdir()) == [exp.id]
    assert {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in out.iterdir()} == before
    assert not list(data.rglob("*.partial*"))
    assert not (data / "tmp" / str(job.id)).exists()


def test_corrupt_render_file_fails_export_and_manual_retry_reuses_the_export(setup):
    data, engine, _, _ = setup
    with Worker(data) as w:
        assert w.run_once()  # render
        exports, (export_job,) = export_rows(engine)
        with db.session(engine) as s:
            asset = s.exec(select(Asset).where(Asset.kind == "render")).one()
        video = data / asset.relative_path
        good = video.read_bytes()
        bad = bytearray(good)
        bad[len(bad) // 2] ^= 0xFF  # same size, different bytes
        video.write_bytes(bytes(bad))

        assert w.run_once()  # export
        with db.session(engine) as s:
            job = s.get(Job, export_job.id)
            exp = s.exec(select(Export)).one()
        assert (job.status, job.error_code) == ("failed", "export_mismatch")
        assert exp.status == "failed" and exp.manifest_json is None
        assert not (data / "outbox").exists() or list((data / "outbox").iterdir()) == []

        video.write_bytes(good)
        with db.session(engine) as s:
            retry_id = jobs.retry(s, export_job.id)
            assert s.get(Export, exp.id, populate_existing=True).status == "pending"
        assert w.run_once()

    with db.session(engine) as s:
        retry = s.get(Job, retry_id)
        exp2 = s.exec(select(Export)).one()
    assert retry.status == "succeeded", retry.error_message
    assert (exp2.id, exp2.status) == (exp.id, "ready")
    assert sha256_file(data / exp2.relative_dir / "clip.mp4") == asset.sha256


def test_only_the_current_revision_is_exported(setup):
    data, engine, sha, _ = setup
    with db.session(engine) as s:
        jobs.add_spec_revision(s, "clp_test", spec_dict(sha))  # revision 2, queued after revision 1
    with Worker(data) as w:
        assert w.run_once()  # revision 1 renders, but the clip has moved on
        exports, export_jobs = export_rows(engine)
        assert exports == [] and export_jobs == []
        assert w.run_once()  # revision 2
        exports, export_jobs = export_rows(engine)
        assert len(exports) == 1 and len(export_jobs) == 1
        with db.session(engine) as s:
            assert s.get(Render, exports[0].render_id).spec_revision == 2
            assert s.get(Clip, "clp_test").ready_render_id == exports[0].render_id


def test_cancelled_export_job_publishes_nothing_and_a_repeat_request_requeues_it(setup):
    data, engine, _, _ = setup
    with Worker(data) as w:
        assert w.run_once()
        _, (export_job,) = export_rows(engine)
        with db.session(engine) as s:
            assert jobs.request_cancel(s, export_job.id) == "cancelled"
        assert not w.run_once()
        (exp,), _ = export_rows(engine)
        assert exp.status == "cancelled"
        assert not (data / "outbox").exists()

        with db.session(engine) as s:
            again, job_id = request_export(s, exp.render_id)
            assert (again.id, again.status) == (exp.id, "pending") and job_id is not None
            assert request_export(s, exp.render_id) == (again, None)  # already queued: no second job
        assert w.run_once()
    (exp2,), export_jobs = export_rows(engine)
    assert (exp2.id, exp2.status) == (exp.id, "ready") and len(export_jobs) == 2


class CancelMidRun(ExportStage):
    """Cancel arrives while the export runs (after the claim, before publish)."""

    def run(self, ctx):
        ctx.cancel.set()
        return super().run(ctx)


def test_cancel_while_running_publishes_nothing(setup):
    data, engine, _, _ = setup
    with Worker(data) as w:
        assert w.run_once()  # render
    with Worker(data, stages={"export": CancelMidRun()}) as w:
        assert w.run_once()
    (exp,), (job,) = export_rows(engine)
    assert (job.status, exp.status) == ("cancelled", "cancelled")
    assert not (data / "outbox").exists() or list((data / "outbox").iterdir()) == []
    assert not (data / "tmp" / str(job.id)).exists()


def test_decode_check_rejects_a_render_whose_frame_count_differs(setup):
    data, engine, _, _ = setup
    with Worker(data) as w:
        assert w.run_once()  # render
        with db.session(engine) as s:
            render = s.exec(select(Render).where(Render.status == "ready")).one()
            manifest = json.loads(render.manifest_json)
            manifest["output"]["frames"] = 59
            render.manifest_json = json.dumps(manifest)
            s.add(render)
            s.commit()
        assert w.run_once()  # export
    (exp,), (job,) = export_rows(engine)
    assert (job.status, job.error_code, exp.status) == ("failed", "export_invalid", "failed")
    assert "60 frames" in job.error_message
    assert not (data / "outbox").exists() or list((data / "outbox").iterdir()) == []


def test_published_folder_whose_commit_failed_is_adopted_by_the_retry(setup):
    data, engine, _, _ = setup
    render_and_export(data)
    (exp,), (job,) = export_rows(engine)
    out = data / exp.relative_dir
    before = {p.name: (p.stat().st_mtime_ns, sha256_file(p)) for p in out.iterdir()}
    manifest = json.loads(exp.manifest_json)
    # As if the success commit failed after the rename: job and export failed, folder in place.
    with db.session(engine) as s:
        j = s.get(Job, job.id)
        j.status, j.error_code = "failed", "internal"
        e = s.get(Export, exp.id)
        e.status, e.manifest_json = "failed", None
        s.add(j)
        s.add(e)
        s.commit()
        _, retry_id = request_export(s, exp.render_id)
    w = Worker(data)
    w._remove_unrecorded_exports = lambda: None  # keep the folder: this is the no-restart path
    with w:
        assert w.run_once()
    with db.session(engine) as s:
        assert s.get(Job, retry_id).status == "succeeded"
        e = s.get(Export, exp.id)
    assert e.status == "ready" and json.loads(e.manifest_json) == manifest
    assert {p.name: (p.stat().st_mtime_ns, sha256_file(p)) for p in out.iterdir()} == before


def test_restart_removes_unrecorded_outbox_folder_and_fails_the_running_export(setup):
    data, engine, _, _ = setup
    with Worker(data) as w:
        assert w.run_once()
        # A worker claims the export, publishes the folder and dies before committing.
        with db.session(engine) as s:
            job = jobs.claim(s)
            assert job.stage == "export"
            exp = s.exec(select(Export)).one()
            exp.status = "running"
            s.add(exp)
            s.commit()
        orphan = data / exp.relative_dir
        orphan.mkdir(parents=True)
        (orphan / "clip.mp4").write_bytes(b"not committed")

    with Worker(data) as w:
        assert not orphan.exists()
        with db.session(engine) as s:
            assert s.get(Job, job.id).status == "interrupted"
            assert s.get(Export, exp.id).status == "failed"
            retry_id = jobs.retry(s, job.id)
        assert w.run_once()
        with db.session(engine) as s:
            assert s.get(Job, retry_id).status == "succeeded"
            assert s.get(Export, exp.id).status == "ready"
    with Worker(data):  # a ready export survives the next restart
        assert (orphan / "manifest.json").is_file()


def test_request_export_refuses_a_render_that_is_not_ready(tmp_path):
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        make_clip(s)
        jobs.add_spec_revision(s, "clp_test", spec_dict("a" * 64))
        render = s.exec(select(Render)).one()
        with pytest.raises(ExportStateError):
            request_export(s, render.id)
        with pytest.raises(KeyError):
            request_export(s, "rnd_nope")
    assert export_rows(engine) == ([], [])
    engine.dispose()


def test_metadata_text_with_empty_meta():
    spec = make_spec("talking-head", [(0, 2_000)])
    assert metadata_text(spec) == "Title: \nCredit: Test\nHashtags: \nDescription:\n"
