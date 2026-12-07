"""Generations: request validation, idempotent creation, state and views.

docs/SPEC.md "API and routes", "Data model > State transitions",
"Architecture > Pipeline order". Manual mode (Week 2) enters the pipeline at
step 4 with your intervals:

    ingest (per VOD) -> transcribe (per generation) -> package (per clip)
    -> render (per clip) -> export (per clip)

Auto mode (Week 3) runs steps 2-5 in one ``analyze`` job per generation
(:mod:`app.analyze_stage`). It freezes the selection and fans out one clip
and one ``package`` job per selected candidate:

    ingest -> analyze (per generation) -> package -> render -> export

* ``create_generation`` validates everything first; a rejected request
  creates no row and no job. The ``Idempotency-Key`` is the generation's
  unique ``request_key``: the same key with the same payload returns the same
  generation, with a different payload it is rejected (409).
* Manual clip order is the order of the intervals in the request; auto order
  is the selection rank. Both live in ``selection_json`` (selection lives on
  the generation, not on candidates).
* The generation's state is derived from its clips (``derive_state``) and
  stored by ``refresh_state`` whenever a stage changes a clip.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import jobs, media
from app.analysis.score import DEFAULT_THRESHOLD, DEFAULT_WEIGHTS
from app.analysis.signals import DEFAULT_CHAT_LAG_MS, MAX_CHAT_LAG_MS
from app.jobs import NewJob
from app.models import Candidate, Clip, Export, Generation, Job, Render, StreamerProfile, Vod, new_id, now_ms
from app.schemas import MAX_HOOK_TEXT
from app.timeline import FPS, ms_to_frame

MAX_INTERVALS = 12  # the selection cap: up to 12 clips per generation
MAX_TIME_MS = 7 * 24 * 3600 * 1000
MIN_CLIP_FRAMES = 1 * FPS
MAX_CLIP_FRAMES = 90 * FPS
MAX_KEY_LEN = 200

FINAL_STATES = ("completed", "partial", "empty", "failed", "cancelled")
VIDEO_OK = ("ready", "needs_attention")
CLIP_DONE = ("ready", "needs_attention", "failed", "cancelled")
STAGE_ORDER = ("ingest", "analyze", "transcribe", "package", "render", "export")


class RequestError(Exception):
    """Maps to the API's ``{code, message, retryable}``."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# --- request --------------------------------------------------------------

class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class IntervalIn(_Strict):
    start_ms: Annotated[int, Field(ge=0, le=MAX_TIME_MS)]
    end_ms: Annotated[int, Field(ge=0, le=MAX_TIME_MS)]
    hook_text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_HOOK_TEXT)] | None = None

    @field_validator("hook_text")
    @classmethod
    def _empty_is_none(cls, v: str | None) -> str | None:
        return v or None

    @model_validator(mode="after")
    def _length(self) -> IntervalIn:
        if self.end_ms <= self.start_ms:
            raise ValueError(f"end_ms must be > start_ms ({self.start_ms})")
        frames = ms_to_frame(self.end_ms - self.start_ms)
        if not MIN_CLIP_FRAMES <= frames <= MAX_CLIP_FRAMES:
            raise ValueError(f"clip length is {(self.end_ms - self.start_ms) / 1000:g} s; must be 1-90 s")
        return self


MAX_WEIGHT = 100.0
MAX_THRESHOLD = 10.0


class WeightsIn(_Strict):
    """Signal weights for fusion (docs/SPEC.md "Moment scoring > Fuse"). A signal left out has weight 0."""

    audio: Annotated[float, Field(ge=0, le=MAX_WEIGHT)] = 0.0
    chat: Annotated[float, Field(ge=0, le=MAX_WEIGHT)] = 0.0


class OverridesIn(_Strict):
    profile_id: Annotated[str, StringConstraints(max_length=64)] | None = None
    # Auto mode only (docs/SPEC.md "Cache keys": chat lag, weights, threshold).
    weights: WeightsIn | None = None
    chat_lag_ms: Annotated[int, Field(ge=0, le=MAX_CHAT_LAG_MS, multiple_of=5_000)] | None = None
    threshold: Annotated[float, Field(ge=-MAX_THRESHOLD, le=MAX_THRESHOLD)] | None = None

    def has_analysis(self) -> bool:
        return self.weights is not None or self.chat_lag_ms is not None or self.threshold is not None


