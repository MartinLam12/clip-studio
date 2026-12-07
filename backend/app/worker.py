"""The one worker process: ``python -m app.worker [--data-dir DIR]``.

docs/SPEC.md "Jobs, storage and caching > Worker loop":

* Takes an exclusive lock on ``data/worker.lock``; a second worker exits.
* Startup: stops process groups a dead worker left behind (only if the
  recorded leader is still the same process), marks every ``running`` job
  ``interrupted`` (with its render row), deletes orphan ``tmp/{job_id}/``
  folders, and render or outbox folders that were published but never got a
  ready row.
* Loop: claim one due pending job, run its stage with a heartbeat every 10 s
  (also during subprocess waits), commit the outcome. No job: sleep 1 s.
* A running job's ``cancel_requested`` is seen on the next heartbeat and
  stops its process group. A result that is already published wins.
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import logging
import os
import shutil
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy import Engine
from sqlmodel import Session, select

from app import db, jobs, proc
from app.jobs import Outcome
from app.models import Asset, Export, Generation, Job, Render

log = logging.getLogger("clipstudio.worker")

HEARTBEAT_S = 10.0
IDLE_SLEEP_S = 1.0
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
PGID_FILE = "pgid"


class WorkerLocked(RuntimeError):
    """Another worker holds data/worker.lock."""


class JobError(Exception):
    """A stage failure with a code. ``transient`` errors are retried (at most 2 times)."""

    def __init__(self, code: str, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient


DISK_FULL_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT})


def is_disk_full(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and exc.errno in DISK_FULL_ERRNOS


def disk_full_error(stage: str, detail: str) -> JobError:
    """docs/SPEC.md "Worker loop > Retries": disk-full is not retried; it waits for you."""
    return JobError("disk_full", f"the disk is full: the {stage} stage could not write its output "
                                 f"({detail}). Nothing was published. Free some space, then retry.")


@dataclass
class JobContext:
    job: Job
    data_dir: Path
    tmp_dir: Path  # data/tmp/{job_id}/, fresh for this run, removed afterwards
    cancel: threading.Event
    engine: Engine

    def session(self) -> Session:
        return db.session(self.engine)

    @property
    def pgid_file(self) -> Path:
        return self.tmp_dir / PGID_FILE

    def run(self, argv: list[str], *, timeout_s: float | None = None) -> proc.Completed:
        """Run a subprocess in its own group; cancel stops it."""
        return proc.run(argv, timeout_s=timeout_s, cancel=self.cancel, pgid_file=self.pgid_file)


class Stage(Protocol):
    def run(self, ctx: JobContext) -> Outcome: ...

    def on_end(self, session: Session, job: Job, status: str) -> None:
        """Runs in the transaction that ends a job unsuccessfully (failed/cancelled/interrupted/retrying)."""


def default_stages() -> dict[str, Stage]:
    from app.analyze_stage import AnalyzeStage
    from app.export import ExportStage
    from app.ingest_stage import IngestStage
    from app.pipeline import PackageStage, TranscribeStage
    from app.render_stage import RenderStage

    return {"ingest": IngestStage(), "analyze": AnalyzeStage(), "transcribe": TranscribeStage(),
            "package": PackageStage(), "render": RenderStage(), "export": ExportStage()}


class Worker:
    def __init__(
        self,
        data_dir: Path,
        *,
        stages: dict[str, Stage] | None = None,
        heartbeat_s: float = HEARTBEAT_S,
        idle_sleep_s: float = IDLE_SLEEP_S,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.tmp_root = self.data_dir / "tmp"
        self.db_path = self.data_dir / "app.db"
        self.stages = default_stages() if stages is None else stages
        self.heartbeat_s = heartbeat_s
        self.idle_sleep_s = idle_sleep_s
        self.engine: Engine | None = None
        self._lock_fd: int | None = None

    # Lifecycle -------------------------------------------------------------

    def start(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.data_dir / "worker.lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise WorkerLocked(f"another worker holds {self.data_dir / 'worker.lock'}") from None
        self._lock_fd = fd
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        try:
            db.migrate(self.db_path)
            self.engine = db.make_engine(self.db_path)
            self.recover()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.engine is not None:
            self.engine.dispose()
            self.engine = None
        if self._lock_fd is not None:
            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            os.close(self._lock_fd)
            self._lock_fd = None

    def __enter__(self) -> Worker:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def recover(self) -> list[int]:
        """Holding the lock: anything still running belongs to a dead worker."""
        with db.session(self.engine) as s:
            running = set(s.exec(select(Job.id).where(Job.status == "running")).all())
        for d in self._job_tmp_dirs():
            if int(d.name) in running:
                pgid = proc.stop_recorded_group(d / PGID_FILE)
                if pgid is not None:
                    log.warning("stopped process group %d left by a dead worker (job %s)", pgid, d.name)
        with db.session(self.engine) as s:
            interrupted = jobs.interrupt_running(s, on_end=self._on_end)
        for d in self._job_tmp_dirs():
            shutil.rmtree(d, ignore_errors=True)
        self._remove_unrecorded_renders()
        self._remove_unrecorded_exports()
        self._remove_unrecorded_ingest_files()
        if interrupted:
            log.warning("marked interrupted: jobs %s", interrupted)
        return interrupted

    def _job_tmp_dirs(self) -> list[Path]:
        # Only tmp/{job_id}/ folders; anything else under tmp/ is not ours.
        if not self.tmp_root.is_dir():
            return []
        return [p for p in self.tmp_root.iterdir() if p.is_dir() and p.name.isdigit()]

    def _remove_unrecorded_renders(self) -> None:
        """Delete render folders published by a worker that died before committing their row.

        Only media/{vod}/clips/{clip}/{revision}/{render_id}/ folders whose
        render row exists and is not ready (or is missing); nothing else.
        """
        media = self.data_dir / "media"
        if not media.is_dir():
            return
        folders = [p for p in media.glob("*/clips/*/*/rnd_*") if p.is_dir()]
        if not folders:
            return
        with db.session(self.engine) as s:
            ready = set(s.exec(select(Render.id).where(Render.status == "ready")).all())
        for folder in folders:
            if folder.name not in ready:
                log.warning("removing render folder with no ready row: %s", folder.relative_to(self.data_dir))
                shutil.rmtree(folder, ignore_errors=True)

    def _remove_unrecorded_exports(self) -> None:
        """Delete outbox/exp_* folders published by a worker that died before committing them ready."""
        outbox = self.data_dir / "outbox"
        if not outbox.is_dir():
            return
        folders = [p for p in outbox.glob("exp_*") if p.is_dir()]
        if not folders:
            return
        with db.session(self.engine) as s:
            ready = set(s.exec(select(Export.id).where(Export.status == "ready")).all())
        for folder in folders:
            if folder.name not in ready:
                log.warning("removing outbox folder with no ready export: %s", folder.relative_to(self.data_dir))
                shutil.rmtree(folder, ignore_errors=True)

    def _remove_unrecorded_ingest_files(self) -> None:
        """Delete audio/chat files published by an ingest that died before committing their asset rows."""
        from app.ingest_stage import remove_unrecorded_ingest_files

        with db.session(self.engine) as s:
            recorded = set(s.exec(select(Asset.relative_path).where(
                Asset.kind.in_(("audio", "chat", "source", "section", "words", "signals")))).all())
        for path in remove_unrecorded_ingest_files(self.data_dir, recorded):
            log.warning("removed ingest file with no asset row: %s", path.relative_to(self.data_dir))

    def _on_end(self, session: Session, job: Job, status: str) -> None:
        stage = self.stages.get(job.stage)
        hook: Callable | None = getattr(stage, "on_end", None)
        if hook is not None:
            hook(session, job, status)

    # Loop ------------------------------------------------------------------

    def run_forever(self, stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        failures = 0
        while not stop.is_set():
            try:
                worked = self.run_once()
                failures = 0
            except Exception:
                # e.g. the database stayed busy past the timeout. A job that
                # could not be recorded stays running and is marked
                # interrupted on the next start.
                failures += 1
                log.exception("worker loop error (%d in a row)", failures)
                stop.wait(min(60.0, self.idle_sleep_s * 2 ** min(failures, 6)))
                continue
            if not worked:
                stop.wait(self.idle_sleep_s)

    def run_once(self) -> bool:
        """Claim and run one job. False if none was due."""
        assert self.engine is not None, "call start() first"
        with db.session(self.engine) as s:
            job = jobs.claim(s)
        if job is None:
            return False
        self._run_job(job)
        return True

    def _run_job(self, job: Job) -> None:
        tmp_dir = self.tmp_root / str(job.id)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True)
        ctx = JobContext(job=job, data_dir=self.data_dir, tmp_dir=tmp_dir, cancel=threading.Event(),
                         engine=self.engine)
        stop_beat = threading.Event()
        beat = threading.Thread(target=self._heartbeat_loop, args=(job.id, ctx.cancel, stop_beat),
                                name=f"heartbeat-{job.id}", daemon=True)
        self._beat_once(job.id, ctx.cancel)  # a cancel requested before the claim
        beat.start()
        log.info("job %s (%s, attempt %s) started", job.id, job.stage, job.attempt)
        try:
            outcome = self._run_stage(ctx)
        finally:
            stop_beat.set()
            beat.join()
        try:
            self._record(job, ctx, outcome)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _run_stage(self, ctx: JobContext) -> Outcome | BaseException:
        stage = self.stages.get(ctx.job.stage)
        if stage is None:
            return JobError("unknown_stage", f"no handler for stage {ctx.job.stage!r}")
        if ctx.cancel.is_set():
            return proc.Cancelled("cancelled before start")
        try:
            return stage.run(ctx)
        except OSError as e:
            if is_disk_full(e):  # any write in any stage; the tmp folder is removed after
                return disk_full_error(ctx.job.stage, str(e))
            return e
        except Exception as e:  # recorded on the job row; never crashes the loop
            return e

    def _record(self, job: Job, ctx: JobContext, outcome: Outcome | BaseException) -> None:
        with db.session(self.engine) as s:
            if isinstance(outcome, Outcome):
                try:
                    jobs.succeed(s, job.id, outcome)
                    log.info("job %s succeeded", job.id)
                    self._after_cancelled_success(s, job.id)
                    return
                except Exception as e:
                    log.exception("job %s: could not record success", job.id)
                    outcome = e
            if isinstance(outcome, proc.Cancelled) or (ctx.cancel.is_set() and not isinstance(outcome, JobError)):
                jobs.fail(s, job.id, "cancelled", "cancelled on request", status="cancelled", on_end=self._on_end)
                log.info("job %s cancelled", job.id)
            elif isinstance(outcome, JobError):
                jobs.fail(s, job.id, outcome.code, outcome.message, transient=outcome.transient, on_end=self._on_end)
                log.warning("job %s failed: %s: %s", job.id, outcome.code, outcome.message)
            else:
                jobs.fail(s, job.id, "internal", f"{type(outcome).__name__}: {outcome}", on_end=self._on_end)
                log.error("job %s failed: %r", job.id, outcome)

    @staticmethod
    def _after_cancelled_success(s: Session, job_id: int) -> None:
        """A job asked to stop finished anyway (the publish wins). If its
        generation was cancelled, the jobs its success queued do not start."""
        from app import generations  # generations imports jobs, which this module uses

        job = s.get(Job, job_id, populate_existing=True)
        if job is None or not job.cancel_requested or job.generation_id is None:
            return
        gen = s.get(Generation, job.generation_id, populate_existing=True)
        if gen is None or not gen.cancel_requested:
            return
        try:
            generations.stop_jobs(s, gen.id)
            generations.refresh_state(s, gen.id)
            s.commit()
        except BaseException:
            s.rollback()
            raise

    def _beat_once(self, job_id: int, cancel: threading.Event) -> None:
        with db.session(self.engine) as s:
            if jobs.heartbeat(s, job_id):
                cancel.set()

    def _heartbeat_loop(self, job_id: int, cancel: threading.Event, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat_s):
            try:
                self._beat_once(job_id, cancel)
            except Exception:  # a busy DB must not kill the heartbeat thread
                log.exception("heartbeat for job %s failed", job_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("CLIPSTUDIO_DATA", DEFAULT_DATA_DIR)))
    parser.add_argument("--heartbeat-s", type=float, default=HEARTBEAT_S)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    stop = threading.Event()

    def _stop(signum: int, _frame: object) -> None:
        log.info("signal %d: stopping after the current job", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        with Worker(args.data_dir, heartbeat_s=args.heartbeat_s) as worker:
            log.info("worker started (pid %d, data %s)", os.getpid(), worker.data_dir)
            worker.run_forever(stop)
    except WorkerLocked as e:
        log.error("%s", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
