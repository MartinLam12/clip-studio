"""Download all: one streamed ZIP of a generation's current ready renders.

docs/SPEC.md "API and routes": ``GET /generations/{id}/download-all`` is a
streamed ZIP (stored, no compression) of current ready renders plus a manifest
listing warnings and omissions. No job.

* "Current ready render" is the clip's ``ready_render_id``: the video the
  gallery plays and downloads. While an edit renders (or after it failed) that
  is the older revision; the manifest says so (``newer_revision``).
* Every file is opened while the plan is made, so a file that disappears
  mid-download still streams; a file that is missing or has the wrong size at
  plan time is omitted with reason ``file_missing``.
* Clips without a ready render are omitted with their status as the reason.
* The ZIP is written to an unseekable sink and drained in chunks, so memory
  stays flat and nothing is written under data/.
"""

from __future__ import annotations

import json
import os
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Iterator

from sqlmodel import Session

from app import generations
from app.files import resolve_data_path
from app.models import Asset, Clip, ClipSpecRow, Generation, Render, now_ms
from app.worker import JobError

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
CHUNK = 1 << 20
ZIP64_LIMIT = (1 << 31) - 1


@dataclass
class _Entry:
    name: str
    handle: IO[bytes]
    size: int


@dataclass
class Plan:
    generation_id: str
    manifest: dict[str, Any]
    entries: list[_Entry] = field(default_factory=list)

    def close(self) -> None:
        for e in self.entries:
            e.handle.close()


def _spec(s: Session, clip_id: str, revision: int | None) -> dict[str, Any] | None:
    if revision is None:
        return None
    row = s.get(ClipSpecRow, (clip_id, revision))
    try:
        return json.loads(row.spec_json) if row else None
    except ValueError:
        return None


def _hook(spec: dict[str, Any] | None, item: dict[str, Any]) -> str | None:
    if spec is None:
        return item.get("hook_text")
    return next((o.get("text") for o in spec.get("overlays", []) if o.get("kind") == "hook"), None)


def _open_ready(data_dir: Path, asset: Asset | None) -> tuple[IO[bytes], int] | None:
    """The render file opened for reading, or None if it is gone or changed size."""
    if asset is None or asset.state != "ready":
        return None
    try:
        path = resolve_data_path(data_dir, asset.relative_path)
        f = open(path, "rb")
    except (JobError, OSError):
        return None
    size = os.fstat(f.fileno()).st_size
    if asset.size_bytes is not None and size != asset.size_bytes:
        f.close()
        return None
    return f, size


def plan(s: Session, data_dir: Path, gen: Generation) -> Plan:
    """What goes in the ZIP, in rank order, with files already open. Call ``close`` if not streamed."""
    out = Plan(generation_id=gen.id, manifest={})
    included: list[dict[str, Any]] = []
    omitted: list[dict[str, Any]] = []
    # Read before any file is opened, so a failure here leaks nothing.
    gen_json = generations.generation_json(s, gen)
    errors = {e["clip_id"]: {"stage": e["stage"], "code": e["code"], "message": e["message"]}
              for e in gen_json["errors"] if e.get("clip_id")}
    try:
        for item in generations.selection(gen)["clips"]:
            clip = s.get(Clip, item["clip_id"])
            if clip is None or clip.generation_id != gen.id:
                continue
            base = {"clip_id": clip.id, "rank": item.get("rank"), "status": clip.status}
            try:
                warnings = json.loads(clip.warnings_json or "[]")
            except ValueError:
                warnings = []
            render = s.get(Render, clip.ready_render_id) if clip.ready_render_id else None
            if render is None or render.status != "ready" or render.clip_id != clip.id or render.asset_id is None:
                # A clip that says it has a video but has no usable render is not "ready" here.
                reason = "no_ready_render" if clip.status in generations.VIDEO_OK else clip.status
                omitted.append(base | {"reason": reason, "warnings": warnings, "error": errors.get(clip.id)})
                continue
            asset = s.get(Asset, render.asset_id)
            opened = _open_ready(data_dir, asset)
            if opened is None:
                omitted.append(base | {"reason": "file_missing", "warnings": warnings, "error": None})
                continue
            handle, size = opened
            rank = item.get("rank")
            name = f"{rank:02d}_{clip.id}.mp4" if isinstance(rank, int) else f"{clip.id}.mp4"
            out.entries.append(_Entry(name=name, handle=handle, size=size))
            spec = _spec(s, clip.id, render.spec_revision)
            meta = (spec or {}).get("meta", {})
            segs = (spec or {}).get("segments") or []
            entry = base | {
                "file": name,
                "render_id": render.id,
                "spec_revision": render.spec_revision,
                "size_bytes": size,
                "sha256": asset.sha256,
                "start_ms": segs[0].get("source_in_ms") if segs else item.get("start_ms"),
                "end_ms": segs[-1].get("source_out_ms") if segs else item.get("end_ms"),
                "preset": (spec or {}).get("preset", {}).get("id"),
                "hook_text": _hook(spec, item),
                "title": meta.get("title"),
                "credit": meta.get("credit"),
                "hashtags": meta.get("hashtags"),
                "description": meta.get("description"),
                "warnings": warnings,
            }
            if clip.current_revision is not None and clip.current_revision != render.spec_revision:
                # An edit is rendering or failed: this is the last good video.
                entry["newer_revision"] = clip.current_revision
                if clip.id in errors:
                    entry["edit_error"] = errors[clip.id]
            included.append(entry)
    except BaseException:
        out.close()
        raise
    out.manifest = {
        "manifest_version": MANIFEST_VERSION,
        "generation_id": gen.id,
        "vod_id": gen.vod_id,
        "generation_state": gen_json["state"],
        "created_at": now_ms(),
        "clips": included,
        "omitted": omitted,
    }
    return out


class _Sink:
    """Write-only, unseekable buffer: zipfile streams into it with data descriptors."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._pos = 0

    def write(self, data) -> int:
        self._buf += data
        self._pos += len(data)
        return len(data)

    def tell(self) -> int:  # zipfile asks for the offset; seek stays unsupported
        return self._pos

    def flush(self) -> None:
        pass

    def drain(self) -> bytes:
        data = bytes(self._buf)
        self._buf.clear()
        return data


def stream(p: Plan) -> Iterator[bytes]:
    """The ZIP bytes: manifest.json first, then each video, all stored. Closes the files."""
    sink = _Sink()
    try:
        with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            zf.writestr(MANIFEST_NAME, json.dumps(p.manifest, indent=2, ensure_ascii=False) + "\n")
            yield sink.drain()
            for e in p.entries:
                info = zipfile.ZipInfo(e.name, date_time=time.localtime()[:6])
                info.compress_type = zipfile.ZIP_STORED
                info.file_size = e.size
                with zf.open(info, "w", force_zip64=e.size > ZIP64_LIMIT) as w:
                    while chunk := e.handle.read(CHUNK):
                        w.write(chunk)
                        if (data := sink.drain()):
                            yield data
                e.handle.close()
                if (data := sink.drain()):
                    yield data
        if (data := sink.drain()):
            yield data
    finally:
        p.close()
