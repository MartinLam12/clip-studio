"""FastAPI app (docs/SPEC.md "API and routes").

Errors are ``{code, message, retryable}``: 422 invalid input, 404 unknown ID,
409 wrong state. The app binds to 127.0.0.1 (see AGENTS.md) and every request
passes the Host, Origin, CSRF and JSON-only checks in app/security.py; the web
client gets its CSRF token from ``GET /session``.

Run: ``uvicorn app.main:app --host 127.0.0.1 --port 8000`` (data folder from
``CLIPSTUDIO_DATA``, default ``<repo>/data``; web origins allowed to call it
from ``CLIPSTUDIO_ALLOWED_ORIGINS``, comma-separated, default
``http://127.0.0.1:3000,http://localhost:3000``). The database is migrated on
startup, not at import.
"""

from __future__ import annotations

import base64
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlmodel import Session, select
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import db, edits, frames, generations, posts, security
from app import download_all as download_all_mod
from app.files import resolve_data_path
from app.layout import dump_rect, parse_rect, profile_preset, required_rects, RectError
from app.models import (Asset, Clip, ClipSpecRow, Export, Generation, Post, Render, StreamerProfile, Vod,
                        new_id, now_ms)
from app.schemas import PresetId, Rect
from app.worker import DEFAULT_DATA_DIR, JobError

VIDEO_KINDS = ("source", "section")
MAX_T_MS = 7 * 24 * 3600 * 1000  # a week; Twitch VODs are at most 48 h


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.retryable = status, code, message, retryable


def _error(status: int, code: str, message: str, retryable: bool = False) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message, "retryable": retryable})


def _validation_message(exc: RequestValidationError) -> str:
    parts = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
        parts.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
    return "; ".join(parts) or "invalid request"