class GenerationIn(_Strict):
    source_url: Annotated[str, StringConstraints(max_length=media.MAX_URL_LEN)] | None = None
    import_path: Annotated[str, StringConstraints(max_length=4096)] | None = None
    permission_confirmed: bool
    mode: Literal["auto", "manual"]
    intervals: Annotated[list[IntervalIn], Field(max_length=MAX_INTERVALS)] | None = None
    overrides: OverridesIn | None = None


def request_hash(body: GenerationIn, canonical_url: str) -> str:
    payload = body.model_dump(mode="json")
    payload["source_url"] = canonical_url
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def check_key(key: str | None) -> str:
    if key is None or not key.strip():
        raise RequestError(422, "idempotency_key", "the Idempotency-Key header is required")
    if len(key) > MAX_KEY_LEN or not key.isascii() or not key.isprintable():
        raise RequestError(422, "idempotency_key", f"Idempotency-Key must be printable ASCII, at most {MAX_KEY_LEN} characters")
    return key


def _validate(session: Session, body: GenerationIn) -> tuple[media.TwitchVod, StreamerProfile | None]:
    if body.import_path is not None:
        raise RequestError(422, "import_unavailable", "local imports are not supported yet; send a source_url")
    if body.source_url is None:
        raise RequestError(422, "source_required", "send a source_url")
    if not body.permission_confirmed:
        raise RequestError(422, "permission_required",
                           "confirm you have permission to clip this VOD (permission_confirmed: true)")
    if body.mode == "manual" and not body.intervals:
        raise RequestError(422, "intervals_required", "manual mode needs at least one interval")
    if body.mode == "auto" and body.intervals:
        raise RequestError(422, "intervals_not_allowed", "auto mode picks its own moments; send no intervals")
    if body.mode == "manual" and body.overrides is not None and body.overrides.has_analysis():
        raise RequestError(422, "overrides_auto_only", "weights, chat_lag_ms and threshold apply to auto mode only")
    try:
        vod_url = media.parse_twitch_vod_url(body.source_url)
    except media.UrlRejected as e:
        raise RequestError(422, e.code, e.message) from None
    profile = None
    profile_id = body.overrides.profile_id if body.overrides else None
    if profile_id is not None:
        profile = session.get(StreamerProfile, profile_id)
        if profile is None:
            raise RequestError(422, "unknown_profile", f"no profile {profile_id!r}")
        if profile.rights_confirmed_at is None:
            raise RequestError(409, "rights_not_confirmed",
                               f"confirm rights on profile {profile.name!r} before its first generation")
    return vod_url, profile


@dataclass(frozen=True, slots=True)
class Created:
    generation: Generation
    created: bool


def transcribe_run_key(generation_id: str) -> str:
    return f"transcribe:{generation_id}"


def package_run_key(clip_id: str) -> str:
    return f"package:{clip_id}"


def analyze_run_key(generation_id: str) -> str:
    return f"analyze:{generation_id}"


def first_job(gen: Generation) -> NewJob:
    """The job that starts a generation once its VOD is ready: analysis (auto) or transcription (manual)."""
    if gen.mode == "auto":
        return NewJob(stage="analyze", run_key=analyze_run_key(gen.id), generation_id=gen.id, vod_id=gen.vod_id)
    return NewJob(stage="transcribe", run_key=transcribe_run_key(gen.id), generation_id=gen.id, vod_id=gen.vod_id)


def analysis_settings(body: GenerationIn) -> dict[str, Any]:
    """What an auto generation's analysis runs with, defaults filled in (stored on the generation)."""
    o = body.overrides
    weights = o.weights.model_dump() if o is not None and o.weights is not None else dict(DEFAULT_WEIGHTS)
    return {
        "weights": {k: float(v) for k, v in weights.items()},
        "chat_lag_ms": o.chat_lag_ms if o is not None and o.chat_lag_ms is not None else DEFAULT_CHAT_LAG_MS,
        "threshold": float(o.threshold) if o is not None and o.threshold is not None else DEFAULT_THRESHOLD,
    }


