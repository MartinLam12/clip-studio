"""Spec revisions from the editor (docs/SPEC.md "API and routes", "State transitions").

``POST /clips/{id}/specs`` sends ``base_revision`` and a full spec:

* The spec is validated first (422 with the field path); nothing is written
  for an invalid spec.
* ``base_revision`` must be the clip's current revision, checked by a
  conditional UPDATE that is also the transaction's first write. Two editors
  saving on the same base cannot both win; the loser gets 409 and nothing is
  stored, so the form keeps its edits (T39).
* The new revision starts a final render. The clip's ``ready_render_id`` is
  untouched until that render validates (render_stage.py promotes only a
  render of the current revision), so the old video stays playable, and a
  failed edit keeps it (T40).
* Renders of older revisions that have not finished can never be promoted:
  pending ones are cancelled, running ones get a cancel request.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import generations, jobs
from app.captions import needs_font
from app.models import Asset, Clip, ClipSpecRow, Generation, Job, Render, now_ms
from app.schemas import ClipSpec

SOURCE_KINDS = ("source", "section")
HALF_FRAME_MS = 17  # same slack as the packager's coverage check (pipeline.HALF_FRAME_MS)
RETRYABLE_STAGES = ("package", "render", "export")


class EditError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(p) for p in ("spec", *err.get("loc", ())))
        parts.append(f"{loc}: {err.get('msg')}")
    return "; ".join(parts)


def video_range(asset: Asset | None) -> tuple[int, int] | None:
    """VOD-time range of the file's video frames (probed at packaging), or None if not probed.

    A section file starts 0-1.5 s after its offset (docs/SPEC.md "Seeking"),
    so this is narrower than offset_ms .. offset_ms + duration.
    """
    if asset is None:
        return None
    try:
        meta = json.loads(asset.metadata_json or "{}")
        start, end = int(meta["video_start_ms"]), int(meta["video_end_ms"])
    except (ValueError, KeyError, TypeError):
        return None
    return asset.offset_ms + start, asset.offset_ms + end


def _check_assets(session: Session, clip: Clip, spec: ClipSpec) -> None:
    """The spec may only point at this clip's VOD video and a real font (422 otherwise)."""
    gen = session.get(Generation, clip.generation_id)
    src = spec.source
    if gen is None or src.vod_id != gen.vod_id:
        raise EditError(422, "invalid_source", f"spec.source.vod_id: the clip belongs to VOD {gen.vod_id if gen else None!r}")
    asset = session.get(Asset, src.asset_id)
    if asset is None or asset.vod_id != gen.vod_id or asset.kind not in SOURCE_KINDS:
        raise EditError(422, "invalid_source", f"spec.source.asset_id: {src.asset_id!r} is not a video of this VOD")
    if asset.state != "ready":
        raise EditError(422, "invalid_source", f"spec.source.asset_id: {src.asset_id!r} is {asset.state}")
    if asset.sha256 != src.sha256:
        raise EditError(422, "invalid_source", "spec.source.sha256: does not match the asset")
    rng = video_range(asset)
    if rng is not None:
        lo, hi = rng
        for i, seg in enumerate(spec.segments):
            if seg.source_in_ms + HALF_FRAME_MS < lo or seg.source_out_ms > hi + HALF_FRAME_MS:
                raise EditError(422, "outside_video",
                                f"spec.segments[{i}]: {seg.source_in_ms}-{seg.source_out_ms} ms is outside the "
                                f"video frames of the file ({lo}-{hi} ms)")
    if needs_font(spec):
        style = spec.captions.style
        font = session.get(Asset, style.font_asset_id)
        if font is None or font.kind != "font" or font.state != "ready":
            raise EditError(422, "invalid_font", f"spec.captions.style.font_asset_id: no ready font {style.font_asset_id!r}")
        if font.sha256 != style.font_sha256:
            raise EditError(422, "invalid_font", "spec.captions.style.font_sha256: does not match the font asset")


def _supersede_renders(session: Session, clip_id: str, revision: int) -> None:
    """Stop unfinished renders of revisions before ``revision``; they can never be promoted. No commit."""
    rows = session.exec(
        select(Job, Render).join(Render, Render.job_id == Job.id)
        .where(Job.clip_id == clip_id, Job.stage == "render", Job.status.in_(("pending", "running")),
               Render.spec_revision < revision)).all()
    for job, render in rows:
        if job.status == "pending":
            job.status, job.error_code, job.error_message = "cancelled", "superseded", f"revision {revision} replaced it"
            job.finished_at = now_ms()
            render.status = "cancelled"
            session.add(render)
        else:
            job.cancel_requested = True
        session.add(job)


