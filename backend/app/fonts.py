"""Caption fonts: pinned font assets (docs/SPEC.md "ClipSpec v1 > Rules > Assets").

A font is an asset like any other: a file under ``data/library/fonts/``,
referenced by asset ID and SHA-256 from ``captions.style``. libass picks fonts
by family name, so the ASS compiler needs the family and weight stored in the
file; :func:`read_font_info` reads them from the OpenType ``name`` and
``OS/2`` tables (single-font TTF/OTF files only, no collections).
"""

from __future__ import annotations

import json
import os
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from sqlmodel import Session, select

from app.files import fsync_dir, fsync_file, sha256_file
from app.models import Asset, new_id

FONT_DIR = PurePosixPath("library", "fonts")
FONT_SUFFIXES = (".ttf", ".otf")
MAX_FONT_BYTES = 50 * 1024 * 1024

# A bold sans font that ships with macOS; used by the gate script and tests.
# Nothing is downloaded: on another machine, install any TTF/OTF with install_font.
SYSTEM_FONT = Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf")

_SFNT_VERSIONS = (b"\x00\x01\x00\x00", b"OTTO", b"true")


class FontError(ValueError):
    """Not a usable single-font TTF/OTF file."""


@dataclass(frozen=True, slots=True)
class FontInfo:
    family: str
    weight: int  # OS/2 usWeightClass, 100-900


def _tables(data: bytes) -> dict[bytes, tuple[int, int]]:
    if len(data) < 12:
        raise FontError("file is too short to be a font")
    if data[:4] == b"ttcf":
        raise FontError("font collections (.ttc) are not supported; use a single TTF/OTF")
    if data[:4] not in _SFNT_VERSIONS:
        raise FontError("not a TrueType/OpenType font")
    (num,) = struct.unpack_from(">H", data, 4)
    if len(data) < 12 + 16 * num:
        raise FontError("truncated font table directory")
    tables = {}
    for i in range(num):
        tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if offset + length > len(data):
            raise FontError(f"font table {tag!r} runs past the end of the file")
        tables[tag] = (offset, length)
    return tables


def _family(data: bytes, offset: int, length: int) -> str | None:
    if length < 6:
        return None
    _, count, string_offset = struct.unpack_from(">HHH", data, offset)
    if 6 + 12 * count > length:
        raise FontError("truncated font name table")
    found: dict[int, str] = {}
    for i in range(count):
        platform, encoding, language, name_id, n, off = struct.unpack_from(">HHHHHH", data, offset + 6 + 12 * i)
        # Legacy family (1) only: libass matches fonts from fontsdir by it (or the
        # full name), not by the typographic family (16).
        if name_id != 1:
            continue
        start = offset + string_offset + off
        raw = data[start:start + n]
        if platform == 3 and encoding in (0, 1, 10):
            rank = 0 if language == 0x409 else 1
            text = raw.decode("utf-16-be", "replace")
        elif platform == 0:
            rank = 2
            text = raw.decode("utf-16-be", "replace")
        elif platform == 1 and encoding == 0:
            rank = 3
            text = raw.decode("mac_roman", "replace")
        else:
            continue
        if text.strip() and rank not in found:
            found[rank] = text.strip()
    return found[min(found)] if found else None


def read_font_info(path: Path) -> FontInfo:
    path = Path(path)
    if path.suffix.lower() not in FONT_SUFFIXES:
        raise FontError(f"font file must be one of {FONT_SUFFIXES}, got {path.name!r}")
    size = path.stat().st_size
    if size > MAX_FONT_BYTES:
        raise FontError(f"font file is {size} bytes; the limit is {MAX_FONT_BYTES}")
    data = path.read_bytes()
    tables = _tables(data)
    try:
        family = _family(data, *tables[b"name"]) if b"name" in tables else None
        weight = 400
        if b"OS/2" in tables and tables[b"OS/2"][1] >= 6:
            (weight,) = struct.unpack_from(">H", data, tables[b"OS/2"][0] + 4)
    except struct.error as e:
        raise FontError(f"malformed font: {e}") from None
    if not family:
        raise FontError("font has no family name")
    # A family name goes into the ASS style line; keep it to printable text without commas.
    if any(c in family for c in ",\r\n") or not family.isprintable():
        raise FontError(f"font family name {family!r} cannot be used in an ASS style")
    return FontInfo(family=family, weight=min(900, max(100, weight or 400)))


def install_font(session: Session, data_dir: Path, src: Path, *, asset_id: str | None = None) -> Asset:
    """Copy a font into data/library/fonts/ and register it as a ``font`` asset.

    Installing the same bytes again returns the existing asset. The file is
    written to a partial name, fsynced and renamed before the row commits.
    """
    src = Path(src)
    info = read_font_info(src)
    sha = sha256_file(src)
    existing = session.exec(select(Asset).where(Asset.kind == "font", Asset.sha256 == sha,
                                                Asset.state == "ready")).first()
    if existing is not None and asset_id in (None, existing.id):
        return existing
    if existing is not None:
        raise FontError(f"these font bytes are already installed as {existing.id!r}, not {asset_id!r}")
    asset_id = asset_id or new_id("font")
    if session.get(Asset, asset_id) is not None:
        raise FontError(f"asset {asset_id!r} already exists with different content")
    rel = FONT_DIR / f"{asset_id}{src.suffix.lower()}"
    dest = Path(data_dir) / rel
    if dest.exists():
        raise FontError(f"{rel} already exists; refusing to overwrite another font's file")
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    shutil.copyfile(src, partial)
    fsync_file(partial)
    if sha256_file(partial) != sha:
        partial.unlink(missing_ok=True)
        raise FontError(f"font {src} changed while it was being copied")
    os.replace(partial, dest)
    fsync_dir(dest.parent)
    asset = Asset(id=asset_id, vod_id=None, kind="font", relative_path=str(rel), sha256=sha,
                  size_bytes=dest.stat().st_size,
                  metadata_json=json.dumps({"family": info.family, "weight": info.weight}))
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return asset
