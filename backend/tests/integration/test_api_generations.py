"""POST/GET /generations without the worker, and file serving rules (docs/SPEC.md "API and routes").

The full pipeline (T20, T22) is in test_manual_pipeline.py; this checks
validation (nothing is created for a rejected request), idempotency (T20's
"second request returns the same generation"), and 404/409/410 on files.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db
from app.models import Asset, Candidate, Clip, Export, Generation, Job, Render, Vod
from app.main import create_app
from tests.dbutil import make_clip

URL = "https://www.twitch.tv/videos/123456789"
FIVE = [{"start_ms": 10_000 * i, "end_ms": 10_000 * i + 5_000} for i in range(1, 6)]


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


def body(**over) -> dict:
    b = {"source_url": URL, "permission_confirmed": True, "mode": "manual", "intervals": FIVE}
    b.update(over)
    return b


def post(client, b, key="k1"):
    headers = {} if key is None else {"Idempotency-Key": key}
    return client.post("/generations", json=b, headers=headers)


def assert_error(res, status: int, code: str | None = None) -> dict:
    assert res.status_code == status, res.text
    data = res.json()
    assert set(data) == {"code", "message", "retryable"}
    if code is not None:
        assert data["code"] == code, data
    return data


def counts(s) -> tuple[int, ...]:
    s.expire_all()
    return tuple(len(s.exec(select(m)).all()) for m in (Vod, Generation, Candidate, Clip, Job))


def test_t20_same_request_twice_returns_same_generation(client, session):
    first = post(client, body(intervals=[*FIVE[:4], {**FIVE[4], "hook_text": "Wait for it"}]))
    assert first.status_code == 202, first.text
    out = first.json()
    assert out["created"] is True and out["generation_id"].startswith("gen_") and out["vod_id"].startswith("vod_")
    before = counts(session)
    assert before == (1, 1, 5, 5, 1)  # one ingest job; transcription waits for the VOD

    again = post(client, body(intervals=[*FIVE[:4], {**FIVE[4], "hook_text": "Wait for it"}]))
    assert again.status_code == 202
    assert again.json() == {**out, "created": False}
    assert counts(session) == before

    gen = client.get(f"/generations/{out['generation_id']}").json()
    assert gen["state"] == "queued" and gen["stage"] == "ingest"
    assert gen["counts"] == {"selected": 5, "ready": 0, "warning": 0, "failed": 0}
    clips = client.get(f"/generations/{out['generation_id']}/clips").json()["clips"]
    assert [c["rank"] for c in clips] == [1, 2, 3, 4, 5]
    assert [c["status"] for c in clips] == ["queued"] * 5
    assert clips[4]["hook_text"] == "Wait for it" and clips[0]["hook_text"] is None


def test_same_key_different_payload_is_rejected(client, session):
    assert post(client, body()).status_code == 202
    before = counts(session)
    assert_error(post(client, body(intervals=FIVE[:3])), 409, "idempotency_conflict")
    assert counts(session) == before


def test_new_key_same_vod_reuses_vod_and_ingest(client, session):
    a = post(client, body(), key="a").json()
    b = post(client, body(source_url="https://twitch.tv/videos/123456789?t=1h"), key="b").json()
    assert a["vod_id"] == b["vod_id"] and a["generation_id"] != b["generation_id"]
    assert len(session.exec(select(Job).where(Job.stage == "ingest")).all()) == 1


def test_ready_vod_queues_transcription_at_once(client, session):
    first = post(client, body(), key="a").json()
    vod = session.get(Vod, first["vod_id"])
    vod.state, vod.duration_ms = "ready", 3_600_000
    session.add(vod)
    session.commit()
    second = post(client, body(), key="b").json()
    jobs = session.exec(select(Job).where(Job.stage == "transcribe")).all()
    assert [j.generation_id for j in jobs] == [second["generation_id"]]


def test_auto_generation_queues_analysis_once_vod_is_ready(client, session):
    first = post(client, body(mode="auto", intervals=None), key="a").json()
    assert session.exec(select(Job).where(Job.stage == "analyze")).all() == []  # VOD still importing
    gen = session.get(Generation, first["generation_id"])
    assert gen.mode == "auto" and gen.state == "queued"
    assert session.exec(select(Clip)).all() == [] and session.exec(select(Candidate)).all() == []
    vod = session.get(Vod, first["vod_id"])
    vod.state, vod.duration_ms = "ready", 3_600_000
    session.add(vod)
    session.commit()
    second = post(client, body(mode="auto", intervals=None), key="b").json()
    jobs = session.exec(select(Job).where(Job.stage == "analyze")).all()
    assert [(j.generation_id, j.run_key) for j in jobs] == [
        (second["generation_id"], f"analyze:{second['generation_id']}")]
    assert session.exec(select(Job).where(Job.stage == "transcribe")).all() == []


@pytest.mark.parametrize("b, code", [
    (body(permission_confirmed=False), "permission_required"),
    (body(mode="auto"), "intervals_not_allowed"),
    (body(mode="auto", intervals=None, overrides={"profile_id": "prf_nope"}), "unknown_profile"),
    (body(overrides={"threshold": 2.0}), "overrides_auto_only"),
    (body(intervals=[]), "intervals_required"),
    (body(intervals=None), "intervals_required"),
    (body(source_url=None), "source_required"),
    (body(source_url=None, import_path="/tmp/x.mp4"), "import_unavailable"),
    (body(source_url="https://user:pw@www.twitch.tv/videos/1"), "url_credentials"),
    (body(source_url="https://127.0.0.1/videos/1"), "url_ip_literal"),
    (body(source_url="https://www.youtube.com/watch?v=x"), "url_host"),
    (body(intervals=[{"start_ms": 5_000, "end_ms": 5_000}]), "invalid"),
    (body(intervals=[{"start_ms": 5_000, "end_ms": 1_000}]), "invalid"),
    (body(intervals=[{"start_ms": 0, "end_ms": 900}]), "invalid"),
    (body(intervals=[{"start_ms": 0, "end_ms": 90_017}]), "invalid"),
    (body(intervals=[{"start_ms": -1, "end_ms": 5_000}]), "invalid"),
    (body(intervals=[{"start_ms": 0.5, "end_ms": 5_000}]), "invalid"),
    (body(intervals=[{"start_ms": "0", "end_ms": 5_000}]), "invalid"),
    (body(intervals=[{"start_ms": 0, "end_ms": 5_000, "hook_text": "x" * 41}]), "invalid"),
    (body(intervals=[{"start_ms": 0, "end_ms": 5_000, "extra": 1}]), "invalid"),
    (body(intervals=[{"start_ms": 0, "end_ms": 5_000}] * 13), "invalid"),
    (body(permission_confirmed="true"), "invalid"),
    (body(surprise=1), "invalid"),
    (body(overrides={"profile_id": "prf_nope"}), "unknown_profile"),
])
def test_rejected_requests_create_nothing(client, session, b, code):
    assert_error(post(client, b), 422, code)
    assert counts(session) == (0, 0, 0, 0, 0)


def test_interval_length_limits_are_in_frames(client):
    assert post(client, body(intervals=[{"start_ms": 0, "end_ms": 984}]), key="a").status_code == 202  # 29.5 -> 30
    assert post(client, body(intervals=[{"start_ms": 0, "end_ms": 90_016}]), key="b").status_code == 202


def test_idempotency_key_required(client, session):
    assert_error(post(client, body(), key=None), 422, "idempotency_key")
    assert_error(post(client, body(), key=" "), 422, "idempotency_key")
    assert_error(post(client, body(), key="x" * 201), 422, "idempotency_key")
    assert counts(session) == (0, 0, 0, 0, 0)


def test_profile_rights_must_be_confirmed(client, session):
    prof = client.post("/profiles", json={"name": "Lacy"}).json()
    assert_error(post(client, body(overrides={"profile_id": prof["id"]})), 409, "rights_not_confirmed")
    assert counts(session) == (0, 0, 0, 0, 0)
    client.patch(f"/profiles/{prof['id']}", json={"rights_confirmed": True})
    res = post(client, body(overrides={"profile_id": prof["id"]}))
    assert res.status_code == 202
    session.expire_all()
    assert session.get(Vod, res.json()["vod_id"]).profile_id == prof["id"]
    gen = session.get(Generation, res.json()["generation_id"])
    assert json.loads(gen.settings_json)["profile_id"] == prof["id"]


def test_generation_shows_its_profile_for_the_setup_banner(client):
    plain = post(client, body(), key="k-plain").json()
    assert client.get(f"/generations/{plain['generation_id']}").json()["profile"] is None

    prof = client.post("/profiles", json={"name": "Lacy", "rights_confirmed": True}).json()
    res = post(client, body(source_url="https://www.twitch.tv/videos/987", overrides={"profile_id": prof["id"]}),
               key="k-prof").json()
    shown = client.get(f"/generations/{res['generation_id']}").json()["profile"]
    assert shown == {"id": prof["id"], "name": "Lacy", "confirmed": False}
    client.patch(f"/profiles/{prof['id']}", json={"confirmed": True})
    assert client.get(f"/generations/{res['generation_id']}").json()["profile"]["confirmed"] is True


def test_replay_is_not_revalidated(client):
    prof = client.post("/profiles", json={"name": "Lacy", "rights_confirmed": True}).json()
    first = post(client, body(overrides={"profile_id": prof["id"]})).json()
    client.patch(f"/profiles/{prof['id']}", json={"rights_confirmed": False})
    again = post(client, body(overrides={"profile_id": prof["id"]}))
    assert again.status_code == 202 and again.json() == {**first, "created": False}


def test_vod_ready_since_first_read_still_queues_transcription(client, session, data_dir, monkeypatch):
    """Ingest commits "ready" between ensure_vod's read and the generation insert."""
    import app.ingest_stage as ingest_stage

    vod = Vod(id="vod_race", source_url=URL, platform="twitch", state="ready", duration_ms=3_600_000)
    session.add(vod)
    session.commit()

    def stale_ensure_vod(s, vod_url):
        # What an earlier read saw: the VOD still importing.
        return SimpleNamespace(id="vod_race", state="importing", profile_id=None, analysis_revision=0), None

    monkeypatch.setattr(ingest_stage, "ensure_vod", stale_ensure_vod)
    out = post(client, body()).json()
    session.expire_all()
    jobs = session.exec(select(Job).where(Job.stage == "transcribe")).all()
    assert [j.generation_id for j in jobs] == [out["generation_id"]]