def submit_spec(session: Session, clip_id: str, base_revision: int, data: Any) -> tuple[ClipSpec, Render]:
    """Store ``data`` as the clip's next revision and queue its final render. Commits.

    Raises EditError: 404 unknown clip, 409 not packaged yet or stale base,
    422 invalid spec.
    """
    clip = session.get(Clip, clip_id, populate_existing=True)
    if clip is None:
        raise EditError(404, "not_found", f"no clip {clip_id!r}")
    if clip.current_revision is None:
        raise EditError(409, "not_packaged", f"clip {clip_id} has no spec yet ({clip.status})")
    if base_revision != clip.current_revision:
        raise EditError(409, "stale_revision",
                        f"base_revision {base_revision} is not current; the clip is at revision {clip.current_revision}")
    if not isinstance(data, dict):
        raise EditError(422, "invalid_spec", "spec: must be a JSON object")
    raw = dict(data)
    raw["revision"] = base_revision + 1  # the server assigns revisions
    try:
        spec = ClipSpec.model_validate(raw)
    except ValidationError as e:
        raise EditError(422, "invalid_spec", _validation_message(e)) from None
    if spec.clip_id != clip_id:
        raise EditError(422, "invalid_spec", f"spec.clip_id: spec is for {spec.clip_id!r}, not {clip_id!r}")
    _check_assets(session, clip, spec)
    session.rollback()  # end any read; the next statement is the first write

    try:
        # Takes the write lock and checks the base in one step: a concurrent
        # save that got there first leaves no row to match.
        res = session.execute(update(Clip).where(Clip.id == clip_id, Clip.current_revision == base_revision)
                              .values(status=Clip.status))
        if res.rowcount != 1:
            session.rollback()
            current = session.get(Clip, clip_id, populate_existing=True)
            raise EditError(409, "stale_revision",
                            f"base_revision {base_revision} is not current; the clip is at revision "
                            f"{current.current_revision if current else None}")
        _supersede_renders(session, clip_id, base_revision + 1)
        spec, job_id = jobs.add_spec_revision(session, clip_id, raw, kind="final", commit=False)
        session.flush()
        generations.refresh_state(session, clip.generation_id)
        render = jobs.render_for_job(session, job_id)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise EditError(409, "stale_revision", f"revision {base_revision + 1} was saved by another request") from None
    except BaseException:
        session.rollback()
        raise
    return spec, render


# --- views ----------------------------------------------------------------


def _job_error(job: Job | None) -> dict[str, Any] | None:
    if job is None or job.status not in ("failed", "interrupted", "cancelled"):
        return None
    return {"job_id": job.id, "status": job.status, "code": job.error_code, "message": job.error_message}


def render_json(render: Render, job: Job | None) -> dict[str, Any]:
    return {
        "id": render.id,
        "spec_revision": render.spec_revision,
        "kind": render.kind,
        "status": render.status,
        "job_id": render.job_id,
        "error": _job_error(job) if render.status in ("failed", "cancelled") else None,
        "url": f"/renders/{render.id}/file" if render.status == "ready" else None,
        "created_at": render.created_at,
    }


def _renders(session: Session, clip_id: str) -> list[tuple[Render, Job | None]]:
    """Every render of the clip, newest first (job IDs only grow)."""
    rows = session.exec(select(Render, Job).join(Job, Job.id == Render.job_id, isouter=True)
                        .where(Render.clip_id == clip_id)
                        .order_by(Render.spec_revision.desc(), Render.job_id.desc(), Render.created_at.desc())).all()
    return [(r, j) for r, j in rows]


def current_render(session: Session, clip: Clip) -> tuple[Render, Job | None] | None:
    """The newest render attempt of the clip's current revision, if any."""
    if clip.current_revision is None:
        return None
    row = session.exec(select(Render, Job).join(Job, Job.id == Render.job_id, isouter=True)
                       .where(Render.clip_id == clip.id, Render.spec_revision == clip.current_revision)
                       .order_by(Render.job_id.desc())).first()
    return None if row is None else (row[0], row[1])


def edit_failure(session: Session, clip: Clip) -> dict[str, Any] | None:
    """The error of a failed render of the current revision, while an older video is still served."""
    cur = current_render(session, clip)
    if cur is None or clip.ready_render_id is None or cur[0].id == clip.ready_render_id:
        return None
    render, job = cur
    if render.status not in ("failed", "cancelled") or job is None:
        return None
    return {"stage": "render", "code": job.error_code, "message": job.error_message}


def spec_summary(spec: dict[str, Any]) -> dict[str, Any]:
    """What the editor's history shows for one revision: preset, source range, hook and word count."""
    segs = spec.get("segments") or []
    return {
        "preset": (spec.get("preset") or {}).get("id"),
        "start_ms": segs[0]["source_in_ms"] if segs else None,
        "end_ms": segs[-1]["source_out_ms"] if segs else None,
        "length_ms": sum(s["source_out_ms"] - s["source_in_ms"] for s in segs),
        "hook_text": next((o["text"] for o in spec.get("overlays") or [] if o.get("kind") == "hook"), None),
        "words": len((spec.get("captions") or {}).get("words") or []),
    }


