"""The jobs table is the queue (docs/SPEC.md "Jobs, storage and caching").

* ``claim``: one conditional ``UPDATE ... RETURNING``; two callers can never
  both get the same row.
* ``succeed``: in one transaction, apply the stage's artifact writes, mark the
  job succeeded and insert the next stage's jobs (duplicates blocked by the
  unique ``run_key``).
* A retry is always a new row with ``attempt + 1``; a finished row is never
  reopened, and a success is never overwritten.
* Transient errors retry automatically at most twice, 30 s then 120 s out.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text, update
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, select

from app.models import JOB_FINAL, Clip, ClipSpecRow, Export, Job, Render, Vod, new_id, now_ms
from app.schemas import ClipSpec

MAX_ATTEMPTS = 3  # first run + at most 2 automatic retries
RETRY_DELAYS_MS = {1: 30_000, 2: 120_000}  # keyed by the attempt that failed

_CLAIM_SQL = text("""
UPDATE jobs SET status = 'running', heartbeat_at = :now
WHERE id = (SELECT id FROM jobs
            WHERE status = 'pending' AND not_before <= :now
            ORDER BY priority DESC, created_at, id LIMIT 1)
  AND status = 'pending'
RETURNING id
""")


class JobStateError(RuntimeError):
    """The job is not in a state that allows this transition."""


@dataclass(frozen=True, slots=True)
class NewJob:
    stage: str
    run_key: str
    input_hash: str = ""
    generation_id: str | None = None
    vod_id: str | None = None
    clip_id: str | None = None
    priority: int = 0
    not_before: int = 0


@dataclass(slots=True)
class Outcome:
    """What a successful stage commits together with ``succeeded``."""

    apply: Callable[[Session], None] | None = None
    next_jobs: list[NewJob] = field(default_factory=list)


def _base_key(run_key: str) -> str:
    return run_key.split("#retry", 1)[0]


def enqueue(session: Session, new: NewJob, *, attempt: int = 1) -> int | None:
    """Insert a pending job; returns its id, or None if ``run_key`` exists. No commit."""
    stmt = insert(Job.__table__).values(
        stage=new.stage, run_key=new.run_key, input_hash=new.input_hash, generation_id=new.generation_id,
        vod_id=new.vod_id, clip_id=new.clip_id, status="pending", priority=new.priority,
        not_before=new.not_before, attempt=attempt, cancel_requested=False, created_at=now_ms(),
    ).on_conflict_do_nothing(index_elements=["run_key"]).returning(Job.__table__.c.id)
    row = session.execute(stmt).first()
    return None if row is None else row[0]


def claim(session: Session, now: int | None = None) -> Job | None:
    """Atomically move the next due pending job to running. Commits."""
    now = now_ms() if now is None else now
    row = session.execute(_CLAIM_SQL, {"now": now}).first()
    session.commit()
    if row is None:
        return None
    return session.get(Job, row[0], populate_existing=True)


def heartbeat(session: Session, job_id: int, now: int | None = None) -> bool | None:
    """Refresh a running job's heartbeat. Returns cancel_requested, or None if not running."""
    row = session.execute(
        text("UPDATE jobs SET heartbeat_at = :now WHERE id = :id AND status = 'running' RETURNING cancel_requested"),
        {"now": now_ms() if now is None else now, "id": job_id},
    ).first()
    session.commit()
    return None if row is None else bool(row[0])


def _finish(session: Session, job_id: int, status: str, *, code: str | None = None,
            message: str | None = None, from_status: tuple[str, ...] = ("running",)) -> None:
    assert status in JOB_FINAL
    res = session.execute(
        update(Job).where(Job.id == job_id, Job.status.in_(from_status))
        .values(status=status, error_code=code, error_message=message, finished_at=now_ms())
    )
    if res.rowcount != 1:
        raise JobStateError(f"job {job_id} is not {'/'.join(from_status)}; cannot mark it {status}")


def succeed(session: Session, job_id: int, outcome: Outcome) -> list[int]:
    """Artifact rows + succeeded + next jobs, all in one transaction."""
    try:
        if outcome.apply is not None:
            outcome.apply(session)
        _finish(session, job_id, "succeeded")
        ids = []
        for new in outcome.next_jobs:
            inserted = enqueue(session, new)
            if inserted is not None:
                ids.append(inserted)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return ids


def fail(session: Session, job_id: int, code: str, message: str, *, transient: bool = False,
         status: str = "failed", on_end: Callable[[Session, Job, str], None] | None = None) -> int | None:
    """Mark a running job failed/cancelled. A transient failure schedules a retry row.

    Returns the retry job's id, if one was created. ``on_end`` runs in the same
    transaction (e.g. to mark the stage's render row failed).
    """
    try:
        _finish(session, job_id, status, code=code, message=message[:4000])
        job = session.get(Job, job_id, populate_existing=True)
        assert job is not None
        retry_id = None
        # A job asked to stop (e.g. a render a newer spec revision replaced)
        # is not retried even if it then fails with a transient error.
        if status == "failed" and transient and not job.cancel_requested and job.attempt < MAX_ATTEMPTS:
            retry_id = _insert_retry(session, job, not_before=now_ms() + RETRY_DELAYS_MS[job.attempt])
        if on_end is not None:
            on_end(session, job, status if retry_id is None else "retrying")
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return retry_id


