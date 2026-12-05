"""FastAPI app (docs/SPEC.md "API and routes").

Errors are ``{code, message, retryable}``: 422 invalid input, 404 unknown ID,
409 wrong state. The app binds to 127.0.0.1 (see AGENTS.md); Host/Origin and
CSRF checks come with T45 (Week 6).

Run: ``uvicorn app.main:app --host 127.0.0.1 --port 8000`` (data folder from
``CLIPSTUDIO_DATA``, default ``<repo>/data``). The database is migrated on
startup, not at import.
"""

from __future__ import annotations

import base64
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlmodel import Session, select
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import db, frames
from app.files import resolve_data_path
from app.layout import dump_rect, parse_rect, profile_preset, required_rects, RectError
from app.models import Asset, StreamerProfile, Vod, new_id, now_ms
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


# --- app ------------------------------------------------------------------

def create_app(data_dir: Path | None = None) -> FastAPI:
    data_dir = Path(data_dir or os.environ.get("CLIPSTUDIO_DATA", DEFAULT_DATA_DIR)).resolve()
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

    @app.get("/profiles")
    def list_profiles() -> dict:
        with sess() as s:
            rows = s.exec(select(StreamerProfile).order_by(StreamerProfile.name, StreamerProfile.id)).all()
            return {"profiles": [profile_json(p) for p in rows]}

    @app.post("/profiles", status_code=201)
    def create_profile(body: ProfileCreate) -> dict:
        p = StreamerProfile(id=new_id("prf"), name=body.name)
        _apply(p, body.model_dump(exclude={"name"}) | {
            "face_rect": body.face_rect, "game_rect": body.game_rect})
        _check_profile(p)
        with sess() as s:
            s.add(p)
            s.commit()
        return profile_json(p)

    @app.get("/profiles/{profile_id}")
    def get_profile(profile_id: str) -> dict:
        with sess() as s:
            p = s.get(StreamerProfile, profile_id)
            if p is None:
                raise ApiError(404, "not_found", f"no profile {profile_id!r}")
            return profile_json(p)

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
            return profile_json(p)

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