def revision_spec(session: Session, clip_id: str, revision: int) -> dict[str, Any]:
    """GET /clips/{id}/specs/{revision}: one stored revision, for revert. Raises EditError 404."""
    row = session.get(ClipSpecRow, (clip_id, revision))
    if row is None:
        if session.get(Clip, clip_id) is None:
            raise EditError(404, "not_found", f"no clip {clip_id!r}")
        raise EditError(404, "not_found", f"clip {clip_id} has no revision {revision}")
    return {"clip_id": clip_id, "revision": revision, "spec": json.loads(row.spec_json)}


def clip_json(session: Session, clip: Clip) -> dict[str, Any]:
    """GET /clips/{id}: the clip, its current spec, revision list and render history."""
    spec = None
    if clip.current_revision is not None:
        row = session.get(ClipSpecRow, (clip.id, clip.current_revision))
        spec = json.loads(row.spec_json) if row else None
    revisions = session.exec(select(ClipSpecRow).where(ClipSpecRow.clip_id == clip.id)
                             .order_by(ClipSpecRow.revision.desc())).all()
    renders = _renders(session, clip.id)
    by_id = {r.id: (r, j) for r, j in renders}
    ready = by_id.get(clip.ready_render_id) if clip.ready_render_id else None
    cur = current_render(session, clip)
    rng = video_range(session.get(Asset, spec["source"]["asset_id"])) if spec else None
    return {
        "id": clip.id,
        "generation_id": clip.generation_id,
        "status": clip.status,
        "current_revision": clip.current_revision,
        "warnings": json.loads(clip.warnings_json or "[]"),
        "layout": json.loads(clip.layout_json) if clip.layout_json else None,
        "spec": spec,
        # Where the pinned file has video, in VOD time: the editor's trim limits.
        "video_range": None if rng is None else {"start_ms": rng[0], "end_ms": rng[1]},
        "ready_render": None if ready is None else render_json(*ready),
        "current_render": None if cur is None else render_json(*cur),
        "edit_error": edit_failure(session, clip),
        "revisions": [{"revision": r.revision, "content_hash": r.content_hash, "created_at": r.created_at,
                       "summary": spec_summary(json.loads(r.spec_json))}
                      for r in revisions],
        "renders": [render_json(r, j) for r, j in renders],
    }


# --- retry ----------------------------------------------------------------


def retry_job(session: Session, job_id: int) -> int:
    """POST /jobs/{id}/retry for render and export jobs. Commits; returns the new job's id.

    A render of a revision the clip has moved past is not retried: it could
    never be promoted.
    """
    job = session.get(Job, job_id, populate_existing=True)
    if job is None:
        raise EditError(404, "not_found", f"no job {job_id!r}")
    if job.stage not in RETRYABLE_STAGES:
        raise EditError(409, "retry_unsupported", f"{job.stage} jobs are retried with their generation")
    gen = session.get(Generation, job.generation_id) if job.generation_id else None
    if gen is not None and gen.cancel_requested:
        raise EditError(409, "wrong_state", f"generation {gen.id} was cancelled; its jobs are not retried")
    render = jobs.render_for_job(session, job.id) if job.stage == "render" else None
    if job.stage == "render" and render is None:
        raise EditError(409, "wrong_state", f"render job {job_id} has no render row")
    clip_id, revision = (render.clip_id, render.spec_revision) if render else (None, None)
    gen_id = job.generation_id
    session.rollback()  # end any read; the next statement is the first write
    try:
        # A cancel that commits after the check above must not be undone by this retry.
        if gen_id is not None and not generations.lock_if_not_cancelled(session, gen_id):
            raise EditError(409, "wrong_state", f"generation {gen_id} was cancelled; its jobs are not retried")
        if render is not None:
            # Same guard as submit_spec: the write lock and the revision
            # check in one step, so a save cannot slip in before the retry.
            res = session.execute(update(Clip).where(Clip.id == clip_id, Clip.current_revision == revision)
                                  .values(status=Clip.status))
            if res.rowcount != 1:
                raise EditError(409, "stale_revision", "this render is for an older revision of the clip")
        job = session.get(Job, job_id, populate_existing=True)
        if job.stage == "export":
            if job.status not in ("failed", "interrupted", "cancelled"):
                raise jobs.JobStateError(f"job {job_id} is {job.status}; nothing to retry")
            new_id = jobs.requeue_export(session, job)
            session.commit()
        elif job.stage == "package":
            # Per-clip regenerate of a clip that never got a spec.
            new_id = generations.requeue_package(session, job)
            session.flush()
            gen = session.get(Generation, job.generation_id) if job.generation_id else None
            if gen is not None:
                generations.reopen(session, gen)
            session.commit()
        else:
            new_id = jobs.retry(session, job_id)
    except jobs.JobStateError as e:
        session.rollback()
        raise EditError(409, "wrong_state", str(e)) from None
    except BaseException:
        session.rollback()
        raise
    generations.refresh_state(session, job.generation_id)
    session.commit()
    return new_id
