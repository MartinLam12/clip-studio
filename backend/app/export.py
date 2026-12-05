"""Export: a validated, ready render -> ``data/outbox/{export_id}/``.

docs/SPEC.md "Component contracts > Export" and "Atomic files":

* ``request_export`` creates at most one export per render (unique
  ``render_id``) together with its job. Asking again returns the same export
  and creates nothing: repeat export returns the same result.
* ``ExportStage`` (job stage ``export``) checks the render is ready and its
  file matches the asset row, copies it into ``tmp/{job_id}/export/``,
  re-hashes and probes the copy (codec, size, 30 fps, decoded frame count),
  writes ``metadata.txt`` and ``manifest.json`` (pinned revision, credit,
  output SHA-256), fsyncs, renames the folder to ``outbox/{export_id}/`` and
  only then commits the export as ``ready``. Only ready renders are exported.

Outbox folder::

    outbox/{export_id}/
      clip.mp4
      metadata.txt
      manifest.json
"""

from __future__ import annotations

import json
import os
import shutil
from fractions import Fraction

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import generations, jobs, proc
from app.files import fsync_dir, fsync_file, resolve_data_path, sha256_file, write_synced
from app.jobs import NewJob, Outcome
from app.media import ProbeError, ProbeTimeout, probe
from app.models import Asset, Clip, ClipSpecRow, Export, Job, Render, new_id, now_ms
from app.schemas import ClipSpec
from app.worker import JobContext, JobError

OUTBOX = "outbox"
VIDEO_FILE = "clip.mp4"
METADATA_FILE = "metadata.txt"
MANIFEST_FILE = "manifest.json"
MANIFEST_VERSION = 1


class ExportStateError(RuntimeError):
    """The render cannot be exported (unknown, not ready, or a preview)."""


def request_export(session: Session, render_id: str, *, commit: bool = True) -> tuple[Export, int | None]:
    """The render's export, creating it and its job if there is none yet.

    Returns (export, new job id). An export that is ready, pending or running
    is returned as it is (job id None). A failed or cancelled one keeps its row
    and gets a new job attempt. With ``commit=False`` the caller's transaction
    commits (the render stage uses this so the export is queued in the same
    transaction that marks the render ready).
    """
    existing = session.exec(select(Export).where(Export.render_id == render_id)).first()
    if existing is not None:
        if existing.status not in ("failed", "cancelled"):
            return existing, None
        last = jobs.latest_export_job(session, render_id)
        if last is None or last.status not in ("failed", "interrupted", "cancelled"):
            return existing, None
        try:
            job_id = jobs.requeue_export(session, last)  # sets the export back to pending
            if commit:
                session.commit()
        except BaseException:
            if commit:
                session.rollback()
            raise
        return session.get(Export, existing.id), job_id
    render = session.get(Render, render_id)
    if render is None:
        raise KeyError(f"unknown render {render_id!r}")
    if render.status != "ready" or render.asset_id is None:
        raise ExportStateError(f"render {render_id} is {render.status}; only ready renders are exported")
    if render.kind != "final":
        raise ExportStateError(f"render {render_id} is a {render.kind} render; only final renders are exported")
    clip = session.get(Clip, render.clip_id)
    asset = session.get(Asset, render.asset_id)
    export_id = new_id("exp")
    try:
        session.add(Export(id=export_id, render_id=render_id, relative_dir=f"{OUTBOX}/{export_id}",
                           status="pending"))
        session.flush()
        job_id = jobs.enqueue(session, NewJob(
            stage="export", run_key=jobs.export_run_key(render_id),
            input_hash=asset.sha256 if asset is not None else "", clip_id=render.clip_id,
            generation_id=clip.generation_id if clip is not None else None,
            vod_id=asset.vod_id if asset is not None else None,
        ))
        if job_id is None:
            raise jobs.JobStateError(f"render {render_id} already has an export job but no export row")
        if commit:
            session.commit()
    except IntegrityError:
        if not commit:
            raise
        # Another request created it first (unique render_id): return that one.
        session.rollback()
        return session.exec(select(Export).where(Export.render_id == render_id)).one(), None
    except BaseException:
        if commit:
            session.rollback()
        raise
    return session.get(Export, export_id), job_id