def create_generation(session: Session, body: GenerationIn, key: str | None) -> Created:
    """Validate, then create (or return) the generation. Commits."""
    from app.ingest_stage import ensure_vod  # ingest_stage imports this module

    key = check_key(key)
    # A replay is answered from the stored request, not re-validated against
    # today's state (e.g. a profile deleted since the first request).
    existing = session.exec(select(Generation).where(Generation.request_key == key)).first()
    if existing is not None and body.source_url is not None:
        try:
            replay_url = media.parse_twitch_vod_url(body.source_url).canonical_url
        except media.UrlRejected:
            replay_url = None
        if replay_url is not None:
            return _replay(existing, request_hash(body, replay_url))
    vod_url, profile = _validate(session, body)
    req_hash = request_hash(body, vod_url.canonical_url)
    if existing is not None:
        return _replay(existing, req_hash)

    intervals = body.intervals or []
    try:
        vod, _ingest_job = ensure_vod(session, vod_url)
        if profile is not None and vod.profile_id is None:
            vod.profile_id = profile.id
            session.add(vod)
        gen_settings: dict[str, Any] = {"profile_id": profile.id if profile else None}
        if body.mode == "auto":
            gen_settings["analysis"] = analysis_settings(body)
        gen = Generation(id=new_id("gen"), vod_id=vod.id, mode=body.mode, request_key=key, request_hash=req_hash,
                         settings_json=json.dumps(gen_settings, sort_keys=True), state="queued",
                         analysis_revision=vod.analysis_revision)
        session.add(gen)
        session.flush()
        selection = []
        for rank, iv in enumerate(intervals, 1):
            cand = Candidate(id=new_id("cand"), vod_id=vod.id, analysis_revision=vod.analysis_revision,
                             origin="manual", start_ms=iv.start_ms, end_ms=iv.end_ms)
            session.add(cand)
            session.flush()
            clip = Clip(id=new_id("clp"), generation_id=gen.id, candidate_id=cand.id, status="queued")
            session.add(clip)
            selection.append({"rank": rank, "clip_id": clip.id, "candidate_id": cand.id,
                              "start_ms": iv.start_ms, "end_ms": iv.end_ms, "hook_text": iv.hook_text})
        gen.selection_json = json.dumps({"clips": selection, "words_asset_ids": None}, sort_keys=True)
        session.add(gen)
        session.flush()
        # The flush took SQLite's write lock: re-read the VOD now, so an ingest
        # that committed "ready" since ensure_vod's read is not missed (its
        # start_waiting could not see this generation yet).
        vod = session.get(Vod, vod.id, populate_existing=True)
        if vod.state == "ready":
            jobs.enqueue(session, first_job(gen))
        session.commit()
    except IntegrityError:
        # The same key was committed by a concurrent request: answer like a replay.
        session.rollback()
        existing = session.exec(select(Generation).where(Generation.request_key == key)).first()
        if existing is None:
            raise
        return _replay(existing, req_hash)
    except BaseException:
        session.rollback()
        raise
    return Created(gen, True)


def _replay(existing: Generation, req_hash: str) -> Created:
    if existing.request_hash != req_hash:
        raise RequestError(409, "idempotency_conflict",
                           "this Idempotency-Key was already used for a different request")
    return Created(existing, False)


def start_waiting(session: Session, vod_id: str) -> list[str]:
    """The VOD just became ready: start its waiting generations (analysis or transcription). No commit."""
    waiting = session.exec(select(Generation).where(Generation.vod_id == vod_id, Generation.state == "queued",
                                                    Generation.cancel_requested == False)).all()  # noqa: E712
    for gen in waiting:
        jobs.enqueue(session, first_job(gen))
    return [g.id for g in waiting]


# --- selection ------------------------------------------------------------

def selection(gen: Generation) -> dict[str, Any]:
    try:
        data = json.loads(gen.selection_json or "{}")
    except ValueError:
        data = {}
    data.setdefault("clips", [])
    data.setdefault("words_asset_ids", None)
    return data


def words_asset_ids(sel: dict[str, Any]) -> list[str]:
    """The transcript assets (one per ASR window) the clips are captioned from."""
    ids = sel.get("words_asset_ids")
    if ids is None and sel.get("words_asset_id"):  # selections written before per-window ASR
        ids = [sel["words_asset_id"]]
    return list(ids or [])


