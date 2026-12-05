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

def derive_state(gen: Generation, vod: Vod | None, clips: list[Clip], *, exports_active: bool = False) -> str:
    """docs/SPEC.md "Generation outcomes", from the clips' statuses.

    ``exports_active``: an export of a ready clip is still pending or running.
    The generation stays ``running`` until it settles, so the gallery keeps
    polling until every ready clip has its download.
    """
    if gen.cancel_requested:
        return "cancelled"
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
                         exports_active=exports_active(session, gen.id))
    if state != gen.state:
        gen.state = state
        gen.finished_at = now_ms() if state in FINAL_STATES else None
        session.add(gen)
    return state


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
    gen.state = "cancelled" if status == "cancelled" else "failed"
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
    state = derive_state(gen, vod, clips, exports_active=exports_active(session, gen.id))
    latest = generation_jobs(session, gen)
    active = [j for j in latest if j.status in ("pending", "running")]
    stage = "done"
    if state not in FINAL_STATES:
        if vod is not None and vod.state == "importing":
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
        "profile": None if profile is None else {"id": profile.id, "name": profile.name,
                                                 "confirmed": profile.confirmed},
        "created_at": gen.created_at,
        "finished_at": gen.finished_at if state in FINAL_STATES else None,
    }
