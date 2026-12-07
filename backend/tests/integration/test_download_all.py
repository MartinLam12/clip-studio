"""T41: Download all (docs/SPEC.md "API and routes", "Test plan").

The ZIP has only current ready renders plus a manifest of warnings and
omissions; entries are stored, not compressed; no job is created.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db
from app.main import create_app
from app.models import Asset, Candidate, Clip, ClipSpecRow, Generation, Job, Render, Vod

GEN = "gen_dl"
VOD = "vod_dl"


@pytest.fixture
def data_dir(tmp_path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    with api_client(create_app(data_dir)) as c:
        yield c


@pytest.fixture
def session(client, data_dir):
    engine = db.make_engine(data_dir / "app.db")
    with db.session(engine) as s:
        yield s
    engine.dispose()


def _spec(hook: str, start: int, end: int) -> str:
    return json.dumps({
        "preset": {"id": "safe-fit-blur", "version": 1},
        "segments": [{"source_in_ms": start, "source_out_ms": end}],
        "overlays": [{"kind": "hook", "text": hook}],
        "meta": {"title": f"T {hook}", "credit": "twitch.tv/someone", "hashtags": ["clip"], "description": ""},
    })


class World:
    def __init__(self, session, data_dir: Path) -> None:
        self.s, self.data_dir = session, data_dir
        session.add(Vod(id=VOD, source_url="https://www.twitch.tv/videos/1", platform="twitch", state="ready"))
        session.flush()
        session.add(Generation(id=GEN, vod_id=VOD, mode="manual", request_key="k", request_hash="h"))
        session.flush()
        self.items: list[dict] = []
        self.bodies: dict[str, bytes] = {}

    def clip(self, cid: str, status: str, *, warnings=(), revisions: int = 1) -> Clip:
        rank = len(self.items) + 1
        self.s.add(Candidate(id=f"cand_{cid}", vod_id=VOD, origin="manual", start_ms=rank * 10_000,
                             end_ms=rank * 10_000 + 5_000))
        self.s.flush()
        c = Clip(id=cid, generation_id=GEN, candidate_id=f"cand_{cid}", status=status,
                 current_revision=revisions, warnings_json=json.dumps(list(warnings)))
        self.s.add(c)
        self.s.flush()
        for rev in range(1, revisions + 1):
            self.s.add(ClipSpecRow(clip_id=cid, revision=rev, schema_version=1,
                                   spec_json=_spec(f"{cid} r{rev}", rank * 10_000 + rev, rank * 10_000 + 5_000),
                                   content_hash=f"h{rev}"))
        self.items.append({"clip_id": cid, "rank": rank, "start_ms": rank * 10_000, "end_ms": rank * 10_000 + 5_000})
        self.s.flush()
        return c

    def render(self, c: Clip, rev: int, status: str = "ready", *, write: bool = True, make_current: bool = True) -> str:
        rid = f"rnd_{c.id}_{rev}"
        rel = f"media/{VOD}/clips/{c.id}/{rev}/{rid}/video.mp4"
        body = f"{rid}-".encode() * 5000
        if write:
            (self.data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.data_dir / rel).write_bytes(body)
        self.bodies[rid] = body
        aid = f"ast_{rid}"
        self.s.add(Asset(id=aid, vod_id=VOD, kind="render", relative_path=rel,
                         sha256=hashlib.sha256(body).hexdigest(), size_bytes=len(body)))
        self.s.flush()
        self.s.flush()  # the clip row too, before the render's foreign key
        self.s.add(Render(id=rid, clip_id=c.id, spec_revision=rev, status=status,
                          asset_id=aid if status == "ready" else None))
        if make_current and status == "ready":
            c.ready_render_id = rid
            self.s.add(c)
        self.s.flush()
        return rid

    def commit(self) -> None:
        gen = self.s.get(Generation, GEN)
        gen.selection_json = json.dumps({"clips": self.items})
        self.s.add(gen)
        self.s.commit()


def _zip(res) -> zipfile.ZipFile:
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/zip"
    assert res.headers["content-disposition"] == f'attachment; filename="{GEN}.zip"'
    return zipfile.ZipFile(io.BytesIO(res.content))


def test_t41_zip_has_only_current_ready_renders_and_manifest(client, session, data_dir):
    w = World(session, data_dir)
    a = w.clip("clp_a", "ready")
    w.render(a, 1)
    b = w.clip("clp_b", "needs_attention", warnings=[{"code": "face_lost", "message": "Face left the frame"}])
    w.render(b, 1)
    # An edit: revision 1 ready and current, revision 2 still rendering.
    e = w.clip("clp_e", "rendering", revisions=2)
    old = w.render(e, 1)
    w.render(e, 2, "running")
    # A newer ready render exists that is not the clip's current one; and an older ready one.
    g = w.clip("clp_g", "ready", revisions=2)
    w.render(g, 1, make_current=False)
    cur_g = w.render(g, 2)
    f = w.clip("clp_f", "failed")
    w.render(f, 1, "failed")
    q = w.clip("clp_q", "queued", revisions=0)
    q.current_revision = None
    m = w.clip("clp_m", "ready")
    w.render(m, 1, write=False)  # file is gone
    # A failed edit keeps the prior ready render: still in the ZIP.
    x = w.clip("clp_x", "failed", revisions=2)
    w.render(x, 1)
    w.render(x, 2, "failed")
    # Asset row marked missing, though a file is there: not served.
    d = w.clip("clp_d", "ready")
    w.render(d, 1)
    session.get(Asset, "ast_rnd_clp_d_1").state = "missing"
    # File size differs from the asset row (a partial or replaced file).
    z = w.clip("clp_z", "ready")
    w.render(z, 1)
    (data_dir / session.get(Asset, "ast_rnd_clp_z_1").relative_path).write_bytes(b"short")
    # Says ready, but has no ready render.
    n = w.clip("clp_n", "needs_attention")
    w.commit()
    jobs_before = len(session.exec(select(Job)).all())

    zf = _zip(client.get(f"/generations/{GEN}/download-all"))
    names = zf.namelist()
    assert names == ["manifest.json", "01_clp_a.mp4", "02_clp_b.mp4", "03_clp_e.mp4", "04_clp_g.mp4",
                     "08_clp_x.mp4"]
    for info in zf.infolist():
        assert info.compress_type == zipfile.ZIP_STORED
    assert zf.testzip() is None
    assert zf.read("01_clp_a.mp4") == w.bodies["rnd_clp_a_1"]
    assert zf.read("03_clp_e.mp4") == w.bodies[old]
    assert zf.read("04_clp_g.mp4") == w.bodies[cur_g]

    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["generation_id"] == GEN and manifest["vod_id"] == VOD
    clips = {c["clip_id"]: c for c in manifest["clips"]}
    assert list(clips) == ["clp_a", "clp_b", "clp_e", "clp_g", "clp_x"]
    assert zf.read("08_clp_x.mp4") == w.bodies["rnd_clp_x_1"]
    assert clips["clp_x"]["status"] == "failed" and clips["clp_x"]["newer_revision"] == 2
    assert clips["clp_a"]["warnings"] == [] and clips["clp_a"]["hook_text"] == "clp_a r1"
    assert clips["clp_a"]["sha256"] == hashlib.sha256(w.bodies["rnd_clp_a_1"]).hexdigest()
    assert clips["clp_a"]["size_bytes"] == len(w.bodies["rnd_clp_a_1"])
    assert clips["clp_a"]["credit"] == "twitch.tv/someone"
    assert clips["clp_b"]["warnings"] == [{"code": "face_lost", "message": "Face left the frame"}]
    assert clips["clp_e"]["spec_revision"] == 1 and clips["clp_e"]["newer_revision"] == 2
    assert clips["clp_e"]["hook_text"] == "clp_e r1"  # the spec of the video in the ZIP, not the pending edit
    assert clips["clp_g"]["render_id"] == cur_g and "newer_revision" not in clips["clp_g"]
    omitted = {o["clip_id"]: o["reason"] for o in manifest["omitted"]}
    assert omitted == {"clp_f": "failed", "clp_q": "queued", "clp_m": "file_missing", "clp_d": "file_missing",
                       "clp_z": "file_missing", "clp_n": "no_ready_render"}
    assert all("warnings" in o and "error" in o for o in manifest["omitted"])

    session.expire_all()
    assert len(session.exec(select(Job)).all()) == jobs_before  # no job


def test_download_all_unknown_and_nothing_ready(client, session, data_dir):
    res = client.get("/generations/gen_nope/download-all")
    assert res.status_code == 404 and res.json()["code"] == "not_found"
    w = World(session, data_dir)
    w.clip("clp_q", "rendering")
    w.commit()
    res = client.get(f"/generations/{GEN}/download-all")
    assert res.status_code == 409 and res.json()["code"] == "nothing_ready"


def test_download_all_streams_in_chunks(client, session, data_dir, monkeypatch):
    """Large files come out in pieces, not one buffered body."""
    from app import download_all

    monkeypatch.setattr(download_all, "CHUNK", 4096)
    w = World(session, data_dir)
    a = w.clip("clp_a", "ready")
    w.render(a, 1)
    w.commit()
    with session.no_autoflush:
        p = download_all.plan(session, data_dir, session.get(Generation, GEN))
    chunks = list(download_all.stream(p))
    assert len(chunks) > 5 and max(len(c) for c in chunks) < 10_000
    zf = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert zf.read("01_clp_a.mp4") == w.bodies["rnd_clp_a_1"]
    assert all(e.handle.closed for e in p.entries)
