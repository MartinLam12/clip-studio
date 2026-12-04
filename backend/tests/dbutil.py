"""Helpers for tests that need a migrated database and a clip to render."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from sqlalchemy import Engine
from sqlmodel import Session

from app import db
from app.models import Asset, Candidate, Clip, Generation, Vod


def migrated_engine(data_dir: Path) -> Engine:
    data_dir.mkdir(parents=True, exist_ok=True)
    db.migrate(data_dir / "app.db")
    return db.make_engine(data_dir / "app.db")


def make_clip(session: Session, *, vod_id: str = "vod_test", clip_id: str = "clp_test", n: int = 0) -> Clip:
    """vod + generation + candidate + clip rows (vod reused if present)."""
    # No relationship() on the models, so flush parents before children.
    if session.get(Vod, vod_id) is None:
        session.add(Vod(id=vod_id, source_url="https://www.twitch.tv/videos/1", platform="twitch", state="ready"))
        session.flush()
    session.add(Generation(id=f"gen_{n}", vod_id=vod_id, mode="manual", request_key=f"key_{n}", request_hash="h"))
    session.add(Candidate(id=f"cand_{n}", vod_id=vod_id, origin="manual", start_ms=0, end_ms=10_000))
    session.flush()
    clip = Clip(id=clip_id, generation_id=f"gen_{n}", candidate_id=f"cand_{n}")
    session.add(clip)
    session.commit()
    return clip


def add_source_asset(session: Session, data_dir: Path, src_file: Path, *, vod_id: str = "vod_test",
                     asset_id: str = "asset_src") -> str:
    """Copy ``src_file`` into data/media/{vod}/source/ and register it. Returns its SHA-256."""
    rel = Path("media") / vod_id / "source" / f"{asset_id}.mp4"
    dest = data_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src_file, dest)
    sha = hashlib.sha256(dest.read_bytes()).hexdigest()
    session.add(Asset(id=asset_id, vod_id=vod_id, kind="source", relative_path=str(rel), sha256=sha,
                      size_bytes=dest.stat().st_size, offset_ms=0))
    session.commit()
    return sha
