import threading

import pytest
from pydantic import ValidationError
from sqlalchemy import func
from sqlmodel import select

from app import db, jobs
from app.jobs import NewJob, Outcome
from app.models import Clip, ClipSpecRow, Job, Render, now_ms
from tests.dbutil import make_clip, migrated_engine
from tests.specs import make_spec


@pytest.fixture
def engine(tmp_path):
    engine = migrated_engine(tmp_path)
    yield engine
    engine.dispose()


def count(s, model) -> int:
    return s.exec(select(func.count()).select_from(model)).one()


# T10: two claims on one pending job -----------------------------------------


def test_t10_two_concurrent_claims_on_one_job(tmp_path, engine):
    with db.session(engine) as s:
        jobs.enqueue(s, NewJob(stage="noop", run_key="k1"))
        s.commit()

    # Two separate engines = two independent SQLite connections, like two processes.
    engines = [db.make_engine(tmp_path / "app.db") for _ in range(2)]
    barrier = threading.Barrier(2)
    results: list = [None, None]

    def claimer(i: int) -> None:
        with db.session(engines[i]) as s:
            barrier.wait()
            results[i] = jobs.claim(s)

    threads = [threading.Thread(target=claimer, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for e in engines:
        e.dispose()

    claimed = [r for r in results if r is not None]
    assert len(claimed) == 1
    with db.session(engine) as s:
        assert s.exec(select(Job.status)).all() == ["running"]


def test_t10_many_claimers_never_share_a_job(tmp_path, engine):
    with db.session(engine) as s:
        for i in range(20):
            jobs.enqueue(s, NewJob(stage="noop", run_key=f"k{i}"))
        s.commit()
    engines = [db.make_engine(tmp_path / "app.db") for _ in range(4)]
    got: list[list[int]] = [[] for _ in engines]

    def claimer(i: int) -> None:
        with db.session(engines[i]) as s:
            while (job := jobs.claim(s)) is not None:
                got[i].append(job.id)

    threads = [threading.Thread(target=claimer, args=(i,)) for i in range(len(engines))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for e in engines:
        e.dispose()
    flat = [j for g in got for j in g]
    assert sorted(flat) == list(range(1, 21))


def test_claim_order_and_due_time(engine):
    now = now_ms()
    with db.session(engine) as s:
        a = jobs.enqueue(s, NewJob(stage="noop", run_key="a"))
        b = jobs.enqueue(s, NewJob(stage="noop", run_key="b", priority=5))
        jobs.enqueue(s, NewJob(stage="noop", run_key="later", priority=9, not_before=now + 60_000))
        s.commit()
        assert jobs.claim(s, now).id == b  # higher priority first
        assert jobs.claim(s, now).id == a
        assert jobs.claim(s, now) is None  # "later" is not due
        assert jobs.claim(s, now + 60_000).run_key == "later"


def test_duplicate_run_key_is_not_inserted(engine):
    with db.session(engine) as s:
        assert jobs.enqueue(s, NewJob(stage="noop", run_key="same")) is not None
        assert jobs.enqueue(s, NewJob(stage="noop", run_key="same")) is None
        s.commit()
        assert count(s, Job) == 1


def test_success_writes_artifact_and_next_jobs_in_one_transaction(engine):
    with db.session(engine) as s:
        make_clip(s)
        jobs.enqueue(s, NewJob(stage="first", run_key="first"))
        s.commit()
        job = jobs.claim(s)

        def apply(sess):
            clip = sess.get(Clip, "clp_test")
            clip.status = "packaging"
            sess.add(clip)

        ids = jobs.succeed(s, job.id, Outcome(apply=apply, next_jobs=[
            NewJob(stage="second", run_key="second"), NewJob(stage="second", run_key="second")]))
        assert len(ids) == 1
        assert s.get(Job, job.id, populate_existing=True).status == "succeeded"
        assert s.get(Clip, "clp_test", populate_existing=True).status == "packaging"


def test_success_rolls_back_everything_if_apply_fails(engine):
    with db.session(engine) as s:
        make_clip(s)
        jobs.enqueue(s, NewJob(stage="first", run_key="first"))
        s.commit()
        job = jobs.claim(s)

        def apply(sess):
            clip = sess.get(Clip, "clp_test")
            clip.status = "packaging"
            sess.add(clip)
            sess.flush()
            raise RuntimeError("disk full")

        with pytest.raises(RuntimeError):
            jobs.succeed(s, job.id, Outcome(apply=apply, next_jobs=[NewJob(stage="second", run_key="second")]))
        assert s.get(Job, job.id, populate_existing=True).status == "running"
        assert s.get(Clip, "clp_test", populate_existing=True).status == "queued"
        assert count(s, Job) == 1


def test_success_is_never_overwritten(engine):
    with db.session(engine) as s:
        jobs.enqueue(s, NewJob(stage="noop", run_key="k"))
        s.commit()
        job = jobs.claim(s)
        jobs.succeed(s, job.id, Outcome())
        with pytest.raises(jobs.JobStateError):
            jobs.fail(s, job.id, "x", "y")
        with pytest.raises(jobs.JobStateError):
            jobs.retry(s, job.id)
        assert s.get(Job, job.id, populate_existing=True).status == "succeeded"


def test_transient_failure_retries_twice_then_stops(engine):
    with db.session(engine) as s:
        jobs.enqueue(s, NewJob(stage="noop", run_key="dl"))
        s.commit()
        delays = []
        for _ in range(3):
            job = jobs.claim(s, now=10**15)
            before = now_ms()
            retry_id = jobs.fail(s, job.id, "network", "timeout", transient=True)
            if retry_id is not None:
                retry = s.get(Job, retry_id)
                delays.append(round((retry.not_before - before) / 1000))
                assert retry.attempt == job.attempt + 1 and retry.status == "pending"
        assert retry_id is None
        assert delays == [30, 120]
        assert [j.status for j in s.exec(select(Job).order_by(Job.id))] == ["failed"] * 3


def test_permanent_failure_does_not_retry(engine):
    with db.session(engine) as s:
        jobs.enqueue(s, NewJob(stage="noop", run_key="v"))
        s.commit()
        job = jobs.claim(s)
        assert jobs.fail(s, job.id, "validation", "bad spec") is None
        assert count(s, Job) == 1


def test_cancelled_job_cannot_be_retried(engine):
    with db.session(engine) as s:
        a = jobs.enqueue(s, NewJob(stage="noop", run_key="a"))
        s.commit()
        jobs.request_cancel(s, a)
        with pytest.raises(jobs.JobStateError):
            jobs.retry(s, a)


def test_render_retry_gets_its_own_render_row_at_once(engine):
    data = make_spec("stacked-facecam", [(0, 10_000)]).model_dump(mode="json")
    with db.session(engine) as s:
        make_clip(s)
        _, job_id = jobs.add_spec_revision(s, "clp_test", data)
        assert jobs.claim(s).id == job_id
        retry_id = jobs.fail(s, job_id, "io", "temporary", transient=True, on_end=jobs.end_render)
        old = jobs.render_for_job(s, job_id)
        new = jobs.render_for_job(s, retry_id)
        assert old.status == "failed"
        assert (new.status, new.spec_revision) == ("pending", 1) and new.id != old.id
        assert s.get(Clip, "clp_test", populate_existing=True).status == "rendering"


def test_cancel_pending_and_running(engine):
    with db.session(engine) as s:
        a = jobs.enqueue(s, NewJob(stage="noop", run_key="a"))
        b = jobs.enqueue(s, NewJob(stage="noop", run_key="b"))
        s.commit()
        assert jobs.request_cancel(s, a) == "cancelled"
        running = jobs.claim(s)
        assert running.id == b
        assert jobs.request_cancel(s, b) == "running"
        assert jobs.heartbeat(s, b) is True  # the worker sees the flag on its next heartbeat


# T03 (finish): an invalid spec creates no job --------------------------------


def _rows(s):
    return count(s, Job), count(s, ClipSpecRow), count(s, Render)


@pytest.mark.parametrize("mutate", [
    lambda d: d["segments"][0].update(source_in_ms=-1),
    lambda d: d["segments"][0].update(source_out_ms=d["segments"][0]["source_in_ms"]),
    lambda d: d["segments"][0].update(source_in_ms=5_000, source_out_ms=1_000),  # inverted
    lambda d: d["layers"].append(dict(d["layers"][0])),  # duplicate id
    lambda d: d.update(schema_version=2),
    lambda d: d["audio"].update(source_gain_db=float("nan")),
    lambda d: d["layers"][0].update(filter="crop=1:1"),
])
def test_t03_invalid_spec_creates_no_job(engine, mutate):
    data = make_spec("stacked-facecam", [(0, 10_000)]).model_dump(mode="json")
    mutate(data)
    with db.session(engine) as s:
        make_clip(s)
        with pytest.raises(ValidationError):
            jobs.add_spec_revision(s, "clp_test", data)
        assert _rows(s) == (0, 0, 0)
        assert s.get(Clip, "clp_test", populate_existing=True).current_revision is None


def test_spec_for_another_clip_creates_no_job(engine):
    data = make_spec("stacked-facecam", [(0, 10_000)]).model_dump(mode="json")
    data["clip_id"] = "clp_other"
    with db.session(engine) as s:
        make_clip(s)
        with pytest.raises(ValueError, match="clip_id"):
            jobs.add_spec_revision(s, "clp_test", data)
        assert _rows(s) == (0, 0, 0)


def test_valid_spec_queues_one_render(engine):
    data = make_spec("stacked-facecam", [(0, 10_000)]).model_dump(mode="json")
    data["revision"] = 7  # the server assigns revisions
    with db.session(engine) as s:
        make_clip(s)
        spec, job_id = jobs.add_spec_revision(s, "clp_test", data)
        assert spec.revision == 1
        spec2, job_id2 = jobs.add_spec_revision(s, "clp_test", data)
        assert spec2.revision == 2 and job_id2 != job_id
        assert _rows(s) == (2, 2, 2)
        render = s.exec(select(Render).where(Render.job_id == job_id)).one()
        assert (render.spec_revision, render.status) == (1, "pending")
        clip = s.get(Clip, "clp_test", populate_existing=True)
        assert (clip.current_revision, clip.status) == (2, "rendering")
        assert s.get(Job, job_id).stage == "render"


def test_claim_sql_needs_returning():
    # UPDATE ... RETURNING needs SQLite 3.35+ (docs/SPEC.md "Worker loop").
    import sqlite3

    assert tuple(map(int, sqlite3.sqlite_version.split("."))) >= (3, 35, 0)
    assert "RETURNING" in str(jobs._CLAIM_SQL)
