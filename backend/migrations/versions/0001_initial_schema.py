"""Initial schema (docs/SPEC.md "Data model") and the three seeded presets.

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# docs/SPEC.md "Layout and visual style > Presets". Version 1 of each preset.
PRESETS = {
    "stacked-facecam": {
        "regions": {"face": {"y0_px": 0, "y1_px": 730}, "game": {"y0_px": 730, "y1_px": 1920}},
        "fit": {"face": "cover", "game": "cover"},
        "caption_anchor_y": 0.40,
        "hook_anchor_y": 0.07,
    },
    "talking-head": {
        "regions": {"face": {"y0_px": 0, "y1_px": 1920}},
        "fit": {"face": "cover"},
        "caption_anchor_y": 0.70,
        "hook_anchor_y": 0.10,
    },
    "safe-fit-blur": {
        "regions": {"strip": {"width_px": 1080, "height_px": 608, "centred": True}},
        "fit": {"background": "cover", "background_effect": "blur", "foreground": "contain"},
        "caption_anchor_y": 0.70,
        "hook_anchor_y": 0.25,
    },
}
SEED_CREATED_AT = 1_796_256_000_000  # 2026-12-03T00:00:00Z


def upgrade() -> None:
    presets = op.create_table(
        "presets",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("recipe_json", sa.String(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", "version"),
    )
    op.create_table(
        "streamer_profiles",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("face_rect", sa.String(), nullable=True),
        sa.Column("game_rect", sa.String(), nullable=True),
        sa.Column("source_width", sa.Integer(), nullable=True),
        sa.Column("source_height", sa.Integer(), nullable=True),
        sa.Column("default_preset", sa.String(), nullable=True),
        sa.Column("language", sa.String(), nullable=True),
        sa.Column("credit", sa.String(), nullable=False),
        sa.Column("campaign_notes", sa.String(), nullable=False),
        sa.Column("rights_confirmed_at", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "vods",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("profile_id", sa.String(), nullable=True),
        sa.Column("source_url", sa.String(), nullable=False),
        sa.Column("platform", sa.String(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("analysis_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["profile_id"], ["streamer_profiles.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "assets",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("vod_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("relative_path", sa.String(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("offset_ms", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["vod_id"], ["vods.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("relative_path"),
    )
    op.create_table(
        "candidates",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("vod_id", sa.String(), nullable=False),
        sa.Column("analysis_revision", sa.Integer(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("heuristic_score", sa.Float(), nullable=True),
        sa.Column("llm_json", sa.String(), nullable=True),
        sa.Column("rejection_reason", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["vod_id"], ["vods.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_candidates_vod_revision", "candidates", ["vod_id", "analysis_revision"])
    op.create_table(
        "generations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("vod_id", sa.String(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("request_key", sa.String(), nullable=False),
        sa.Column("request_hash", sa.String(), nullable=False),
        sa.Column("settings_json", sa.String(), nullable=False),
        sa.Column("analysis_revision", sa.Integer(), nullable=False),
        sa.Column("selection_json", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["vod_id"], ["vods.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_key"),
    )
    op.create_table(
        "clips",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("generation_id", sa.String(), nullable=False),
        sa.Column("candidate_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("current_revision", sa.Integer(), nullable=True),
        sa.Column("delivery_revision", sa.Integer(), nullable=True),
        sa.Column("ready_render_id", sa.String(), nullable=True),
        sa.Column("review_state", sa.String(), nullable=False),
        sa.Column("warnings_json", sa.String(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"]),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("generation_id", "candidate_id", name="uq_clips_generation_candidate"),
    )
    op.create_table(
        "clip_specs",
        sa.Column("clip_id", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("spec_json", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"]),
        sa.PrimaryKeyConstraint("clip_id", "revision"),
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("generation_id", sa.String(), nullable=True),
        sa.Column("vod_id", sa.String(), nullable=True),
        sa.Column("clip_id", sa.String(), nullable=True),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("run_key", sa.String(), nullable=False),
        sa.Column("input_hash", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("not_before", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("heartbeat_at", sa.Integer(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("error_message", sa.String(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"]),
        sa.ForeignKeyConstraint(["generation_id"], ["generations.id"]),
        sa.ForeignKeyConstraint(["vod_id"], ["vods.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key"),
    )
    op.create_index("ix_jobs_status_priority_created", "jobs", ["status", "priority", "created_at"])
    op.create_table(
        "posts",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("clip_id", sa.String(), nullable=False),
        sa.Column("platform", sa.String(), nullable=False),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("posted_at", sa.Integer(), nullable=True),
        sa.Column("views", sa.Integer(), nullable=True),
        sa.Column("views_checked_at", sa.Integer(), nullable=True),
        sa.Column("notes", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_posts_clip", "posts", ["clip_id"])
    op.create_table(
        "renders",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("clip_id", sa.String(), nullable=False),
        sa.Column("spec_revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("asset_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("manifest_json", sa.String(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["asset_id"], ["assets.id"]),
        sa.ForeignKeyConstraint(["clip_id", "spec_revision"], ["clip_specs.clip_id", "clip_specs.revision"],
                                name="fk_renders_clip_spec"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id"),
    )
    op.create_index("ix_renders_clip_revision", "renders", ["clip_id", "spec_revision"])
    op.create_table(
        "exports",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("render_id", sa.String(), nullable=False),
        sa.Column("relative_dir", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("manifest_json", sa.String(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["render_id"], ["renders.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("render_id"),
    )

    op.bulk_insert(presets, [
        {"id": pid, "version": 1, "recipe_json": json.dumps(recipe, sort_keys=True), "created_at": SEED_CREATED_AT}
        for pid, recipe in PRESETS.items()
    ])


def downgrade() -> None:
    for name in ("exports", "renders", "posts", "jobs", "clip_specs", "clips", "generations",
                 "candidates", "assets", "vods", "streamer_profiles", "presets"):
        op.drop_table(name)
