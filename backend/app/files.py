"""File helpers shared by the stages that publish into data/ (render, export).

docs/SPEC.md "Atomic files": write into tmp/{job_id}/, validate, fsync,
rename to the final path on the same filesystem, then commit the DB row.
"""

from __future__ import annotations

import hashlib
import os
import stat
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


class ImportRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def resolve_import_path(import_root: Path, path: str) -> Path:
    """A local import file, which must resolve to a regular file under ``import_root``
    (docs/SPEC.md "Security and rights > Path traversal").

    ``path`` is absolute or relative to the root. It is checked as written
    first (so ``..`` never probes outside the root), then with every symlink
    followed: a link inside the root that points out of it is rejected, as is
    anything that is not a regular file (folders, FIFOs, devices).
    """
    if not path or "\x00" in path:
        raise ImportRejected("import_path", "the import path is empty or contains a NUL byte")
    root_written = os.path.normpath(os.path.abspath(import_root))
    root = os.path.realpath(import_root)
    candidate = os.path.normpath(path if os.path.isabs(path) else os.path.join(root, path))
    if not (_under(candidate, root) or _under(candidate, root_written)):
        raise ImportRejected("import_outside_root", f"{path!r} is not inside the import folder {str(import_root)!r}")
    try:
        resolved = Path(candidate).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        raise ImportRejected("import_missing", f"{path!r} does not exist") from None
    except (OSError, RuntimeError) as e:  # symlink loop, permissions
        raise ImportRejected("import_path", f"{path!r} cannot be resolved: {e}") from None
    if not _under(str(resolved), root):
        raise ImportRejected("import_outside_root", f"{path!r} links outside the import folder")
    if not stat.S_ISREG(os.stat(resolved).st_mode):
        raise ImportRejected("import_not_file", f"{path!r} is not a regular file")
    return resolved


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
