"""SQLite tables (docs/SPEC.md "Data model").

SQLite is authoritative; files on disk are derived. Every time column is
integer milliseconds since the Unix epoch (UTC), so the claim query can
compare ``not_before <= :now`` without date parsing. JSON columns are TEXT
holding canonical JSON. Entity IDs are short prefixed strings (they appear in
ClipSpecs, which allow ``[A-Za-z0-9_-]{1,64}``); job IDs are integers.

The schema is created by the Alembic migration in ``migrations/``; a test
checks that migration and these models agree.
"""

from __future__ import annotations

import secrets
import time

from sqlalchemy import Column, ForeignKeyConstraint, Index, Integer, UniqueConstraint, false
from sqlmodel import Field, SQLModel


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


# Allowed values (stored as plain TEXT; checked in code, not by SQLite).
JOB_STATUSES = ("pending", "running", "succeeded", "failed", "cancelled", "interrupted")
JOB_FINAL = ("succeeded", "failed", "cancelled", "interrupted")
CLIP_STATUSES = ("queued", "packaging", "rendering", "ready", "needs_attention", "failed", "cancelled")
RENDER_STATUSES = ("pending", "running", "ready", "failed", "cancelled")
GENERATION_STATES = ("queued", "running", "completed", "partial", "empty", "failed", "cancelled")
ASSET_KINDS = ("audio", "chat", "words", "signals", "source", "section", "font", "render")
ASSET_STATES = ("ready", "missing", "deleted")


class StreamerProfile(SQLModel, table=True):
    __tablename__ = "streamer_profiles"

    id: str = Field(primary_key=True)
    name: str
    face_rect: str | None = None  # JSON normalized rect
    game_rect: str | None = None
    source_width: int | None = None
    source_height: int | None = None
    default_preset: str | None = None
    language: str | None = None
    credit: str = ""
    campaign_notes: str = ""
    rights_confirmed_at: int | None = None
    # False for a draft (proposed rectangles nobody has checked yet). Layout
    # only uses a confirmed profile.
    confirmed: bool = Field(default=False, sa_column_kwargs={"server_default": false()})


class Vod(SQLModel, table=True):
    __tablename__ = "vods"

    id: str = Field(primary_key=True)
    profile_id: str | None = Field(default=None, foreign_key="streamer_profiles.id")
    source_url: str
    platform: str
    duration_ms: int | None = None
    state: str = "importing"  # importing / ready / failed
    analysis_revision: int = 0
    created_at: int = Field(default_factory=now_ms)


class Asset(SQLModel, table=True):
    __tablename__ = "assets"

    id: str = Field(primary_key=True)
    vod_id: str | None = Field(default=None, foreign_key="vods.id")  # None for fonts
    kind: str
    relative_path: str = Field(unique=True)  # relative to the data dir
    sha256: str
    size_bytes: int
    offset_ms: int | None = None
    metadata_json: str = "{}"
    state: str = "ready"


class Generation(SQLModel, table=True):
    __tablename__ = "generations"

    id: str = Field(primary_key=True)
    vod_id: str = Field(foreign_key="vods.id")
    mode: str  # auto / manual
    request_key: str = Field(unique=True)
    request_hash: str
    settings_json: str = "{}"
    analysis_revision: int = 0
    selection_json: str | None = None
    state: str = "queued"
    cancel_requested: bool = False
    created_at: int = Field(default_factory=now_ms)
    finished_at: int | None = None


class Job(SQLModel, table=True):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_priority_created", "status", "priority", "created_at"),)

    id: int | None = Field(default=None, sa_column=Column(Integer, primary_key=True, autoincrement=True))
    generation_id: str | None = Field(default=None, foreign_key="generations.id")
    vod_id: str | None = Field(default=None, foreign_key="vods.id")
    clip_id: str | None = Field(default=None, foreign_key="clips.id")
    stage: str
    run_key: str = Field(unique=True)
    input_hash: str = ""
    status: str = "pending"
    priority: int = 0
    not_before: int = 0
    attempt: int = 1
    heartbeat_at: int | None = None
    cancel_requested: bool = False
    error_code: str | None = None
    error_message: str | None = None
    created_at: int = Field(default_factory=now_ms)
    finished_at: int | None = None


class Candidate(SQLModel, table=True):
    __tablename__ = "candidates"
    __table_args__ = (Index("ix_candidates_vod_revision", "vod_id", "analysis_revision"),)

    id: str = Field(primary_key=True)
    vod_id: str = Field(foreign_key="vods.id")
    analysis_revision: int = 0
    origin: str  # detected / manual
    start_ms: int
    end_ms: int
    heuristic_score: float | None = None
    llm_json: str | None = None
    rejection_reason: str | None = None


class Clip(SQLModel, table=True):
    __tablename__ = "clips"
    __table_args__ = (UniqueConstraint("generation_id", "candidate_id", name="uq_clips_generation_candidate"),)

    id: str = Field(primary_key=True)
    generation_id: str = Field(foreign_key="generations.id")
    candidate_id: str = Field(foreign_key="candidates.id")
    status: str = "queued"
    current_revision: int | None = None
    delivery_revision: int | None = None
    # No FK: clips <-> renders would be a cycle SQLite cannot add later with
    # ALTER TABLE. Code only sets it to a ready render of this clip.
    ready_render_id: str | None = None
    review_state: str = "unreviewed"
    warnings_json: str = "[]"
    # Layout decision from packaging: preset, reason code and text, and the
    # face check's frame times and faces (docs/SPEC.md "Layout decision").
    layout_json: str | None = None
    created_at: int = Field(default_factory=now_ms)


class ClipSpecRow(SQLModel, table=True):
    """Append-only ClipSpec revisions."""

    __tablename__ = "clip_specs"

    clip_id: str = Field(primary_key=True, foreign_key="clips.id")
    revision: int = Field(primary_key=True)
    schema_version: int
    spec_json: str
    content_hash: str
    created_at: int = Field(default_factory=now_ms)


class Render(SQLModel, table=True):
    __tablename__ = "renders"
    __table_args__ = (
        ForeignKeyConstraint(["clip_id", "spec_revision"], ["clip_specs.clip_id", "clip_specs.revision"],
                             name="fk_renders_clip_spec"),
        Index("ix_renders_clip_revision", "clip_id", "spec_revision"),
    )

    id: str = Field(primary_key=True)
    clip_id: str
    spec_revision: int
    kind: str = "final"  # final / preview
    job_id: int | None = Field(default=None, unique=True, foreign_key="jobs.id")
    asset_id: str | None = Field(default=None, foreign_key="assets.id")
    status: str = "pending"
    manifest_json: str | None = None
    created_at: int = Field(default_factory=now_ms)


class Export(SQLModel, table=True):
    __tablename__ = "exports"

    id: str = Field(primary_key=True)
    render_id: str = Field(unique=True, foreign_key="renders.id")
    relative_dir: str
    status: str = "pending"
    manifest_json: str | None = None
    created_at: int = Field(default_factory=now_ms)


class PresetRow(SQLModel, table=True):
    __tablename__ = "presets"

    id: str = Field(primary_key=True)
    version: int = Field(primary_key=True)
    recipe_json: str
    created_at: int = Field(default_factory=now_ms)


class Post(SQLModel, table=True):
    __tablename__ = "posts"
    __table_args__ = (Index("ix_posts_clip", "clip_id"),)

    id: str = Field(primary_key=True)
    clip_id: str = Field(foreign_key="clips.id")
    platform: str
    url: str
    posted_at: int | None = None
    views: int | None = None
    views_checked_at: int | None = None
    notes: str = ""
