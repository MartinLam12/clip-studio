"""POST /generations/{id}/cancel, POST /generations/{id}/retry and per-clip regenerate (W5-R1).

docs/SPEC.md "API and routes":
  cancel  Stop new jobs and the active subprocess; keep ready clips.
  retry   Retry failed or interrupted items only; reuse valid cached ASR.

Jobs are moved by hand here, with each stage's real ``on_end`` hook, so the
clip and generation rows end exactly as the worker leaves them. Stopping a
running subprocess mid-render is T43 (W6-C1).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlalchemy import update
from sqlmodel import select

from app import db, export, generations, jobs
from app.models import Asset, Export
from app.jobs import Outcome
from app.models import Clip, Generation, Job, Render, Vod
from app.main import create_app
from app.worker import Worker
from tests.fakes import fake_stages
from tests.specs import make_spec

URL = "https://www.twitch.tv/videos/123456789"
THREE = [{"start_ms": 10_000 * i, "end_ms": 10_000 * i + 5_000} for i in range(1, 4)]


@pytest.fixture
def data_dir(tmp_path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    with api_client(create_app(data_dir)) as c:
        yield c


@pytest.fixture
def engine(client, data_dir):
    e = db.make_engine(data_dir / "app.db")
    yield e
    e.dispose()


@pytest.fixture
def stages():
    return fake_stages({})[1]


def create(client, key="k1", **over) -> dict:
    body = {"source_url": URL, "permission_confirmed": True, "mode": "manual", "intervals": THREE} | over
    res = client.post("/generations", json=body, headers={"Idempotency-Key": key})
    assert res.status_code == 202, res.text
    return res.json()


def assert_error(res, status: int, code: str) -> None:
    assert res.status_code == status, res.text
    assert res.json()["code"] == code, res.json()


def job_of(engine, stage: str, clip_id: str | None = None, *, latest: bool = True) -> Job:
    with db.session(engine) as s:
        q = select(Job).where(Job.stage == stage)
        if clip_id is not None:
            q = q.where(Job.clip_id == clip_id)
        rows = s.exec(q.order_by(Job.id)).all()
        return rows[-1] if latest else rows[0]


def _running(s, job_id: int) -> None:
    s.execute(update(Job).where(Job.id == job_id, Job.status == "pending").values(status="running"))
    s.commit()
    assert s.get(Job, job_id, populate_existing=True).status == "running"


def end_job(engine, stages, job_id: int, status: str = "failed", code: str = "boom") -> None:
    """Run nothing; end the job as the worker would (with its stage's on_end)."""
    with db.session(engine) as s:
        _running(s, job_id)
        stage = stages[s.get(Job, job_id).stage]
        jobs.fail(s, job_id, code, f"{code} happened", status=status, on_end=stage.on_end)


def succeed(engine, job_id: int, outcome: Outcome | None = None) -> None:
    with db.session(engine) as s:
        _running(s, job_id)
        jobs.succeed(s, job_id, outcome or Outcome())


def ingest_ok(engine, vod_id: str) -> None:
    """The VOD's ingest succeeded: VOD ready, waiting generations started."""
    job = job_of(engine, "ingest")

    def apply(s):
        vod = s.get(Vod, vod_id)
        vod.state, vod.duration_ms = "ready", 3_600_000
        s.add(vod)
        s.flush()
        generations.start_waiting(s, vod_id)

    succeed(engine, job.id, Outcome(apply=apply))


def transcribe_ok(engine, gen_id: str) -> list[str]:
    """Transcription succeeded: one package job per clip. Returns the clip ids in rank order."""
    with db.session(engine) as s:
        gen = s.get(Generation, gen_id)
        items = generations.selection(gen)["clips"]
    nxt = [jobs.NewJob(stage="package", run_key=generations.package_run_key(i["clip_id"]),
                       generation_id=gen_id, vod_id=gen.vod_id, clip_id=i["clip_id"]) for i in items]
    succeed(engine, job_of(engine, "transcribe").id, Outcome(next_jobs=nxt))
    return [i["clip_id"] for i in items]


def package_ok(engine, clip_id: str) -> int:
    """Packaging succeeded: spec revision 1 and its pending render. Returns the render job id."""
    data = make_spec("safe-fit-blur", [(1_000, 4_000)]).model_dump(mode="json") | {"clip_id": clip_id}

    def apply(s):
        jobs.add_spec_revision(s, clip_id, data, commit=False)
        generations.refresh_state(s, s.get(Clip, clip_id).generation_id)

    succeed(engine, job_of(engine, "package", clip_id).id, Outcome(apply=apply))
    return job_of(engine, "render", clip_id).id


def render_ok(engine, clip_id: str) -> None:
    """The render published: the clip is ready and its export is queued (as render_stage does)."""
    job = job_of(engine, "render", clip_id)

    def apply(s):
        r = jobs.render_for_job(s, job.id)
        clip = s.get(Clip, clip_id)
        vod_id = s.get(Generation, clip.generation_id).vod_id
        s.add(Asset(id=f"ast_{r.id}", vod_id=vod_id, kind="render", relative_path=f"media/{vod_id}/{r.id}.mp4",
                    sha256="c" * 64, size_bytes=1))
        s.flush()
        r.status, r.asset_id = "ready", f"ast_{r.id}"
        clip.ready_render_id, clip.status = r.id, "ready"
        s.add_all([r, clip])
        s.flush()
        export.request_export(s, r.id, commit=False)
        generations.refresh_state(s, clip.generation_id)

    succeed(engine, job.id, Outcome(apply=apply))


def export_ok(engine, clip_id: str) -> None:
    job = job_of(engine, "export", clip_id)

    def apply(s):
        exp = jobs.export_for_job(s, job)
        exp.status = "ready"
        s.add(exp)

    succeed(engine, job.id, Outcome(apply=apply))
    with db.session(engine) as s:
        generations.refresh_state(s, job.generation_id)
        s.commit()


def gen_view(client, gen_id) -> dict:
    return client.get(f"/generations/{gen_id}").json()


def clips_view(client, gen_id) -> list[dict]:
    return client.get(f"/generations/{gen_id}/clips").json()["clips"]


def statuses(engine, gen_id) -> dict[str, str]:
    with db.session(engine) as s:
        return {c.id: c.status for c in s.exec(select(Clip).where(Clip.generation_id == gen_id)).all()}


@pytest.fixture
def mid_render(client, engine):
    """Three clips: A ready and exported, B's render running, C's package pending."""
    out = create(client)
    ingest_ok(engine, out["vod_id"])
    a, b, c = transcribe_ok(engine, out["generation_id"])
    package_ok(engine, a)
    render_ok(engine, a)
    export_ok(engine, a)
    b_render = package_ok(engine, b)
    with db.session(engine) as s:
        _running(s, b_render)
    return {**out, "a": a, "b": b, "c": c, "b_render": b_render}


# --- cancel ---------------------------------------------------------------

def test_cancel_stops_pending_jobs_flags_running_and_keeps_ready_clips(client, engine, stages, mid_render):
    g = mid_render
    res = client.post(f"/generations/{g['generation_id']}/cancel")
    assert res.status_code == 202, res.text
    # B's render was asked to stop but is still running: not final yet, so
    # the gallery keeps polling and sees whether B's publish wins.
    assert (res.json()["state"], res.json()["stage"]) == ("running", "cancelling")
    assert res.json()["retryable"] is False

    with db.session(engine) as s:
        c_pkg = s.exec(select(Job).where(Job.stage == "package", Job.clip_id == g["c"])).one()
        assert (c_pkg.status, c_pkg.error_code) == ("cancelled", "cancelled")
        b_job = s.get(Job, g["b_render"])
        assert (b_job.status, b_job.cancel_requested) == ("running", True)  # the worker stops its group
        assert s.exec(select(Job).where(Job.status == "pending")).all() == []
        gen = s.get(Generation, g["generation_id"])
        assert gen.cancel_requested and gen.state == "running" and gen.finished_at is None
    st = statuses(engine, g["generation_id"])
    assert (st[g["a"]], st[g["b"]], st[g["c"]]) == ("ready", "rendering", "cancelled")

    # The worker sees the flag and ends the running render cancelled.
    end_job(engine, stages, g["b_render"], status="cancelled", code="cancelled")
    with db.session(engine) as s:
        gen = s.get(Generation, g["generation_id"])
        assert gen.state == "cancelled" and gen.finished_at is not None
    st = statuses(engine, g["generation_id"])
    assert (st[g["a"]], st[g["b"]], st[g["c"]]) == ("ready", "cancelled", "cancelled")
    clips = clips_view(client, g["generation_id"])
    assert clips[0]["render"] is not None  # the ready clip is still downloadable
    assert all(c["retry"] is None for c in clips)
    assert gen_view(client, g["generation_id"])["state"] == "cancelled"


def test_cancel_twice_is_a_noop_and_a_finished_generation_is_409(client, engine, stages, mid_render):
    g = mid_render
    assert client.post(f"/generations/{g['generation_id']}/cancel").status_code == 202
    again = client.post(f"/generations/{g['generation_id']}/cancel")
    assert again.status_code == 202 and again.json()["stage"] == "cancelling"  # B's render still stopping

    other = create(client, key="k2", intervals=THREE[:1])
    end_job(engine, stages, job_of(engine, "transcribe").id)
    assert gen_view(client, other["generation_id"])["state"] == "failed"
    assert_error(client.post(f"/generations/{other['generation_id']}/cancel"), 409, "wrong_state")
    assert_error(client.post("/generations/gen_nope/cancel"), 404, "not_found")


def test_cancel_while_importing_never_starts_the_generation(client, engine):
    out = create(client)
    assert client.post(f"/generations/{out['generation_id']}/cancel").status_code == 202
    assert job_of(engine, "ingest").status == "pending"  # shared by the VOD; left to finish
    ingest_ok(engine, out["vod_id"])
    with db.session(engine) as s:
        assert s.exec(select(Job).where(Job.stage == "transcribe")).all() == []
    assert set(statuses(engine, out["generation_id"]).values()) == {"cancelled"}


def test_cancel_auto_generation_cancels_pending_analysis(client, engine):
    vod_ready = create(client, key="k0")  # makes the VOD ready first
    ingest_ok(engine, vod_ready["vod_id"])
    out = create(client, key="k1", mode="auto", intervals=None)
    assert job_of(engine, "analyze").status == "pending"
    assert client.post(f"/generations/{out['generation_id']}/cancel").json()["state"] == "cancelled"
    assert job_of(engine, "analyze").status == "cancelled"


def test_flagged_job_that_finishes_anyway_queues_nothing_new(client, engine, data_dir, mid_render):
    """The publish wins, but its next jobs (here: the export) do not start."""
    g = mid_render
    client.post(f"/generations/{g['generation_id']}/cancel")
    render_ok(engine, g["b"])  # the running render published before it saw the flag
    b_export = job_of(engine, "export", g["b"])
    assert b_export.status == "pending"  # queued by the render's success
    with db.session(engine) as s:
        Worker._after_cancelled_success(s, g["b_render"])
    with db.session(engine) as s:
        assert s.exec(select(Job).where(Job.status.in_(("pending", "running")))).all() == []
        assert s.get(Job, b_export.id).status == "cancelled"
        assert s.exec(select(Export).where(Export.render_id == s.get(Clip, g["b"]).ready_render_id)).one().status \
            == "cancelled"
    assert statuses(engine, g["generation_id"])[g["b"]] == "ready"  # the publish won
    view = gen_view(client, g["generation_id"])
    assert view["state"] == "cancelled" and view["counts"]["ready"] == 2
    b = next(c for c in clips_view(client, g["generation_id"]) if c["id"] == g["b"])
    assert b["render"] is not None and b["retry"] is None


def test_after_cancelled_success_ignores_unflagged_jobs(client, engine, mid_render):
    """An edit render in a cancelled generation was never asked to stop: its export still runs."""
    g = mid_render
    client.post(f"/generations/{g['generation_id']}/cancel")
    with db.session(engine) as s:
        a_render = job_of(engine, "render", g["a"])
        assert not a_render.cancel_requested
        pending = jobs.enqueue(s, jobs.NewJob(stage="export", run_key="export:other", generation_id=g["generation_id"]))
        s.commit()
        Worker._after_cancelled_success(s, a_render.id)
        assert s.get(Job, pending).status == "pending"


# --- retry ----------------------------------------------------------------

def test_retry_requeues_only_failed_and_interrupted_items(client, engine, stages, mid_render):
    g = mid_render
    end_job(engine, stages, g["b_render"], status="interrupted", code="interrupted")
    end_job(engine, stages, job_of(engine, "package", g["c"]).id, code="section_failed")
    view = gen_view(client, g["generation_id"])
    assert view["state"] == "partial" and view["counts"]["failed"] == 2 and view["retryable"] is True
    clips = clips_view(client, g["generation_id"])
    assert [c["retry"] and c["retry"]["stage"] for c in clips] == [None, "render", "package"]

    res = client.post(f"/generations/{g['generation_id']}/retry")
    assert res.status_code == 202, res.text
    retried = res.json()["retried"]
    assert sorted((r["stage"], r["clip_id"]) for r in retried) == [("package", g["c"]), ("render", g["b"])]
    assert res.json()["generation"]["state"] == "running"

    with db.session(engine) as s:
        pending = s.exec(select(Job).where(Job.status == "pending")).all()
        assert sorted((j.stage, j.attempt) for j in pending) == [("package", 2), ("render", 2)]
        new_render = jobs.render_for_job(s, next(j.id for j in pending if j.stage == "render"))
        assert (new_render.spec_revision, new_render.status) == (1, "pending")
    st = statuses(engine, g["generation_id"])
    assert (st[g["a"]], st[g["b"]], st[g["c"]]) == ("ready", "rendering", "queued")
    assert all(c["retry"] is None and c["error"] is None for c in clips_view(client, g["generation_id"]))

    assert gen_view(client, g["generation_id"])["retryable"] is False
    assert_error(client.post(f"/generations/{g['generation_id']}/retry"), 409, "nothing_to_retry")


def test_retry_after_failed_transcription_requeues_unstarted_clips(client, engine, stages):
    out = create(client)
    ingest_ok(engine, out["vod_id"])
    end_job(engine, stages, job_of(engine, "transcribe").id, code="asr_failed")
    assert set(statuses(engine, out["generation_id"]).values()) == {"failed"}
    assert all(c["retry"] is None for c in clips_view(client, out["generation_id"]))  # not a clip's own job

    res = client.post(f"/generations/{out['generation_id']}/retry")
    assert res.status_code == 202, res.text
    assert [(r["stage"], r["clip_id"]) for r in res.json()["retried"]] == [("transcribe", None)]
    assert set(statuses(engine, out["generation_id"]).values()) == {"queued"}
    assert gen_view(client, out["generation_id"])["state"] == "running"
    t = job_of(engine, "transcribe")
    assert (t.status, t.attempt, t.run_key) == ("pending", 2, f"transcribe:{out['generation_id']}#retry2")


def _failed_shared_ingest(client, engine, stages) -> tuple[dict, dict]:
    """Two generations on one VOD whose ingest failed."""
    a = create(client, key="a")
    b = create(client, key="b", intervals=THREE[:1])
    end_job(engine, stages, job_of(engine, "ingest").id, code="network")
    assert gen_view(client, a["generation_id"])["state"] == "failed"
    assert gen_view(client, b["generation_id"])["state"] == "failed"
    return a, b


def started(engine) -> list[str]:
    with db.session(engine) as s:
        return list(s.exec(select(Job.generation_id).where(Job.stage == "transcribe").order_by(Job.id)).all())


def test_retry_after_failed_ingest_reimports_the_vod(client, engine, stages):
    a, b = _failed_shared_ingest(client, engine, stages)
    res = client.post(f"/generations/{a['generation_id']}/retry")
    assert [r["stage"] for r in res.json()["retried"]] == ["ingest"]
    assert res.json()["generation"]["state"] == "queued"
    assert set(statuses(engine, a["generation_id"]).values()) == {"queued"}
    with db.session(engine) as s:
        assert s.get(Vod, a["vod_id"]).state == "importing"
    ingest_ok(engine, a["vod_id"])
    assert started(engine) == [a["generation_id"]]  # b had already failed, so start_waiting skipped it

    # b's retry sees the VOD ready and starts it, with its clips queued again.
    assert gen_view(client, b["generation_id"])["retryable"] is True
    res = client.post(f"/generations/{b['generation_id']}/retry")
    assert res.status_code == 202, res.text
    assert [(r["stage"], r["retry_of"]) for r in res.json()["retried"]] == [("transcribe", None)]
    assert set(statuses(engine, b["generation_id"]).values()) == {"queued"}


def test_retry_while_the_shared_ingest_is_already_reimporting(client, engine, stages):
    a, b = _failed_shared_ingest(client, engine, stages)
    client.post(f"/generations/{a['generation_id']}/retry")
    # The VOD is importing again: b goes back to waiting for it.
    assert gen_view(client, b["generation_id"])["retryable"] is True
    res = client.post(f"/generations/{b['generation_id']}/retry")
    assert res.status_code == 202, res.text
    assert res.json()["retried"] == [] and res.json()["generation"]["state"] == "queued"
    assert set(statuses(engine, b["generation_id"]).values()) == {"queued"}
    assert gen_view(client, b["generation_id"])["retryable"] is False
    ingest_ok(engine, a["vod_id"])
    assert sorted(started(engine)) == sorted([a["generation_id"], b["generation_id"]])


def test_retry_auto_analysis(client, engine, stages):
    first = create(client, key="k0")
    ingest_ok(engine, first["vod_id"])
    out = create(client, key="k1", mode="auto", intervals=None)
    end_job(engine, stages, job_of(engine, "analyze").id, code="signals_failed")
    assert gen_view(client, out["generation_id"])["state"] == "failed"
    res = client.post(f"/generations/{out['generation_id']}/retry")
    assert [r["stage"] for r in res.json()["retried"]] == ["analyze"]
    assert gen_view(client, out["generation_id"])["state"] == "running"


def test_retry_skips_renders_of_old_revisions_and_cancelled_generations(client, engine, stages, mid_render):
    g = mid_render
    end_job(engine, stages, g["b_render"])
    with db.session(engine) as s:  # an edit moved the clip on to revision 2 (its render pending)
        spec = make_spec("safe-fit-blur", [(1_000, 3_000)]).model_dump(mode="json") | {"clip_id": g["b"]}
        jobs.add_spec_revision(s, g["b"], spec)
    with db.session(engine) as s:
        gen = s.get(Generation, g["generation_id"])
        assert all(j.id != g["b_render"] for j in generations.retry_targets(s, gen))
    # The failed revision-1 render still shows in errors, but retry would refuse it.
    view = gen_view(client, g["generation_id"])
    assert [e["job_id"] for e in view["errors"]] == [g["b_render"]] and view["retryable"] is False
    assert next(c for c in clips_view(client, g["generation_id"]) if c["id"] == g["b"])["retry"] is None

    pkg = job_of(engine, "package", g["c"]).id
    end_job(engine, stages, pkg)  # a failed item, but then cancelled
    assert client.post(f"/generations/{g['generation_id']}/cancel").status_code == 202
    assert_error(client.post(f"/generations/{g['generation_id']}/retry"), 409, "wrong_state")
    assert_error(client.post(f"/jobs/{pkg}/retry"), 409, "wrong_state")  # nor clip by clip
    assert all(c["retry"] is None for c in clips_view(client, g["generation_id"]))
    assert gen_view(client, g["generation_id"])["retryable"] is False
    assert_error(client.post("/generations/gen_nope/retry"), 404, "not_found")


def test_retry_failed_export_of_the_ready_clip(client, engine, stages, mid_render):
    g = mid_render
    render_ok(engine, g["b"])
    end_job(engine, stages, job_of(engine, "package", g["c"]).id)
    end_job(engine, stages, job_of(engine, "export", g["b"]).id, code="disk_full")
    clips = clips_view(client, g["generation_id"])
    assert clips[1]["retry"]["stage"] == "export" and clips[1]["status"] == "ready"
    res = client.post(f"/generations/{g['generation_id']}/retry")
    assert sorted(r["stage"] for r in res.json()["retried"]) == ["export", "package"]


# --- per-clip regenerate (POST /jobs/{id}/retry) ---------------------------

def test_regenerate_one_clip_retries_its_package_job(client, engine, stages, mid_render):
    g = mid_render
    end_job(engine, stages, g["b_render"])
    end_job(engine, stages, job_of(engine, "package", g["c"]).id, code="section_failed")
    c_retry = next(c for c in clips_view(client, g["generation_id"]) if c["id"] == g["c"])["retry"]
    assert c_retry["stage"] == "package"

    res = client.post(f"/jobs/{c_retry['job_id']}/retry")
    assert res.status_code == 202, res.text
    st = statuses(engine, g["generation_id"])
    assert (st[g["b"]], st[g["c"]]) == ("failed", "queued")  # only that clip
    assert gen_view(client, g["generation_id"])["state"] == "running"
    with db.session(engine) as s:
        pending = s.exec(select(Job).where(Job.status == "pending")).all()
        assert [(j.stage, j.clip_id) for j in pending] == [("package", g["c"])]
    assert_error(client.post(f"/jobs/{c_retry['job_id']}/retry"), 409, "wrong_state")  # already retried

    b_retry = next(c for c in clips_view(client, g["generation_id"]) if c["id"] == g["b"])["retry"]
    assert b_retry == {"job_id": g["b_render"], "stage": "render"}
    assert client.post(f"/jobs/{b_retry['job_id']}/retry").status_code == 202
    assert statuses(engine, g["generation_id"])[g["b"]] == "rendering"


# --- review fixes: races and stored state -----------------------------------

def test_cancel_that_commits_during_a_retry_is_not_undone(client, engine, stages, mid_render, monkeypatch):
    """A cancel lands after retry_job's first read but before its insert: 409, nothing queued."""
    g = mid_render
    end_job(engine, stages, g["b_render"])  # B failed while C's package is still pending
    real = jobs.render_for_job

    def cancel_meanwhile(s, job_id):
        with db.session(engine) as other:
            generations.cancel_generation(other, g["generation_id"])
        return real(s, job_id)

    monkeypatch.setattr(jobs, "render_for_job", cancel_meanwhile)
    assert_error(client.post(f"/jobs/{g['b_render']}/retry"), 409, "wrong_state")
    monkeypatch.undo()
    with db.session(engine) as s:
        assert s.exec(select(Job).where(Job.status == "pending")).all() == []
    assert gen_view(client, g["generation_id"])["state"] == "cancelled"


def test_lock_if_not_cancelled(client, engine, mid_render):
    g = mid_render
    with db.session(engine) as s:
        assert generations.lock_if_not_cancelled(s, g["generation_id"]) is True
        s.rollback()
    client.post(f"/generations/{g['generation_id']}/cancel")
    with db.session(engine) as s:
        assert generations.lock_if_not_cancelled(s, g["generation_id"]) is False
        assert generations.lock_if_not_cancelled(s, "gen_nope") is False
        s.rollback()


def test_two_generation_retries_of_the_same_item_give_409_not_500(client, engine, stages, mid_render, monkeypatch):
    """A second retry that read the same (stale) targets hits the run_key guard."""
    g = mid_render
    pkg = job_of(engine, "package", g["c"]).id
    end_job(engine, stages, pkg)
    assert client.post(f"/generations/{g['generation_id']}/retry").status_code == 202
    monkeypatch.setattr(generations, "retry_targets", lambda s, gen: [s.get(Job, pkg)])
    assert_error(client.post(f"/generations/{g['generation_id']}/retry"), 409, "wrong_state")
    monkeypatch.undo()
    with db.session(engine) as s:
        pending = s.exec(select(Job).where(Job.status == "pending", Job.stage == "package")).all()
        assert [j.attempt for j in pending] == [2]


def test_cancelled_analysis_that_fails_anyway_stores_cancelled(client, engine, stages):
    first = create(client, key="k0")
    ingest_ok(engine, first["vod_id"])
    out = create(client, key="k1", mode="auto", intervals=None)
    analyze = job_of(engine, "analyze").id
    with db.session(engine) as s:
        _running(s, analyze)
    assert client.post(f"/generations/{out['generation_id']}/cancel").json()["stage"] == "cancelling"
    # The flagged analysis ends with its own error, not a clean cancel.
    with db.session(engine) as s:
        jobs.fail(s, analyze, "signals_failed", "boom", on_end=stages["analyze"].on_end)
    with db.session(engine) as s:
        assert s.get(Generation, out["generation_id"]).state == "cancelled"
    assert gen_view(client, out["generation_id"])["state"] == "cancelled"