def selection_item(gen: Generation, clip_id: str) -> dict[str, Any] | None:
    return next((c for c in selection(gen)["clips"] if c["clip_id"] == clip_id), None)


def settings(gen: Generation) -> dict[str, Any]:
    try:
        return json.loads(gen.settings_json or "{}")
    except ValueError:
        return {}


# --- state ----------------------------------------------------------------

def derive_state(gen: Generation, vod: Vod | None, clips: list[Clip], *, exports_active: bool = False,
                 stopping: bool = False) -> str:
    """docs/SPEC.md "Generation outcomes", from the clips' statuses.

    ``exports_active``: an export of a ready clip is still pending or running.
    The generation stays ``running`` until it settles, so the gallery keeps
    polling until every ready clip has its download.

    ``stopping``: cancel was requested and a job asked to stop is still
    running. The generation stays ``running`` (stage ``cancelling``) until it
    ends, so the gallery sees whether its publish won.
    """
    if gen.cancel_requested:
        return "running" if stopping else "cancelled"
    ok = sum(c.status in VIDEO_OK for c in clips)
    done = sum(c.status in CLIP_DONE for c in clips)
    if exports_active:
        return "running"
    if clips and done == len(clips):
        if ok == len(clips):
            return "completed"
        return "partial" if ok else "failed"
    if vod is None or vod.state == "failed":
        return "partial" if ok else "failed"
    if not clips:
        return "empty" if gen.state == "empty" else gen.state
    if gen.state == "running" or any(c.status != "queued" for c in clips):
        return "running"
    return "queued"


def refresh_state(session: Session, generation_id: str | None) -> str | None:
    """Store the derived state (and ``finished_at``). No commit."""
    if generation_id is None:
        return None
    gen = session.get(Generation, generation_id, populate_existing=True)
    if gen is None:
        return None
    clips = session.exec(select(Clip).where(Clip.generation_id == gen.id)).all()
    state = derive_state(gen, session.get(Vod, gen.vod_id), list(clips),
                         exports_active=exports_active(session, gen.id), stopping=stopping(session, gen))
    if state != gen.state:
        gen.state = state
        gen.finished_at = now_ms() if state in FINAL_STATES else None
        session.add(gen)
    return state


def stopping(session: Session, gen: Generation) -> bool:
    """Cancel was requested and one of its jobs, asked to stop, is still running."""
    if not gen.cancel_requested:
        return False
    row = session.exec(select(Job.id).where(Job.generation_id == gen.id, Job.status == "running",
                                            Job.cancel_requested == True)).first()  # noqa: E712
    return row is not None


def exports_active(session: Session, generation_id: str) -> bool:
    """Is an export of one of this generation's renders still pending or running?"""
    row = session.exec(select(Export.id).join(Render, Render.id == Export.render_id)
                       .join(Clip, Clip.id == Render.clip_id)
                       .where(Clip.generation_id == generation_id, Export.status.in_(("pending", "running")))).first()
    return row is not None


def end_analysis(session: Session, generation_id: str | None, status: str) -> None:
    """An auto generation's analyze job ended without success. No commit.

    Without a frozen selection there are no clips to derive a state from, so
    the generation ends ``failed`` (or ``cancelled``). ``retrying``: a retry
    row is queued, nothing ends yet.
    """
    if status == "retrying" or generation_id is None:
        return
    gen = session.get(Generation, generation_id, populate_existing=True)
    if gen is None or selection(gen).get("frozen"):
        return
    # A generation you stopped is cancelled, even if its flagged analysis then failed.
    gen.state = "cancelled" if status == "cancelled" or gen.cancel_requested else "failed"
    gen.finished_at = now_ms()
    session.add(gen)


def fail_for_vod(session: Session, vod_id: str, status: str) -> None:
    """The VOD's ingest ended without success: its generations' clips cannot start. No commit."""
    for gid in session.exec(select(Generation.id).where(Generation.vod_id == vod_id)).all():
        fail_unstarted_clips(session, gid, status)


