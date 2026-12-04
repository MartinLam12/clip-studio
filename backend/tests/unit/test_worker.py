import json
import os
import subprocess
import sys
import threading
import time

import pytest
from sqlmodel import select

from app import db, jobs, proc
from app.jobs import NewJob, Outcome
from app.models import ClipSpecRow, Job, Render
from app.worker import JobContext, JobError, Worker, WorkerLocked
from tests.dbutil import make_clip, migrated_engine


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still "exists"; ask ps for its state.
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


def wait_for(cond, timeout=10.0, step=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return False


class Recorder:
    """A stage that records its calls and does what each test tells it."""

    def __init__(self, action=None):
        self.calls: list[int] = []
        self.ended: list[tuple[int, str]] = []
        self.action = action

    def run(self, ctx: JobContext) -> Outcome:
        self.calls.append(ctx.job.id)
        if self.action is not None:
            result = self.action(ctx)
            if result is not None:
                return result
        return Outcome()

    def on_end(self, session, job, status):
        self.ended.append((job.id, status))


def add_job(data_dir, run_key="k", stage="test", status="pending") -> int:
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        job_id = jobs.enqueue(s, NewJob(stage=stage, run_key=run_key))
        if status != "pending":
            job = s.get(Job, job_id)
            job.status = status
            s.add(job)
        s.commit()
    engine.dispose()
    return job_id


def job_row(data_dir, job_id) -> Job:
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        job = s.get(Job, job_id)
    engine.dispose()
    return job


@pytest.fixture
def data_dir(tmp_path):
    migrated_engine(tmp_path).dispose()
    return tmp_path


def test_runs_a_job_and_idles_when_empty(data_dir):
    stage = Recorder()
    job_id = add_job(data_dir)
    with Worker(data_dir, stages={"test": stage}) as w:
        assert w.run_once() is True
        assert w.run_once() is False
    assert stage.calls == [job_id]
    assert job_row(data_dir, job_id).status == "succeeded"
    assert not (data_dir / "tmp" / str(job_id)).exists()


def test_second_worker_is_refused_by_the_lock(data_dir):
    with Worker(data_dir, stages={}):
        with pytest.raises(WorkerLocked):
            Worker(data_dir, stages={}).start()
    with Worker(data_dir, stages={}):  # released on close
        pass


def test_second_worker_process_is_refused(data_dir):
    with Worker(data_dir, stages={}):
        res = subprocess.run([sys.executable, "-m", "app.worker", "--data-dir", str(data_dir)],
                             capture_output=True, text=True, timeout=30)
    assert res.returncode == 1
    assert "another worker holds" in res.stderr


# T11: restart with a job left running ---------------------------------------


def test_t11_restart_marks_running_job_interrupted_and_retry_succeeds(data_dir):
    stage = Recorder()
    job_id = add_job(data_dir, status="running")  # left by a worker that died
    orphan = data_dir / "tmp" / str(job_id)
    orphan.mkdir(parents=True)
    (orphan / "video.partial.mp4").write_bytes(b"partial")
    keep = data_dir / "tmp" / "experiments"
    keep.mkdir()

    with Worker(data_dir, stages={"test": stage}) as w:
        job = job_row(data_dir, job_id)
        assert (job.status, job.error_code) == ("interrupted", "interrupted")
        assert job.finished_at is not None
        assert stage.ended == [(job_id, "interrupted")]
        assert not orphan.exists()  # orphan temp folder deleted
        assert keep.exists()  # not a job folder: left alone
        assert w.run_once() is False  # interrupted jobs do not run again by themselves

        with db.session(w.engine) as s:
            retry_id = jobs.retry(s, job_id)
        assert w.run_once() is True

    assert stage.calls == [retry_id]
    retry = job_row(data_dir, retry_id)
    assert (retry.status, retry.attempt) == ("succeeded", 2)
    assert job_row(data_dir, job_id).status == "interrupted"  # the old row is never reopened


def _orphan_group(tmp, *, started=None):
    tmp.mkdir(parents=True)
    orphan = subprocess.Popen(["sleep", "60"], start_new_session=True)
    rec = {"pgid": orphan.pid, "started": started or proc.process_start(orphan.pid)}
    (tmp / "pgid").write_text(json.dumps(rec))
    return orphan


def test_restart_stops_the_process_group_a_dead_worker_left(data_dir):
    job_id = add_job(data_dir, status="running")
    orphan = _orphan_group(data_dir / "tmp" / str(job_id))
    try:
        with Worker(data_dir, stages={}):
            assert wait_for(lambda: orphan.poll() is not None, timeout=10)
    finally:
        if orphan.poll() is None:
            orphan.kill()
            orphan.wait()


@pytest.mark.parametrize("case", ["reused_id", "job_not_running"])
def test_restart_never_signals_a_group_that_is_not_ours(data_dir, case):
    if case == "reused_id":  # same pgid, different process (start time differs)
        job_id = add_job(data_dir, status="running")
        orphan = _orphan_group(data_dir / "tmp" / str(job_id), started="Thu Jan  1 00:00:00 1970")
    else:  # a stale folder of a job that is not running
        job_id = add_job(data_dir, status="failed")
        orphan = _orphan_group(data_dir / "tmp" / str(job_id))
    try:
        with Worker(data_dir, stages={}):
            time.sleep(0.3)
            assert orphan.poll() is None
            assert not (data_dir / "tmp" / str(job_id)).exists()  # the folder still goes
    finally:
        orphan.kill()
        orphan.wait()


def test_restart_removes_published_render_folders_without_a_ready_row(data_dir):
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        make_clip(s)
        s.add(ClipSpecRow(clip_id="clp_test", revision=1, schema_version=1, spec_json="{}", content_hash="h"))
        s.flush()
        s.add(Render(id="rnd_ready", clip_id="clp_test", spec_revision=1, status="ready"))
        s.add(Render(id="rnd_failed", clip_id="clp_test", spec_revision=1, status="failed"))
        s.commit()
    engine.dispose()
    base = data_dir / "media" / "vod_test" / "clips" / "clp_test" / "1"
    for name in ("rnd_ready", "rnd_failed", "rnd_norow"):
        (base / name).mkdir(parents=True)
        (base / name / "video.mp4").write_bytes(b"x")
    source = data_dir / "media" / "vod_test" / "source"
    source.mkdir(parents=True)
    with Worker(data_dir, stages={}):
        pass
    assert sorted(p.name for p in base.iterdir()) == ["rnd_ready"]
    assert source.exists()


def test_loop_survives_a_database_error(data_dir, monkeypatch):
    stage = Recorder()
    job_id = add_job(data_dir)
    real_claim = jobs.claim
    calls = {"n": 0}
    stop = threading.Event()

    def flaky_claim(session, now=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database is locked")
        job = real_claim(session, now)
        if job is None:
            stop.set()
        return job

    monkeypatch.setattr(jobs, "claim", flaky_claim)
    with Worker(data_dir, stages={"test": stage}, idle_sleep_s=0.01) as w:
        t = threading.Thread(target=w.run_forever, args=(stop,))
        t.start()
        t.join(timeout=10)
        stop.set()
    assert stage.calls == [job_id]
    assert job_row(data_dir, job_id).status == "succeeded"


# Heartbeat, cancel, failures --------------------------------------------------


def test_heartbeat_runs_during_a_subprocess_wait(data_dir):
    beats: list[int] = []

    def action(ctx):
        engine = db.make_engine(data_dir / "app.db")
        with db.session(engine) as s:
            for _ in range(4):
                ctx.run([sys.executable, "-c", "import time; time.sleep(0.15)"])
                beats.append(s.get(Job, ctx.job.id, populate_existing=True).heartbeat_at)
        engine.dispose()

    job_id = add_job(data_dir)
    with Worker(data_dir, stages={"test": Recorder(action)}, heartbeat_s=0.05) as w:
        w.run_once()
    assert len(set(beats)) >= 3  # it kept moving while we waited on subprocesses
    assert job_row(data_dir, job_id).status == "succeeded"


def test_cancel_stops_the_whole_process_group(data_dir, tmp_path_factory):
    pid_file = tmp_path_factory.mktemp("pids") / "grandchild.pid"
    started = threading.Event()

    def action(ctx):
        started.set()
        # The child starts a grandchild, then both sleep; cancel must stop both.
        script = ("import subprocess, sys, time; "
                  "p = subprocess.Popen(['sleep', '60']); "
                  f"open({str(pid_file)!r}, 'w').write(str(p.pid)); time.sleep(60)")
        ctx.run([sys.executable, "-c", script])

    job_id = add_job(data_dir)
    with Worker(data_dir, stages={"test": Recorder(action)}, heartbeat_s=0.05) as w:
        t = threading.Thread(target=w.run_once)
        t.start()
        assert started.wait(10)
        assert wait_for(pid_file.exists)
        grandchild = int(pid_file.read_text())
        with db.session(w.engine) as s:
            assert jobs.request_cancel(s, job_id) == "running"
        t.join(timeout=20)
        assert not t.is_alive()
    job = job_row(data_dir, job_id)
    assert (job.status, job.error_code) == ("cancelled", "cancelled")
    assert wait_for(lambda: not pid_alive(grandchild), timeout=10)
    assert not (data_dir / "tmp" / str(job_id)).exists()


def test_cancel_requested_before_the_claim_never_runs_the_stage(data_dir):
    stage = Recorder()
    job_id = add_job(data_dir)
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        s.get(Job, job_id).cancel_requested = True
        s.commit()
    engine.dispose()
    with Worker(data_dir, stages={"test": stage}) as w:
        w.run_once()
    assert stage.calls == []
    assert job_row(data_dir, job_id).status == "cancelled"


def test_transient_error_is_retried_later_permanent_is_not(data_dir):
    def transient(ctx):
        raise JobError("network", "timed out", transient=True)

    def permanent(ctx):
        raise JobError("validation", "bad input")

    t_id = add_job(data_dir, run_key="t", stage="transient")
    p_id = add_job(data_dir, run_key="p", stage="permanent")
    t_stage, p_stage = Recorder(transient), Recorder(permanent)
    with Worker(data_dir, stages={"transient": t_stage, "permanent": p_stage}) as w:
        assert w.run_once() and w.run_once()
        assert w.run_once() is False  # the retry waits 30 s
        with db.session(w.engine) as s:
            all_jobs = s.exec(select(Job).order_by(Job.id)).all()
    assert [(j.run_key, j.status, j.attempt) for j in all_jobs] == [
        ("t", "failed", 1), ("p", "failed", 1), ("t#retry2", "pending", 2)]
    assert t_stage.ended == [(t_id, "retrying")]
    assert p_stage.ended == [(p_id, "failed")]
    assert job_row(data_dir, p_id).error_message == "bad input"


def test_unexpected_exception_and_unknown_stage_fail_the_job_not_the_worker(data_dir):
    def boom(ctx):
        raise ZeroDivisionError("oops")

    a = add_job(data_dir, run_key="a", stage="boom")
    b = add_job(data_dir, run_key="b", stage="nobody")
    with Worker(data_dir, stages={"boom": Recorder(boom)}) as w:
        w.run_once()
        w.run_once()
    assert job_row(data_dir, a).error_code == "internal"
    assert job_row(data_dir, b).error_code == "unknown_stage"


def test_proc_run_rejects_non_argv():
    with pytest.raises(TypeError):
        proc.run("echo hi")  # a string is never run through a shell