def _insert_retry(session: Session, job: Job, *, not_before: int = 0) -> int:
    attempt = job.attempt + 1
    new = NewJob(stage=job.stage, run_key=f"{_base_key(job.run_key)}#retry{attempt}", input_hash=job.input_hash,
                 generation_id=job.generation_id, vod_id=job.vod_id, clip_id=job.clip_id,
                 priority=job.priority, not_before=not_before)
    job_id = enqueue(session, new, attempt=attempt)
    if job_id is None:
        raise JobStateError(f"job {job.id} already has a retry (attempt {attempt})")
    if job.stage == "render":
        # The retry renders the same spec revision into a fresh render row.
        old = session.exec(select(Render).where(Render.job_id == job.id)).first()
        if old is not None:
            session.add(Render(id=new_id("rnd"), clip_id=old.clip_id, spec_revision=old.spec_revision,
                               kind=old.kind, job_id=job_id, status="pending"))
    elif job.stage == "export":
        # One export row per render (unique render_id): the retry reuses it.
        exp = export_for_job(session, job)
        if exp is not None and exp.status != "ready":
            exp.status = "pending"
            session.add(exp)
    elif job.stage == "ingest" and job.vod_id is not None:
        vod = session.get(Vod, job.vod_id)
        if vod is not None and vod.state == "failed":
            vod.state = "importing"
            session.add(vod)
    return job_id


def retry(session: Session, job_id: int, *, commit: bool = True) -> int:
    """Manual retry of a failed or interrupted job: a new pending row.

    With ``commit=False`` the caller's transaction commits (and rolls back).
    """
    job = session.get(Job, job_id, populate_existing=True)
    if job is None:
        raise KeyError(job_id)
    if job.status not in ("failed", "interrupted"):
        raise JobStateError(f"job {job_id} is {job.status}; only failed or interrupted jobs can be retried")
    try:
        new_job_id = _insert_retry(session, job)
        if job.stage == "render":
            render = session.exec(select(Render).where(Render.job_id == job.id)).first()
            if render is not None:
                _set_clip_after_render(session, render.clip_id, render.spec_revision, "retrying")
        if commit:
            session.commit()
    except BaseException:
        if commit:
            session.rollback()
        raise
    return new_job_id


def request_cancel(session: Session, job_id: int) -> str:
    """Pending -> cancelled now; running -> flag for the worker. Returns the status."""
    try:
        res = session.execute(update(Job).where(Job.id == job_id, Job.status == "pending")
                              .values(status="cancelled", finished_at=now_ms(), error_code="cancelled"))
        if res.rowcount == 0:
            session.execute(update(Job).where(Job.id == job_id, Job.status == "running")
                            .values(cancel_requested=True))
        job = session.get(Job, job_id, populate_existing=True)
        if job is None:
            raise KeyError(job_id)
        if job.stage == "render" and job.status == "cancelled":
            end_render(session, job, "cancelled")
        elif job.stage == "export" and job.status == "cancelled":
            end_export(session, job, "cancelled")
        elif job.stage == "ingest" and job.status == "cancelled":
            end_ingest(session, job, "cancelled")
        elif job.stage == "analyze" and job.status == "cancelled":
            from app.generations import end_analysis  # generations imports this module

            end_analysis(session, job.generation_id, "cancelled")
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return job.status


def interrupt_running(session: Session, on_end: Callable[[Session, Job, str], None] | None = None) -> list[int]:
    """Worker startup: every running row belongs to a dead worker."""
    try:
        jobs = session.exec(select(Job).where(Job.status == "running")).all()
        for job in jobs:
            _finish(session, job.id, "interrupted", code="interrupted", message="worker stopped while running")
            if on_end is not None:
                on_end(session, job, "interrupted")
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return [j.id for j in jobs]


# Renders ------------------------------------------------------------------


def end_render(session: Session, job: Job, status: str) -> None:
    """Keep the render and clip rows in step with a render job that did not succeed.

    ``status`` is the job's final status, or "retrying" when a retry row (with
    its own render row) was queued, so this job's render row always ends here.
    """
    render = session.exec(select(Render).where(Render.job_id == job.id)).first()
    if render is None or render.status == "ready":
        return
    render.status = "cancelled" if status == "cancelled" else "failed"
    session.add(render)
    _set_clip_after_render(session, render.clip_id, render.spec_revision, status)


def _set_clip_after_render(session: Session, clip_id: str, revision: int, status: str) -> None:
    clip = session.get(Clip, clip_id)
    if clip is None or clip.current_revision != revision:
        return  # an older revision; the clip has moved on
    if status == "retrying":
        clip.status = "rendering"
    else:
        # A failed edit keeps the prior ready render.
        clip.status = (ready_status(clip) if clip.ready_render_id
                       else ("cancelled" if status == "cancelled" else "failed"))
    session.add(clip)