def test_unknown_ids(client):
    assert_error(client.get("/generations/gen_nope"), 404, "not_found")
    assert_error(client.get("/generations/gen_nope/clips"), 404, "not_found")
    assert_error(client.get("/renders/rnd_nope/file"), 404, "not_found")
    assert_error(client.get("/exports/exp_nope/file"), 404, "not_found")


def test_list_is_paginated_newest_first(client):
    ids = [post(client, body(), key=f"k{i}").json()["generation_id"] for i in range(3)]
    page = client.get("/generations", params={"limit": 2}).json()
    assert [g["id"] for g in page["generations"]] == ids[::-1][:2]
    assert page["next_offset"] == 2
    rest = client.get("/generations", params={"limit": 2, "offset": 2}).json()
    assert [g["id"] for g in rest["generations"]] == ids[:1] and rest["next_offset"] is None


def test_failed_ingest_fails_the_generation(client, session):
    out = post(client, body()).json()
    job = session.exec(select(Job).where(Job.stage == "ingest")).one()
    vod = session.get(Vod, out["vod_id"])
    job.status, job.error_code, job.error_message = "failed", "source_unavailable", "VOD is sub-only"
    vod.state = "failed"
    session.add(job)
    session.add(vod)
    session.commit()
    gen = client.get(f"/generations/{out['generation_id']}").json()
    assert gen["state"] == "failed" and gen["stage"] == "done"
    assert [(e["stage"], e["code"]) for e in gen["errors"]] == [("ingest", "source_unavailable")]


