"""File helpers shared by the stages that publish into data/ (render, export).

docs/SPEC.md "Atomic files": write into tmp/{job_id}/, validate, fsync,
rename to the final path on the same filesystem, then commit the DB row.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path, PurePosixPath

from app.worker import JobError


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_data_path(data_dir: Path, relative_path: str) -> Path:
    """A managed file or folder, refusing anything that would leave the data dir."""
    rel = PurePosixPath(relative_path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise JobError("asset_path", f"path {relative_path!r} is not a plain relative path")
    path = (data_dir / rel).resolve()
    if not path.is_relative_to(data_dir.resolve()):
        raise JobError("asset_path", f"path {relative_path!r} leaves the data folder")
    return path


def write_synced(path: Path, content: str) -> None:
    """Write via a partial name, fsync, rename."""
    partial = path.with_name(path.name + ".partial")
    with open(partial, "w") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(partial, path)


def fsync_file(path: Path) -> None:
    with open(path, "rb") as f:
        os.fsync(f.fileno())


def fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
