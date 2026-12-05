"""Post tracker (docs/SPEC.md "Data model > posts"): where each clip went and its views.

Posts are entered by hand. Nothing here reads or writes clip state.
"""

from __future__ import annotations

import json
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlmodel import Session, select

from app import generations
from app.models import Candidate, Clip, ClipSpecRow, Generation, Post, Vod

MAX_MS = 4_102_444_800_000  # 2100-01-01


def _check_url(value: str) -> str:
    """http(s) with a host; no credentials. The page renders it as a link."""
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises on a bad port
    except ValueError:
        raise ValueError("url must be an http or https link") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("url must be an http or https link")
    if parts.username is not None or parts.password is not None:
        raise ValueError("url must not contain a user name or password")
    if any(c.isspace() for c in value):
        raise ValueError("url must not contain spaces")
    return value


Platform = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Url = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
                AfterValidator(_check_url)]
Views = Annotated[int, Field(ge=0, le=10**12, strict=True)]
Millis = Annotated[int, Field(ge=0, le=MAX_MS, strict=True)]
Notes = Annotated[str, StringConstraints(max_length=2000)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class PostCreate(_Body):
    platform: Platform
    url: Url
    posted_at: Millis | None = None  # default: now
    views: Views | None = None
    notes: Notes = ""


class PostPatch(_Body):
    """Every field optional. ``views`` (even unchanged) records a new check time; null clears it."""

    platform: Platform | None = None
    url: Url | None = None
    posted_at: Millis | None = None
    views: Views | None = None
    notes: Notes | None = None


NOT_NULL = ("platform", "url", "posted_at", "notes")


def apply_patch(post: Post, changes: dict[str, Any], now: int) -> None:
    for key, value in changes.items():
        setattr(post, key, value)
    if "views" in changes:
        post.views_checked_at = None if changes["views"] is None else now


def duplicate(session: Session, clip_id: str, url: str, exclude_id: str | None = None) -> bool:
    q = select(Post.id).where(Post.clip_id == clip_id, Post.url == url)
    if exclude_id is not None:
        q = q.where(Post.id != exclude_id)
    return session.exec(q).first() is not None


class ClipInfo:
    """Clip summaries for post rows, cached per request (many posts share a generation)."""

    def __init__(self, session: Session) -> None:
        self.s = session
        self._gens: dict[str, Generation | None] = {}
        self._cache: dict[str, dict[str, Any] | None] = {}

    def get(self, clip_id: str) -> dict[str, Any] | None:
        if clip_id not in self._cache:
            self._cache[clip_id] = self._load(clip_id)
        return self._cache[clip_id]

    def _load(self, clip_id: str) -> dict[str, Any] | None:
        clip = self.s.get(Clip, clip_id)
        if clip is None:
            return None
        if clip.generation_id not in self._gens:
            self._gens[clip.generation_id] = self.s.get(Generation, clip.generation_id)
        gen = self._gens[clip.generation_id]
        item = generations.selection_item(gen, clip.id) if gen else None
        cand = self.s.get(Candidate, clip.candidate_id)
        vod = self.s.get(Vod, gen.vod_id) if gen else None
        hook = item.get("hook_text") if item else None
        if clip.current_revision is not None:
            row = self.s.get(ClipSpecRow, (clip.id, clip.current_revision))
            if row is not None:
                spec = json.loads(row.spec_json)
                hook = next((o.get("text") for o in spec.get("overlays", []) if o.get("kind") == "hook"), None)
        return {
            "id": clip.id,
            "generation_id": clip.generation_id,
            "status": clip.status,
            "rank": item.get("rank") if item else None,
            "start_ms": item["start_ms"] if item else (cand.start_ms if cand else None),
            "end_ms": item["end_ms"] if item else (cand.end_ms if cand else None),
            "hook_text": hook,
            "source_url": vod.source_url if vod else None,
        }


def post_json(p: Post, info: ClipInfo) -> dict[str, Any]:
    return {
        "id": p.id,
        "clip_id": p.clip_id,
        "platform": p.platform,
        "url": p.url,
        "posted_at": p.posted_at,
        "views": p.views,
        "views_checked_at": p.views_checked_at,
        "notes": p.notes,
        "clip": info.get(p.clip_id),
    }