# --- files ----------------------------------------------------------------

def _render(session, data_dir: Path, status: str, *, write: bool = True) -> Render:
    clip = make_clip(session, vod_id="vod_f", clip_id="clp_f")
    from app.models import ClipSpecRow
    session.add(ClipSpecRow(clip_id=clip.id, revision=1, schema_version=1, spec_json="{}", content_hash="h"))
    rel = "media/vod_f/clips/clp_f/1/rnd_f/video.mp4"
    content = bytes(range(256)) * 4
    if write:
        (data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (data_dir / rel).write_bytes(content)
    session.add(Asset(id="ast_f", vod_id="vod_f", kind="render", relative_path=rel, sha256="0" * 64,
                      size_bytes=len(content)))
    session.flush()
    r = Render(id="rnd_f", clip_id=clip.id, spec_revision=1, status=status,
               asset_id="ast_f" if status == "ready" else None)
    session.add(r)
    session.commit()
    return r


def test_render_file_range(client, session, data_dir):
    _render(session, data_dir, "ready")
    full = client.get("/renders/rnd_f/file")
    assert full.status_code == 200 and len(full.content) == 1024
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["content-disposition"].startswith("inline")
    part = client.get("/renders/rnd_f/file", headers={"Range": "bytes=1000-"})
    assert part.status_code == 206 and part.content == full.content[1000:]
    assert part.headers["content-range"] == "bytes 1000-1023/1024"
    bad = client.get("/renders/rnd_f/file", headers={"Range": "bytes=5000-6000"})
    assert bad.status_code == 416


def test_render_not_ready_is_409(client, session, data_dir):
    _render(session, data_dir, "running")
    assert_error(client.get("/renders/rnd_f/file"), 409, "not_ready")


def test_render_file_missing_is_410(client, session, data_dir):
    _render(session, data_dir, "ready", write=False)
    assert_error(client.get("/renders/rnd_f/file"), 410, "file_missing")


def test_export_file_rules(client, session, data_dir):
    _render(session, data_dir, "ready")
    session.add(Export(id="exp_f", render_id="rnd_f", relative_dir="outbox/exp_f", status="running"))
    session.commit()
    assert_error(client.get("/exports/exp_f/file"), 409, "not_ready")
    exp = session.get(Export, "exp_f")
    exp.status = "ready"
    exp.manifest_json = json.dumps({"clip_id": "clp_f", "files": {"clip.mp4": {"size_bytes": 3}}})
    session.add(exp)
    session.commit()
    assert_error(client.get("/exports/exp_f/file"), 410, "file_missing")
    (data_dir / "outbox/exp_f").mkdir(parents=True)
    (data_dir / "outbox/exp_f/clip.mp4").write_bytes(b"abc")
    res = client.get("/exports/exp_f/file")
    assert res.status_code == 200 and res.content == b"abc"
    assert 'filename="clp_f.mp4"' in res.headers["content-disposition"]
    assert_error(client.get("/exports/exp_f/file", params={"file": "../../app.db"}), 422)