def render_for_job(session: Session, job_id: int) -> Render | None:
    """The render row a render job works on (created with the job, or with its retry)."""
    return session.exec(select(Render).where(Render.job_id == job_id)).first()


# Exports ------------------------------------------------------------------

EXPORT_KEY_PREFIX = "export:"


def export_run_key(render_id: str) -> str:
    return f"{EXPORT_KEY_PREFIX}{render_id}"


def export_for_job(session: Session, job: Job) -> Export | None:
    """The export row an export job (or its retry) works on, found via its run_key."""
    base = _base_key(job.run_key)
    if not base.startswith(EXPORT_KEY_PREFIX):
        return None
    render_id = base[len(EXPORT_KEY_PREFIX):]
    return session.exec(select(Export).where(Export.render_id == render_id)).first()


def latest_export_job(session: Session, render_id: str) -> Job | None:
    """The newest attempt of a render's export job (first run or any retry)."""
    key = export_run_key(render_id)
    return session.exec(select(Job).where((Job.run_key == key) | Job.run_key.startswith(f"{key}#retry", autoescape=True))
                        .order_by(Job.attempt.desc(), Job.id.desc())).first()


def requeue_export(session: Session, job: Job) -> int:
    """Queue a new attempt of a finished, unsuccessful export job (cancelled too). No commit."""
    if job.status not in ("failed", "interrupted", "cancelled"):
        raise JobStateError(f"job {job.id} is {job.status}; nothing to requeue")
    return _insert_retry(session, job)


def end_export(session: Session, job: Job, status: str) -> None:
    """Keep the export row in step with an export job that did not succeed.

    "retrying": the retry row reuses this export row, which is already back to
    pending. A ready export is never changed.
    """
    exp = export_for_job(session, job)
    if exp is None or exp.status == "ready" or status == "retrying":
        return
    exp.status = "cancelled" if status == "cancelled" else "failed"
    session.add(exp)


# Ingest -------------------------------------------------------------------


def end_ingest(session: Session, job: Job, status: str) -> None:
    """An ingest job that did not succeed leaves its VOD failed (unless a retry was queued)."""
    if status == "retrying" or job.vod_id is None:
        return
    vod = session.get(Vod, job.vod_id)
    if vod is not None and vod.state == "importing":
        vod.state = "failed"
        session.add(vod)


# Spec revisions -----------------------------------------------------------


def spec_content_hash(spec: ClipSpec) -> str:
    canonical = json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def add_spec_revision(session: Session, clip_id: str, data: dict[str, Any] | str, *,
                      kind: str = "final", commit: bool = True) -> tuple[ClipSpec, int]:
    """Validate a spec, store it as the clip's next revision and queue its render.

    The server assigns ``revision``. Validation happens before anything is
    written, so an invalid spec raises ``pydantic.ValidationError`` and creates
    no spec row, render row or job (T03). Returns (spec, job id). With
    ``commit=False`` the caller's transaction commits (the package stage
    writes the spec together with its own success).
    """
    raw = json.loads(data) if isinstance(data, str) else dict(data)
    clip = session.get(Clip, clip_id, populate_existing=True)
    if clip is None:
        raise KeyError(f"unknown clip {clip_id!r}")
    revision = (clip.current_revision or 0) + 1
    if not isinstance(raw, dict):
        raise ValueError("spec must be a JSON object")
    raw["revision"] = revision
    spec = ClipSpec.model_validate(raw)  # raises before any write
    if spec.clip_id != clip_id:
        raise ValueError(f"clip_id: spec is for {spec.clip_id!r}, not {clip_id!r}")

    try:
        session.add(ClipSpecRow(clip_id=clip_id, revision=revision, schema_version=spec.schema_version,
                                spec_json=spec.model_dump_json(), content_hash=spec_content_hash(spec)))
        render_id = new_id("rnd")
        job_id = enqueue(session, NewJob(stage="render", run_key=f"render:{render_id}",
                                         input_hash=spec_content_hash(spec), clip_id=clip_id,
                                         generation_id=clip.generation_id))
        assert job_id is not None
        session.flush()
        session.add(Render(id=render_id, clip_id=clip_id, spec_revision=revision, kind=kind,
                           job_id=job_id, status="pending"))
        clip.current_revision = revision
        clip.status = "rendering"
        session.add(clip)
        if commit:
            session.commit()
    except BaseException:
        if commit:
            session.rollback()
        raise
    return spec, job_id


def ready_status(clip: Clip) -> str:
    """A clip with a valid video: ``needs_attention`` when it carries warnings, else ``ready``."""
    try:
        warnings = json.loads(clip.warnings_json or "[]")
    except ValueError:
        warnings = [{"code": "corrupt_warnings"}]
    return "needs_attention" if warnings else "ready"