def fail_unstarted_clips(session: Session, generation_id: str | None, status: str = "failed") -> None:
    """Clips that never got past ``queued`` cannot progress: mark them. No commit."""
    if generation_id is None:
        return
    for clip in session.exec(select(Clip).where(Clip.generation_id == generation_id, Clip.status == "queued")).all():
        clip.status = "cancelled" if status == "cancelled" else "failed"
        session.add(clip)
    refresh_state(session, generation_id)


# --- cancel and retry -----------------------------------------------------

def _current_state(session: Session, gen: Generation) -> str:
    clips = list(session.exec(select(Clip).where(Clip.generation_id == gen.id)).all())
    return derive_state(gen, session.get(Vod, gen.vod_id), clips, exports_active=exports_active(session, gen.id),
                        stopping=stopping(session, gen))


def stop_jobs(session: Session, generation_id: str) -> None:
    """Cancel the generation's pending jobs and flag its running ones. No commit.

    The VOD's ingest job is shared with other generations and is left alone;
    a cancelled generation is never started when it finishes (start_waiting).
    Ready clips are untouched: a cancelled pending render or export of a
    clip with a ready video leaves that video in place.
    """
    rows = session.exec(select(Job).where(Job.generation_id == generation_id,
                                          Job.status.in_(("pending", "running")))).all()
    for job in rows:
        if job.status == "running":
            job.cancel_requested = True
            session.add(job)
            continue
        job.status, job.error_code, job.error_message = "cancelled", "cancelled", "generation cancelled"
        job.finished_at = now_ms()
        session.add(job)
        session.flush()
        if job.stage == "render":
            jobs.end_render(session, job, "cancelled")
        elif job.stage == "export":
            jobs.end_export(session, job, "cancelled")
        elif job.stage == "analyze":
            end_analysis(session, generation_id, "cancelled")
        elif job.stage == "package" and job.clip_id is not None:
            clip = session.get(Clip, job.clip_id)
            if clip is not None and clip.current_revision is None and clip.status in ("queued", "packaging"):
                clip.status = "cancelled"
                session.add(clip)
    session.flush()
    fail_unstarted_clips(session, generation_id, "cancelled")


def cancel_generation(session: Session, generation_id: str) -> str:
    """POST /generations/{id}/cancel: stop new jobs and the active subprocess; keep ready clips. Commits.

    Cancelling twice is a no-op. A generation that already ended otherwise is 409.
    """
    gen = session.get(Generation, generation_id, populate_existing=True)
    if gen is None:
        raise RequestError(404, "not_found", f"no generation {generation_id!r}")
    if gen.cancel_requested:
        return "cancelled"
    state = _current_state(session, gen)
    if state in FINAL_STATES:
        raise RequestError(409, "wrong_state", f"generation {generation_id} is {state}; nothing to cancel")
    try:
        gen.cancel_requested = True
        session.add(gen)
        session.flush()
        stop_jobs(session, generation_id)
        refresh_state(session, generation_id)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return "cancelled"


RETRY_FROM = ("failed", "interrupted")


def retry_targets(session: Session, gen: Generation) -> list[Job]:
    """The latest attempts that ended failed or interrupted and can still matter.

    A render of a revision the clip has moved past, or an export of a render
    that is no longer the clip's video, is left out: it could never be used.
    """
    out = []
    for job in generation_jobs(session, gen):
        if job.status not in RETRY_FROM:
            continue
        if job.stage == "render":
            render = jobs.render_for_job(session, job.id)
            clip = session.get(Clip, render.clip_id) if render else None
            if clip is None or clip.current_revision != render.spec_revision:
                continue
        elif job.stage == "export":
            clip = session.get(Clip, job.clip_id) if job.clip_id else None
            if clip is None or clip.ready_render_id is None or \
                    _base_key(job.run_key) != jobs.export_run_key(clip.ready_render_id):
                continue
        out.append(job)
    return out


def clip_retry_job(session: Session, gen: Generation, clip: Clip, targets: list[Job] | None = None) -> Job | None:
    """The failed package, render or export job a per-clip regenerate retries, if any.

    None in a cancelled generation: what you stopped is not restarted clip by clip.
    """
    if gen.cancel_requested:
        return None
    targets = retry_targets(session, gen) if targets is None else targets
    own = [j for j in targets if j.clip_id == clip.id and j.stage in ("package", "render", "export")]
    return max(own, key=lambda j: j.id) if own else None


