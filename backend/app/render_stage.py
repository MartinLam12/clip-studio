"""The ``render`` job stage: pinned spec revision + source asset -> ready render.

docs/SPEC.md "Atomic files": write into tmp/{job_id}/, validate (the renderer
probes and decode-checks), fsync, rename to
media/{vod_id}/clips/{clip_id}/{revision}/{render_id}/ on the same filesystem,
then commit the asset row, the ready render and the job's success together.
A render that is not ``ready`` is never served.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

from sqlmodel import Session

from app import export, generations, jobs, media, proc, renderer
from app.files import fsync_dir as _fsync_dir
from app.files import resolve_data_path as resolve_asset_path
from app.files import sha256_file, write_synced  # noqa: F401  (re-exported for callers and tests)
from app.captions import ASS_FILENAME, needs_font
from app.jobs import Outcome
from app.models import Asset, Clip, ClipSpecRow, Job, Render, new_id, now_ms
from app.schemas import ClipSpec
from app.worker import JobContext, JobError, disk_full_error

SOURCE_KINDS = ("source", "section")
WORST_CASE_BPS = 8_000_000  # "Disk" table: finals at ~8 Mbps worst case
RENDER_OVERHEAD_BYTES = 16 * 1024**2  # captions, manifests, command.json, font copy


def render_bytes_needed(spec: ClipSpec) -> int:
    """docs/SPEC.md "Disk": the final at worst ~8 Mbps, plus its export copy in tmp/ and outbox/."""
    seconds = renderer.total_frames(spec.timeline()) / renderer.FPS
    return 2 * int(seconds * WORST_CASE_BPS / 8) + RENDER_OVERHEAD_BYTES


class RenderStage:
    disk_reserve_bytes: int = media.DISK_RESERVE_BYTES  # also for subclasses that skip __init__

    def __init__(self, *, disk_reserve_bytes: int = media.DISK_RESERVE_BYTES) -> None:
        self.disk_reserve_bytes = disk_reserve_bytes

    def run(self, ctx: JobContext) -> Outcome:
        with ctx.session() as s:
            render = jobs.render_for_job(s, ctx.job.id)
            if render is None:
                raise JobError("render_missing", f"job {ctx.job.id} has no render row")
            render.status = "running"
            s.add(render)
            s.commit()
            row = s.get(ClipSpecRow, (render.clip_id, render.spec_revision))
            if row is None:
                raise JobError("spec_missing", f"clip {render.clip_id} has no revision {render.spec_revision}")
            spec = ClipSpec.model_validate_json(row.spec_json)
            asset = s.get(Asset, spec.source.asset_id)
            font = s.get(Asset, spec.captions.style.font_asset_id) if needs_font(spec) else None
            render_id, clip_id, revision = render.id, render.clip_id, render.spec_revision
            spec_hash = row.content_hash

        source_path = self._check_source(ctx.data_dir, spec, asset)
        font_path = self._check_font(ctx.data_dir, spec, font) if needs_font(spec) else None
        try:  # before any write: estimated need plus the reserve, else a clear error
            media.check_disk(ctx.data_dir, render_bytes_needed(spec), self.disk_reserve_bytes)
        except media.MediaError as e:
            raise JobError(e.code, e.message) from e
        work = ctx.tmp_dir / "render"
        try:
            result = renderer.render(spec, source_path, work, cancel=ctx.cancel, pgid_file=ctx.pgid_file,
                                     font_path=font_path)
        except renderer.RenderDiskFull as e:
            raise disk_full_error("render", str(e)) from e
        except renderer.RenderError as e:
            raise JobError("render_failed", str(e)) from e

        video_sha = sha256_file(result.video_path)
        size = result.video_path.stat().st_size
        rel_dir = PurePosixPath("media", spec.source.vod_id, "clips", clip_id, str(revision), render_id)
        manifest = {
            "render_id": render_id,
            "clip_id": clip_id,
            "spec_revision": revision,
            "spec_content_hash": spec_hash,
            "source": {"asset_id": spec.source.asset_id, "sha256": spec.source.sha256},
            "font": ({"asset_id": spec.captions.style.font_asset_id, "sha256": spec.captions.style.font_sha256}
                     if font_path is not None else None),
            "captions": ({"file": ASS_FILENAME, "sha256": sha256_file(work / ASS_FILENAME)}
                         if (work / ASS_FILENAME).exists() else None),
            "output": {"file": "video.mp4", "sha256": video_sha, "size_bytes": size, "frames": result.frames},
            "job_id": ctx.job.id,
            "rendered_at": now_ms(),
        }
        write_synced(work / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        _fsync_dir(work)

        final_dir = ctx.data_dir / rel_dir
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        if final_dir.exists():
            raise JobError("render_exists", f"{rel_dir} already exists")
        if ctx.cancel.is_set():  # last point where cancel wins; after the rename, the publish wins
            raise proc.Cancelled("cancelled before publish")
        os.replace(work, final_dir)
        _fsync_dir(final_dir.parent)

        asset_id = new_id("ast")

        def apply(s: Session) -> None:
            s.add(Asset(id=asset_id, vod_id=spec.source.vod_id, kind="render",
                        relative_path=str(rel_dir / "video.mp4"), sha256=video_sha, size_bytes=size,
                        metadata_json=json.dumps({"render_id": render_id, "frames": result.frames})))
            s.flush()
            r = s.get(Render, render_id, populate_existing=True)
            r.status = "ready"
            r.asset_id = asset_id
            r.manifest_json = json.dumps(manifest, sort_keys=True)
            s.add(r)
            clip = s.get(Clip, clip_id, populate_existing=True)
            if clip is not None and clip.current_revision == revision:
                clip.ready_render_id = render_id
                clip.status = jobs.ready_status(clip)  # needs_attention = valid video with warnings
                s.add(clip)
                if r.kind == "final":
                    # Each clip publishes as soon as it is ready: the export
                    # row and its job commit with the ready render.
                    s.flush()
                    export.request_export(s, render_id, commit=False)
                generations.refresh_state(s, clip.generation_id)

        return Outcome(apply=apply)

    @staticmethod
    def _check_source(data_dir: Path, spec: ClipSpec, asset: Asset | None) -> Path:
        src = spec.source
        if asset is None:
            raise JobError("asset_missing", f"source asset {src.asset_id!r} does not exist")
        if asset.kind not in SOURCE_KINDS:
            raise JobError("asset_kind", f"asset {asset.id!r} is a {asset.kind}, not a source or section")
        if asset.state != "ready":
            raise JobError("asset_missing", f"source asset {asset.id!r} is {asset.state}; rerenders need the original")
        if asset.sha256 != src.sha256:
            raise JobError("asset_mismatch", f"source asset {asset.id!r} has a different SHA-256 than the spec pins")
        path = resolve_asset_path(data_dir, asset.relative_path)
        if not path.is_file():
            raise JobError("asset_missing", f"source asset {asset.id!r} file is missing: {asset.relative_path}")
        if path.stat().st_size != asset.size_bytes:
            raise JobError("asset_mismatch", f"source asset {asset.id!r} file size differs from its row")
        return path

    @staticmethod
    def _check_font(data_dir: Path, spec: ClipSpec, asset: Asset | None) -> Path:
        style = spec.captions.style
        if asset is None or asset.kind != "font":
            raise JobError("font_missing", f"font asset {style.font_asset_id!r} does not exist")
        if asset.state != "ready":
            raise JobError("font_missing", f"font asset {asset.id!r} is {asset.state}")
        if asset.sha256 != style.font_sha256:
            raise JobError("font_mismatch", f"font asset {asset.id!r} has a different SHA-256 than the spec pins")
        path = resolve_asset_path(data_dir, asset.relative_path)
        if not path.is_file():
            raise JobError("font_missing", f"font asset {asset.id!r} file is missing: {asset.relative_path}")
        if path.stat().st_size != asset.size_bytes:
            raise JobError("font_mismatch", f"font asset {asset.id!r} file size differs from its row")
        return path

    def on_end(self, session: Session, job: Job, status: str) -> None:
        jobs.end_render(session, job, status)
        session.flush()
        generations.refresh_state(session, job.generation_id)