def metadata_text(spec: ClipSpec) -> str:
    """Plain-text post metadata: title, credit, hashtags, then the description."""
    meta = spec.meta

    def one_line(text: str) -> str:
        return " ".join(text.split())

    tags = " ".join(t if t.startswith("#") else f"#{t}" for t in (one_line(t) for t in meta.hashtags) if t)
    lines = [
        f"Title: {one_line(meta.title)}",
        f"Credit: {one_line(meta.credit)}",
        f"Hashtags: {tags}",
        "Description:",
        meta.description.replace("\r\n", "\n").replace("\r", "\n"),
    ]
    return "\n".join(lines).rstrip("\n") + "\n"


class ExportStage:
    def run(self, ctx: JobContext) -> Outcome:
        with ctx.session() as s:
            exp = jobs.export_for_job(s, ctx.job)
            if exp is None:
                raise JobError("export_missing", f"job {ctx.job.id} has no export row")
            if exp.status == "ready":
                return Outcome()  # already published; nothing to redo
            render = s.get(Render, exp.render_id)
            if render is None or render.status != "ready" or render.asset_id is None:
                raise JobError("render_not_ready", f"render {exp.render_id} is not ready; only ready renders are exported")
            asset = s.get(Asset, render.asset_id)
            if asset is None or asset.kind != "render" or asset.state != "ready":
                raise JobError("asset_missing", f"render {render.id} has no ready render asset")
            row = s.get(ClipSpecRow, (render.clip_id, render.spec_revision))
            if row is None:
                raise JobError("spec_missing", f"clip {render.clip_id} has no revision {render.spec_revision}")
            clip = s.get(Clip, render.clip_id)
            spec = ClipSpec.model_validate_json(row.spec_json)
            render_manifest = json.loads(render.manifest_json or "{}")
            exp.status = "running"
            s.add(exp)
            s.commit()
            export_id, rel_dir = exp.id, exp.relative_dir
            render_id, clip_id, revision, spec_hash = render.id, render.clip_id, render.spec_revision, row.content_hash
            generation_id = clip.generation_id if clip is not None else None
            warnings = json.loads(clip.warnings_json) if clip is not None else []
            asset_sha, asset_size, asset_path = asset.sha256, asset.size_bytes, asset.relative_path
            vod_id = asset.vod_id

        src = resolve_data_path(ctx.data_dir, asset_path)
        if not src.is_file():
            raise JobError("asset_missing", f"render file is missing: {asset_path}")
        if src.stat().st_size != asset_size:
            raise JobError("export_mismatch", f"render file size differs from its asset row: {asset_path}")
        final_dir = resolve_data_path(ctx.data_dir, rel_dir)
        if final_dir.exists():
            # An earlier attempt published but could not commit: the publish wins
            # if it is complete; anything else there is not ours to keep.
            adopted = self._published_manifest(final_dir, export_id, render_id, asset_sha)
            if adopted is not None:
                return Outcome(apply=self._mark_ready(export_id, adopted))
            shutil.rmtree(final_dir)

        work = ctx.tmp_dir / "export"
        work.mkdir(parents=True)
        partial = work / (VIDEO_FILE + ".partial")
        shutil.copyfile(src, partial)
        fsync_file(partial)
        video_sha = sha256_file(partial)
        if video_sha != asset_sha:
            raise JobError("export_mismatch", f"render file SHA-256 differs from its asset row: {asset_path}")
        frames = render_manifest.get("output", {}).get("frames")
        self._validate(partial, spec, frames)
        os.replace(partial, work / VIDEO_FILE)

        metadata = metadata_text(spec)
        write_synced(work / METADATA_FILE, metadata)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "export_id": export_id,
            "render_id": render_id,
            "clip_id": clip_id,
            "generation_id": generation_id,
            "vod_id": vod_id,
            "spec_revision": revision,
            "spec_content_hash": spec_hash,
            "schema_version": spec.schema_version,
            "preset": {"id": spec.preset.id, "version": spec.preset.version},
            "source": {"asset_id": spec.source.asset_id, "sha256": spec.source.sha256,
                       "offset_ms": spec.source.offset_ms},
            "credit": spec.meta.credit,
            "title": spec.meta.title,
            "description": spec.meta.description,
            "hashtags": list(spec.meta.hashtags),
            "warnings": warnings,
            "files": {
                VIDEO_FILE: {"sha256": video_sha, "size_bytes": asset_size, "frames": frames},
                METADATA_FILE: {"sha256": sha256_file(work / METADATA_FILE),
                                "size_bytes": (work / METADATA_FILE).stat().st_size},
            },
            "exported_at": now_ms(),
        }
        manifest_text = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False)
        write_synced(work / MANIFEST_FILE, manifest_text)
        fsync_dir(work)

        final_dir.parent.mkdir(parents=True, exist_ok=True)
        if ctx.cancel.is_set():  # last point where cancel wins; after the rename, the publish wins
            raise proc.Cancelled("cancelled before publish")
        os.replace(work, final_dir)
        fsync_dir(final_dir.parent)

        return Outcome(apply=self._mark_ready(export_id, manifest))

    @staticmethod
    def _mark_ready(export_id: str, manifest: dict):
        def apply(s: Session) -> None:
            e = s.get(Export, export_id, populate_existing=True)
            e.status = "ready"
            e.manifest_json = json.dumps(manifest, sort_keys=True, ensure_ascii=False)
            s.add(e)
            s.flush()
            generations.refresh_state(s, manifest.get("generation_id"))

        return apply

    @staticmethod
    def _published_manifest(folder, export_id: str, render_id: str, asset_sha: str) -> dict | None:
        """The manifest of a complete outbox folder for this export, else None."""
        try:
            names = sorted(p.name for p in folder.iterdir())
            if names != sorted((VIDEO_FILE, METADATA_FILE, MANIFEST_FILE)):
                return None
            manifest = json.loads((folder / MANIFEST_FILE).read_text())
            files = manifest["files"]
            ok = (manifest.get("export_id") == export_id and manifest.get("render_id") == render_id
                  and files[VIDEO_FILE]["sha256"] == asset_sha == sha256_file(folder / VIDEO_FILE)
                  and files[METADATA_FILE]["sha256"] == sha256_file(folder / METADATA_FILE))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return manifest if ok else None

    @staticmethod
    def _validate(path, spec: ClipSpec, frames: int | None) -> None:
        """Probe and decode the copy: the same checks the renderer made before publishing."""
        try:
            info = probe(path, count_frames=True)
        except ProbeTimeout as e:
            raise JobError("export_timeout", f"decode check timed out: {e}", transient=True) from e
        except ProbeError as e:
            raise JobError("export_invalid", f"render file does not probe: {e}") from e
        problems = []
        if info.video_codec != spec.output.video_codec:
            problems.append(f"video codec {info.video_codec}")
        if info.audio_codec != spec.output.audio_codec:
            problems.append(f"audio codec {info.audio_codec}")
        if (info.width, info.height) != (spec.output.width, spec.output.height):
            problems.append(f"size {info.width}x{info.height}")
        if info.frame_rate != Fraction(spec.output.fps):
            problems.append(f"frame rate {info.frame_rate}")
        if frames is None or info.video_frames != frames:
            problems.append(f"{info.video_frames} frames, render manifest says {frames}")
        if problems:
            raise JobError("export_invalid", "render file is invalid: " + "; ".join(problems))

    def on_end(self, session: Session, job: Job, status: str) -> None:
        jobs.end_export(session, job, status)
        session.flush()
        generations.refresh_state(session, job.generation_id)