def _requeue_unstarted(session: Session, generation_id: str, clip_id: str | None = None) -> None:
    """Failed clips that never got a spec go back to queued (their start is being retried)."""
    q = select(Clip).where(Clip.generation_id == generation_id, Clip.status == "failed",
                           Clip.current_revision == None)  # noqa: E711
    if clip_id is not None:
        q = q.where(Clip.id == clip_id)
    for clip in session.exec(q).all():
        clip.status = "queued"
        session.add(clip)


def requeue_package(session: Session, job: Job) -> int:
    """Queue a new attempt of a failed or interrupted package job; its clip goes back to queued. No commit."""
    new_id = jobs.retry(session, job.id, commit=False)
    if job.clip_id is not None and job.generation_id is not None:
        _requeue_unstarted(session, job.generation_id, job.clip_id)
    return new_id


def reopen(session: Session, gen: Generation) -> None:
    """A retry was queued: the generation is active again until its clips settle. No commit."""
    vod = session.get(Vod, gen.vod_id)
    gen.state = "running" if vod is not None and vod.state == "ready" else "queued"
    gen.finished_at = None
    session.add(gen)
    session.flush()
    refresh_state(session, gen.id)


def _needs_start(session: Session, gen: Generation) -> str | None:
    """A generation whose VOD failed to ingest never got its first job.

    When another generation's retry re-imports the shared VOD, this one is
    left ``failed``, and start_waiting only starts ``queued`` generations.
    "now": the VOD is ready, queue the first job. "wait": the VOD is
    importing again, go back to ``queued``. None: nothing to start.
    """
    if selection(gen).get("frozen"):
        return None
    first = first_job(gen)
    has_first = session.exec(select(Job.id).where(
        (Job.run_key == first.run_key) | Job.run_key.startswith(f"{first.run_key}#retry", autoescape=True))).first()
    vod = session.get(Vod, gen.vod_id)
    if has_first is not None or vod is None:
        return None
    if vod.state == "ready":
        return "now"
    if vod.state == "importing" and gen.state != "queued":
        return "wait"
    return None


def lock_if_not_cancelled(session: Session, generation_id: str) -> bool:
    """Take the write lock and check the generation is not cancelled, in one step. No commit.

    Must be the transaction's first write: a cancel that commits between an
    earlier read and the retry's insert would otherwise be undone by it.
    """
    res = session.execute(update(Generation).where(Generation.id == generation_id,
                                                   Generation.cancel_requested == False)  # noqa: E712
                          .values(cancel_requested=False))
    return res.rowcount == 1


def can_retry(session: Session, gen: Generation) -> bool:
    """Would POST /generations/{id}/retry queue anything (or restart the generation)?"""
    if gen.cancel_requested:
        return False
    return bool(retry_targets(session, gen)) or _needs_start(session, gen) is not None


def retry_generation(session: Session, generation_id: str) -> list[dict[str, Any]]:
    """POST /generations/{id}/retry: retry failed or interrupted items only. Commits.

    Each retry is a new job row (``attempt + 1``). Transcripts are cached by
    input hash, so a retried transcription or analysis reuses every complete
    ASR window it already has. A cancelled generation is not retried (409).
    """
    from app.ingest_stage import ingest_run_key  # ingest_stage imports this module

    gen = session.get(Generation, generation_id, populate_existing=True)
    if gen is None:
        raise RequestError(404, "not_found", f"no generation {generation_id!r}")
    if gen.cancel_requested:
        raise RequestError(409, "wrong_state", f"generation {generation_id} was cancelled; start a new one")
    session.rollback()  # end any read; the guarded update below is the first write
    try:
        if not lock_if_not_cancelled(session, generation_id):
            raise RequestError(409, "wrong_state", f"generation {generation_id} was cancelled; start a new one")
        gen = session.get(Generation, generation_id, populate_existing=True)
        targets = retry_targets(session, gen)
        retried: list[dict[str, Any]] = []
        restart = False
        for job in targets:
            if job.stage == "ingest" and _base_key(job.run_key) != ingest_run_key(gen.vod_id):
                continue
            if job.stage == "package":
                new_id = requeue_package(session, job)
            elif job.stage == "export":
                new_id = jobs.requeue_export(session, job)
            else:
                new_id = jobs.retry(session, job.id, commit=False)
            restart = restart or job.stage in ("ingest", "transcribe", "analyze")
            retried.append({"job_id": new_id, "retry_of": job.id, "stage": job.stage, "clip_id": job.clip_id})
        session.flush()
        need = _needs_start(session, gen)
        if need == "now":
            first = first_job(gen)
            new_id = jobs.enqueue(session, first)
            if new_id is not None:
                retried.append({"job_id": new_id, "retry_of": None, "stage": first.stage, "clip_id": None})
        if need is not None:
            restart = True  # "wait": queued again, so start_waiting starts it when the VOD is ready
        if not retried and need is None:
            raise RequestError(409, "nothing_to_retry", f"generation {generation_id} has no failed or interrupted items")
        if restart:
            _requeue_unstarted(session, gen.id)
        session.flush()
        reopen(session, gen)
        session.commit()
    except jobs.JobStateError as e:
        # Another retry of the same item got there first (two tabs, a stale page).
        session.rollback()
        raise RequestError(409, "wrong_state", str(e)) from None
    except BaseException:
        session.rollback()
        raise
    return retried