# --- profiles -------------------------------------------------------------

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Size = Annotated[int, Field(gt=0, le=16384)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ProfileCreate(_Body):
    name: Name
    face_rect: Rect | None = None
    game_rect: Rect | None = None
    source_width: Size | None = None
    source_height: Size | None = None
    default_preset: PresetId | None = None
    language: Annotated[str, StringConstraints(max_length=16)] | None = None
    credit: Annotated[str, StringConstraints(max_length=200)] = ""
    campaign_notes: Annotated[str, StringConstraints(max_length=5000)] = ""
    confirmed: bool = False
    rights_confirmed: bool = False
    # Set up from a VOD's gallery: link that VOD to the new profile if it has
    # none, so its later generations and the setup page find it.
    vod_id: Annotated[str, StringConstraints(max_length=64)] | None = None


class ProfilePatch(_Body):
    """Every field optional; a field sent as null clears it (where allowed)."""

    name: Name | None = None
    face_rect: Rect | None = None
    game_rect: Rect | None = None
    source_width: Size | None = None
    source_height: Size | None = None
    default_preset: PresetId | None = None
    language: Annotated[str, StringConstraints(max_length=16)] | None = None
    credit: Annotated[str, StringConstraints(max_length=200)] | None = None
    campaign_notes: Annotated[str, StringConstraints(max_length=5000)] | None = None
    confirmed: bool | None = None
    rights_confirmed: bool | None = None


_NOT_NULL = ("name", "credit", "campaign_notes", "confirmed", "rights_confirmed")
_RECT_FIELDS = ("face_rect", "game_rect")
_GEOMETRY_FIELDS = ("face_rect", "game_rect", "source_width", "source_height", "default_preset")


def _apply(profile: StreamerProfile, changes: dict[str, Any]) -> None:
    for key, value in changes.items():
        if key in _RECT_FIELDS:
            setattr(profile, key, dump_rect(value))
        elif key == "rights_confirmed":
            if not value:
                profile.rights_confirmed_at = None
            elif profile.rights_confirmed_at is None:
                profile.rights_confirmed_at = now_ms()
        else:
            setattr(profile, key, value)


def _check_profile(p: StreamerProfile) -> None:
    """Cross-field rules on the stored result of a create or patch (422 on failure)."""
    has_rect = p.face_rect is not None or p.game_rect is not None
    if (p.source_width is None) != (p.source_height is None):
        raise ApiError(422, "invalid_profile", "source_width and source_height must be set together")
    if has_rect and p.source_width is None:
        raise ApiError(422, "invalid_profile", "face_rect and game_rect need source_width and source_height")
    preset = profile_preset(p.default_preset, p.face_rect is not None, p.game_rect is not None)
    have = {"face_rect": p.face_rect, "game_rect": p.game_rect}
    missing = [name for name in required_rects(preset or "") if have[name] is None]
    if missing:
        raise ApiError(422, "invalid_profile", f"default_preset {preset} needs {' and '.join(missing)}")


def profile_json(p: StreamerProfile) -> dict[str, Any]:
    def rect(raw: str | None) -> dict | None:
        try:
            r = parse_rect(raw)
        except RectError:
            return None
        return None if r is None else r.model_dump()

    return {
        "id": p.id,
        "name": p.name,
        "face_rect": rect(p.face_rect),
        "game_rect": rect(p.game_rect),
        "source_width": p.source_width,
        "source_height": p.source_height,
        "default_preset": p.default_preset,
        "language": p.language,
        "credit": p.credit,
        "campaign_notes": p.campaign_notes,
        "confirmed": p.confirmed,
        "rights_confirmed_at": p.rights_confirmed_at,
    }


def _profile_out(s: Session, p: StreamerProfile) -> dict[str, Any]:
    """profile_json plus ``frames_vod_id``: the newest linked VOD with fetched
    video, whose frames the setup page shows (null if there is none yet)."""
    frames_vod = s.exec(
        select(Vod.id).where(Vod.profile_id == p.id, Vod.id.in_(
            select(Asset.vod_id).where(Asset.kind.in_(VIDEO_KINDS), Asset.state == "ready")))
        .order_by(Vod.created_at.desc(), Vod.id.desc())
    ).first()
    return profile_json(p) | {"frames_vod_id": frames_vod}


class SpecIn(_Body):
    """POST /clips/{id}/specs. ``spec`` is validated as a ClipSpec by edits.submit_spec."""

    base_revision: Annotated[int, Field(strict=True, ge=1)]
    spec: dict[str, Any]


# --- frames ---------------------------------------------------------------

def _parse_times(raw: str | None) -> list[int] | None:
    if raw is None or raw.strip() == "":
        return None
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part.isascii() or not part.isdigit() or len(part) > 12:
            raise ApiError(422, "invalid_t", f"t must be comma-separated whole milliseconds (got {part!r})")
        value = int(part)
        if value > MAX_T_MS:
            raise ApiError(422, "invalid_t", f"t={value} is past any VOD length")
        out.append(value)
    if len(out) > frames.MAX_FRAMES:
        raise ApiError(422, "invalid_t", f"at most {frames.MAX_FRAMES} times per request (got {len(out)})")
    return out


def _video_sources(data_dir: Path, session: Session, vod_id: str) -> list[frames.VideoSource]:
    assets = session.exec(
        select(Asset).where(Asset.vod_id == vod_id, Asset.kind.in_(VIDEO_KINDS), Asset.state == "ready")
        .order_by(Asset.offset_ms, Asset.id)
    ).all()
    # A bad or missing asset is skipped so other sections can still serve;
    # only when none is usable does the first problem become the error.
    sources: list[frames.VideoSource] = []
    first_error: ApiError | None = None
    for a in assets:
        try:
            path = resolve_data_path(data_dir, a.relative_path)
        except JobError as e:
            first_error = first_error or ApiError(409, "asset_path", e.message)
            continue
        if not path.is_file():
            continue  # the worker's startup scan marks it missing
        try:
            sources.append(frames.open_source(a.id, path, a.offset_ms))
        except frames.FrameError as e:
            first_error = first_error or ApiError(409, e.code, e.message)
    if not sources and first_error is not None:
        raise first_error
    return sources


# --- generation clips -----------------------------------------------------

def _clips_json(s: Session, gen: Generation) -> list[dict[str, Any]]:
    """Clips in rank order with status, ready render link, export, warnings and hook text."""
    clips = {c.id: c for c in s.exec(select(Clip).where(Clip.generation_id == gen.id)).all()}
    targets = generations.retry_targets(s, gen)
    failures: dict[str, dict] = {}
    for err in generations.generation_json(s, gen)["errors"]:
        if err["clip_id"]:
            failures[err["clip_id"]] = {"stage": err["stage"], "code": err["code"], "message": err["message"]}
    out = []
    for item in generations.selection(gen)["clips"]:
        clip = clips.get(item["clip_id"])
        if clip is None:
            continue
        spec = None
        if clip.current_revision is not None:
            row = s.get(ClipSpecRow, (clip.id, clip.current_revision))
            spec = json.loads(row.spec_json) if row else None
        hook = next((o["text"] for o in (spec or {}).get("overlays", []) if o.get("kind") == "hook"),
                    None) if spec else item.get("hook_text")
        render = s.get(Render, clip.ready_render_id) if clip.ready_render_id else None
        exp = s.exec(select(Export).where(Export.render_id == render.id)).first() if render else None
        retry_job = generations.clip_retry_job(s, gen, clip, targets)
        out.append({
            "id": clip.id,
            "rank": item["rank"],
            "status": clip.status,
            # The current spec's range once packaged (an editor trim moves it), else the selection's.
            "start_ms": spec["segments"][0]["source_in_ms"] if spec else item["start_ms"],
            "end_ms": spec["segments"][-1]["source_out_ms"] if spec else item["end_ms"],
            "hook_text": hook,
            "preset": spec["preset"]["id"] if spec else None,
            "revision": clip.current_revision,
            "warnings": json.loads(clip.warnings_json or "[]"),
            "layout": json.loads(clip.layout_json) if clip.layout_json else None,
            # A failed edit keeps the older video; its render error shows beside it.
            "error": failures.get(clip.id) if clip.status == "failed" else edits.edit_failure(s, clip),
            "render": None if render is None else {"id": render.id, "spec_revision": render.spec_revision,
                                                   "url": f"/renders/{render.id}/file"},
            "export": None if exp is None else {"id": exp.id, "status": exp.status,
                                                "url": f"/exports/{exp.id}/file" if exp.status == "ready" else None},
            # Per-clip regenerate: POST /jobs/{job_id}/retry of this clip's failed package, render or export.
            "retry": None if retry_job is None else {"job_id": retry_job.id, "stage": retry_job.stage},
        })
    return out


# --- app ------------------------------------------------------------------

def create_app(data_dir: Path | None = None, *, allowed_origins: list[str] | None = None) -> FastAPI:
    """``allowed_origins``: web origins that may call the API (default: from the environment)."""
    data_dir = Path(data_dir or os.environ.get("CLIPSTUDIO_DATA", DEFAULT_DATA_DIR)).resolve()
    origins = security.allowed_origins(allowed_origins)
    csrf = security.Csrf()
    state: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.migrate(data_dir / "app.db")
        state["engine"] = db.make_engine(data_dir / "app.db")
        try:
            yield
        finally:
            state.pop("engine").dispose()

    app = FastAPI(title="Clip Studio", lifespan=lifespan)
    app.add_middleware(security.SecurityMiddleware, csrf=csrf, origins=origins)

    def sess() -> Session:
        return db.session(state["engine"])

    @app.exception_handler(ApiError)
    async def _api_error(_req: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.retryable)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_req: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(422, "invalid", _validation_message(exc))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_req: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.get("/session")
    def session(request: Request, response: Response) -> dict:
        """This browser session's CSRF token; sets the session cookie if there is none."""
        session_id = security.session_id_from(request.headers)
        if session_id is None:
            session_id = csrf.new_session()
            response.set_cookie(security.SESSION_COOKIE, session_id, httponly=True, samesite="strict", path="/")
        response.headers["Cache-Control"] = "no-store"
        return {"csrf_token": csrf.token(session_id)}

    @app.get("/profiles")
    def list_profiles() -> dict:
        with sess() as s:
            rows = s.exec(select(StreamerProfile).order_by(StreamerProfile.name, StreamerProfile.id)).all()
            return {"profiles": [_profile_out(s, p) for p in rows]}

    @app.post("/profiles", status_code=201)
    def create_profile(body: ProfileCreate) -> dict:
        p = StreamerProfile(id=new_id("prf"), name=body.name)
        _apply(p, body.model_dump(exclude={"name", "vod_id"}) | {
            "face_rect": body.face_rect, "game_rect": body.game_rect})
        _check_profile(p)
        with sess() as s:
            vod = None
            if body.vod_id is not None:
                vod = s.get(Vod, body.vod_id)
                if vod is None:
                    raise ApiError(422, "unknown_vod", f"no VOD {body.vod_id!r}")
            s.add(p)
            if vod is not None and vod.profile_id is None:
                s.flush()  # the profile row first, for the foreign key
                vod.profile_id = p.id
                s.add(vod)
            s.commit()
            return _profile_out(s, p)

    @app.get("/profiles/{profile_id}")
    def get_profile(profile_id: str) -> dict:
        with sess() as s:
            p = s.get(StreamerProfile, profile_id)
            if p is None:
                raise ApiError(404, "not_found", f"no profile {profile_id!r}")
            return _profile_out(s, p)

    @app.patch("/profiles/{profile_id}")
    def patch_profile(profile_id: str, body: ProfilePatch) -> dict:
        changes = {k: getattr(body, k) for k in body.model_fields_set}
        for key in _NOT_NULL:
            if key in changes and changes[key] is None:
                raise ApiError(422, "invalid", f"{key}: may not be null")
        with sess() as s:
            p = s.get(StreamerProfile, profile_id)
            if p is None:
                raise ApiError(404, "not_found", f"no profile {profile_id!r}")
            before = tuple(getattr(p, k) for k in _GEOMETRY_FIELDS)
            _apply(p, changes)
            # New boxes or a new source size need a fresh confirmation: a
            # confirmed profile is used for packaging straight away.
            if "confirmed" not in changes and tuple(getattr(p, k) for k in _GEOMETRY_FIELDS) != before:
                p.confirmed = False
            _check_profile(p)
            s.add(p)
            s.commit()
            return _profile_out(s, p)

    # --- generations ------------------------------------------------------

    @app.post("/generations", status_code=202)
    def create_generation(body: generations.GenerationIn,
                          idempotency_key: Annotated[str | None, Header()] = None) -> dict:
        with sess() as s:
            try:
                res = generations.create_generation(s, body, idempotency_key)
            except generations.RequestError as e:
                raise ApiError(e.status, e.code, e.message) from None
            gen = res.generation
            return {"generation_id": gen.id, "vod_id": gen.vod_id, "created": res.created}

    @app.get("/generations")
    def list_generations(limit: Annotated[int, Query(ge=1, le=100)] = 20,
                         offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0) -> dict:
        with sess() as s:
            rows = s.exec(select(Generation).order_by(Generation.created_at.desc(), Generation.id.desc())
                          .offset(offset).limit(limit + 1)).all()
            items = [generations.generation_json(s, g) for g in rows[:limit]]
            return {"generations": items, "limit": limit, "offset": offset,
                    "next_offset": offset + limit if len(rows) > limit else None}

    @app.get("/generations/{generation_id}")
    def get_generation(generation_id: str) -> dict:
        with sess() as s:
            return generations.generation_json(s, _generation(s, generation_id))

    @app.get("/generations/{generation_id}/clips")
    def generation_clips(generation_id: str) -> dict:
        with sess() as s:
            gen = _generation(s, generation_id)
            return {"generation_id": gen.id, "clips": _clips_json(s, gen)}

    @app.post("/generations/{generation_id}/cancel", status_code=202)
    def cancel_generation(generation_id: str) -> dict:
        with sess() as s:
            try:
                generations.cancel_generation(s, generation_id)
            except generations.RequestError as e:
                raise ApiError(e.status, e.code, e.message) from None
            return generations.generation_json(s, _generation(s, generation_id))

    @app.post("/generations/{generation_id}/retry", status_code=202)
    def retry_generation(generation_id: str) -> dict:
        with sess() as s:
            try:
                retried = generations.retry_generation(s, generation_id)
            except generations.RequestError as e:
                raise ApiError(e.status, e.code, e.message) from None
            return {"generation_id": generation_id, "retried": retried,
                    "generation": generations.generation_json(s, _generation(s, generation_id))}

    @app.get("/generations/{generation_id}/download-all")
    def download_all(generation_id: str) -> StreamingResponse:
        with sess() as s:
            p = download_all_mod.plan(s, data_dir, _generation(s, generation_id))
        if not p.entries:
            p.close()
            raise ApiError(409, "nothing_ready", f"generation {generation_id} has no ready clips to download")
        # The background task closes the files even if the client leaves before
        # the stream starts (an unstarted generator never runs its finally).
        return StreamingResponse(download_all_mod.stream(p), media_type="application/zip",
                                 background=BackgroundTask(p.close),
                                 headers={"Content-Disposition": f'attachment; filename="{generation_id}.zip"'})

    @app.get("/renders/{render_id}/file")
    def render_file(render_id: str) -> FileResponse:
        with sess() as s:
            render = s.get(Render, render_id)
            if render is None:
                raise ApiError(404, "not_found", f"no render {render_id!r}")
            if render.status != "ready" or render.asset_id is None:
                raise ApiError(409, "not_ready", f"render {render_id} is {render.status}")
            asset = s.get(Asset, render.asset_id)
            path = _ready_file(asset.relative_path if asset else None, asset.size_bytes if asset else None)
        return FileResponse(path, media_type="video/mp4", content_disposition_type="inline",
                            filename=f"{render.clip_id}.mp4")

    @app.get("/exports/{export_id}/file")
    def export_file(export_id: str,
                    file: Literal["clip.mp4", "metadata.txt", "manifest.json"] = "clip.mp4") -> FileResponse:
        with sess() as s:
            exp = s.get(Export, export_id)
            if exp is None:
                raise ApiError(404, "not_found", f"no export {export_id!r}")
            if exp.status != "ready":
                raise ApiError(409, "not_ready", f"export {export_id} is {exp.status}")
            manifest = json.loads(exp.manifest_json or "{}")
            size = manifest.get("files", {}).get(file, {}).get("size_bytes")
            path = _ready_file(f"{exp.relative_dir}/{file}", size)
            clip_id = manifest.get("clip_id") or export_id
        media_type = {"clip.mp4": "video/mp4", "metadata.txt": "text/plain; charset=utf-8",
                      "manifest.json": "application/json"}[file]
        name = f"{clip_id}.mp4" if file == "clip.mp4" else f"{clip_id}_{file}"
        return FileResponse(path, media_type=media_type, filename=name)

    def _generation(s: Session, generation_id: str) -> Generation:
        gen = s.get(Generation, generation_id)
        if gen is None:
            raise ApiError(404, "not_found", f"no generation {generation_id!r}")
        return gen

    def _ready_file(relative_path: str | None, size: int | None) -> Path:
        """A published file by its managed path: 410 if it is gone or changed size."""
        try:
            path = resolve_data_path(data_dir, relative_path) if relative_path else None
        except JobError:
            path = None
        if path is None or not path.is_file() or (size is not None and path.stat().st_size != size):
            raise ApiError(410, "file_missing", "the file is no longer on disk")
        return path

    # --- clips and spec revisions -----------------------------------------

    @app.get("/clips/{clip_id}")
    def get_clip(clip_id: str) -> dict:
        with sess() as s:
            clip = s.get(Clip, clip_id)
            if clip is None:
                raise ApiError(404, "not_found", f"no clip {clip_id!r}")
            return edits.clip_json(s, clip)

    @app.get("/clips/{clip_id}/specs/{revision}")
    def get_spec_revision(clip_id: str, revision: int) -> dict:
        with sess() as s:
            try:
                return edits.revision_spec(s, clip_id, revision)
            except edits.EditError as e:
                raise ApiError(e.status, e.code, e.message) from None

    @app.post("/clips/{clip_id}/specs", status_code=202)
    def post_spec(clip_id: str, body: SpecIn) -> dict:
        with sess() as s:
            try:
                spec, render = edits.submit_spec(s, clip_id, body.base_revision, body.spec)
            except edits.EditError as e:
                raise ApiError(e.status, e.code, e.message) from None
            return {"clip_id": clip_id, "revision": spec.revision, "render_id": render.id, "job_id": render.job_id}

    @app.post("/jobs/{job_id}/retry", status_code=202)
    def retry_job(job_id: int) -> dict:
        with sess() as s:
            try:
                new_id = edits.retry_job(s, job_id)
            except edits.EditError as e:
                raise ApiError(e.status, e.code, e.message) from None
            return {"job_id": new_id, "retry_of": job_id}

    # --- posts ------------------------------------------------------------

    @app.post("/clips/{clip_id}/posts", status_code=201)
    def create_post(clip_id: str, body: posts.PostCreate) -> dict:
        with sess() as s:
            if s.get(Clip, clip_id) is None:
                raise ApiError(404, "not_found", f"no clip {clip_id!r}")
            if posts.duplicate(s, clip_id, body.url):
                raise ApiError(409, "duplicate_post", "this clip already has a post with that URL")
            now = now_ms()
            p = Post(id=new_id("pst"), clip_id=clip_id, platform=body.platform, url=body.url,
                     posted_at=body.posted_at if body.posted_at is not None else now,
                     views=body.views, views_checked_at=None if body.views is None else now, notes=body.notes)
            s.add(p)
            s.commit()
            return posts.post_json(p, posts.ClipInfo(s))

    @app.patch("/posts/{post_id}")
    def patch_post(post_id: str, body: posts.PostPatch) -> dict:
        changes = {k: getattr(body, k) for k in body.model_fields_set}
        for key in posts.NOT_NULL:
            if key in changes and changes[key] is None:
                raise ApiError(422, "invalid", f"{key}: may not be null")
        with sess() as s:
            p = s.get(Post, post_id)
            if p is None:
                raise ApiError(404, "not_found", f"no post {post_id!r}")
            if "url" in changes and posts.duplicate(s, p.clip_id, changes["url"], exclude_id=p.id):
                raise ApiError(409, "duplicate_post", "this clip already has a post with that URL")
            posts.apply_patch(p, changes, now_ms())
            s.add(p)
            s.commit()
            return posts.post_json(p, posts.ClipInfo(s))

    @app.get("/posts")
    def list_posts(limit: Annotated[int, Query(ge=1, le=200)] = 50,
                   offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
                   clip_id: Annotated[str | None, Query(max_length=64)] = None) -> dict:
        with sess() as s:
            q = select(Post)
            if clip_id is not None:
                q = q.where(Post.clip_id == clip_id)
            rows = s.exec(q.order_by(Post.posted_at.desc(), Post.id.desc()).offset(offset).limit(limit + 1)).all()
            info = posts.ClipInfo(s)
            return {"posts": [posts.post_json(p, info) for p in rows[:limit]], "limit": limit, "offset": offset,
                    "next_offset": offset + limit if len(rows) > limit else None}

    @app.get("/vods/{vod_id}/frames")
    def vod_frames(vod_id: str, t: Annotated[str | None, Query(max_length=64)] = None) -> dict:
        """JPEG frames (as data URLs) at VOD times ``t``; default: 3 spread over the fetched video."""
        times = _parse_times(t)
        with sess() as s:
            if s.get(Vod, vod_id) is None:
                raise ApiError(404, "not_found", f"no VOD {vod_id!r}")
            sources = _video_sources(data_dir, s, vod_id)
        if not sources:
            raise ApiError(409, "no_video", f"no video has been fetched for VOD {vod_id!r} yet")
        available = [{"asset_id": v.asset_id, "start_ms": v.start_ms, "end_ms": v.end_ms} for v in sources]
        if times is None:
            times = frames.default_times(sources)
        out = []
        for t_ms in times:
            src = frames.pick_source(sources, t_ms)
            if src is None:
                raise ApiError(422, "t_not_available",
                               f"no fetched video covers t={t_ms} ms; see 'available' in a request without t")
            try:
                jpeg = frames.extract_jpeg(src, t_ms)
            except frames.FrameError as e:
                raise ApiError(409, e.code, e.message, retryable=e.code == "frame_timeout") from None
            out.append({
                "t_ms": t_ms,
                "asset_id": src.asset_id,
                "width": src.info.width,
                "height": src.info.height,
                "image": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
            })
        return {"vod_id": vod_id, "available": available, "frames": out}

    return app


app = create_app()
