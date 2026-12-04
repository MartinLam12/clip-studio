"""The ``render`` job stage: pinned spec revision + source asset -> ready render.

docs/SPEC.md "Atomic files": write into tmp/{job_id}/, validate (the renderer
probes and decode-checks), fsync, rename to
media/{vod_id}/clips/{clip_id}/{revision}/{render_id}/ on the same filesystem,
then commit the asset row, the ready render and the job's success together.
A render that is not ``ready`` is never served.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath

from sqlmodel import Session

from app import jobs, proc, renderer
from app.jobs import Outcome
from app.models import Asset, Clip, ClipSpecRow, Job, Render, new_id, now_ms
from app.schemas import ClipSpec
from app.worker import JobContext, JobError

SOURCE_KINDS = ("source", "section")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_asset_path(data_dir: Path, relative_path: str) -> Path:
    """An asset's file, refusing anything that would leave the data dir."""
    rel = PurePosixPath(relative_path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise JobError("asset_path", f"asset path {relative_path!r} is not a plain relative path")
    path = (data_dir / rel).resolve()
    if not path.is_relative_to(data_dir.resolve()):
        raise JobError("asset_path", f"asset path {relative_path!r} leaves the data folder")
    return path


def write_synced(path: Path, content: str) -> None:
    """Write via a partial name, fsync, rename."""
    partial = path.with_name(path.name + ".partial")
    with open(partial, "w") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(partial, path)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class RenderStage:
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
            render_id, clip_id, revision = render.id, render.clip_id, render.spec_revision
            spec_hash = row.content_hash

        source_path = self._check_source(ctx.data_dir, spec, asset)
        work = ctx.tmp_dir / "render"
        try:
            result = renderer.render(spec, source_path, work, cancel=ctx.cancel, pgid_file=ctx.pgid_file)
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
                clip.status = "ready"
                s.add(clip)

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

    def on_end(self, session: Session, job: Job, status: str) -> None:
        jobs.end_render(session, job, status)