# --- views ----------------------------------------------------------------

def _base_key(run_key: str) -> str:
    return run_key.split("#retry", 1)[0]


def _latest_attempts(rows: list[Job]) -> list[Job]:
    latest: dict[str, Job] = {}
    for j in rows:
        k = _base_key(j.run_key)
        if k not in latest or (j.attempt, j.id) > (latest[k].attempt, latest[k].id):
            latest[k] = j
    return sorted(latest.values(), key=lambda j: j.id)


def generation_jobs(session: Session, gen: Generation) -> list[Job]:
    """The latest attempt of every job this generation depends on (its VOD's ingest included)."""
    rows = session.exec(select(Job).where(
        (Job.generation_id == gen.id) | ((Job.vod_id == gen.vod_id) & (Job.stage == "ingest")))).all()
    return _latest_attempts(list(rows))


def _error_json(j: Job) -> dict[str, Any]:
    return {"job_id": j.id, "stage": j.stage, "clip_id": j.clip_id, "code": j.error_code,
            "message": j.error_message, "status": j.status}


def generation_json(session: Session, gen: Generation) -> dict[str, Any]:
    vod = session.get(Vod, gen.vod_id)
    clips = list(session.exec(select(Clip).where(Clip.generation_id == gen.id)).all())
    state = derive_state(gen, vod, clips, exports_active=exports_active(session, gen.id),
                         stopping=stopping(session, gen))
    latest = generation_jobs(session, gen)
    active = [j for j in latest if j.status in ("pending", "running")]
    stage = "done"
    if state not in FINAL_STATES:
        if gen.cancel_requested:
            stage = "cancelling"
        elif vod is not None and vod.state == "importing":
            stage = "ingest"
        elif active:
            stage = min((j.stage for j in active),
                        key=lambda s: STAGE_ORDER.index(s) if s in STAGE_ORDER else len(STAGE_ORDER))
        else:
            stage = "queued"
    errors = [_error_json(j) for j in latest if j.status in ("failed", "interrupted")]
    # Same rule packaging uses (pipeline.py): the generation's own profile, else the VOD's.
    profile_id = settings(gen).get("profile_id") or (vod.profile_id if vod else None)
    profile = session.get(StreamerProfile, profile_id) if profile_id else None
    return {
        "id": gen.id,
        "vod_id": gen.vod_id,
        "source_url": vod.source_url if vod else None,
        "mode": gen.mode,
        "state": state,
        "stage": stage,
        "counts": {
            "selected": len(clips),
            "ready": sum(c.status in VIDEO_OK for c in clips),
            "warning": sum(c.status == "needs_attention" for c in clips),
            "failed": sum(c.status == "failed" for c in clips),
        },
        "errors": errors,
        # POST /generations/{id}/retry has something to do (same rules as retry_generation).
        "retryable": can_retry(session, gen),
        "profile": None if profile is None else {"id": profile.id, "name": profile.name,
                                                 "confirmed": profile.confirmed},
        "created_at": gen.created_at,
        "finished_at": gen.finished_at if state in FINAL_STATES else None,
    }
