"""POST /clips/{id}/specs, GET /clips/{id}, POST /jobs/{id}/retry without the worker (W5-E1).

docs/SPEC.md "Test plan":
  T39  Edit with a stale base_revision -> 409; edits kept in the form (the
       server stores nothing, so the form's edits are the only copy and can
       be sent again on the new base).

Rendering through the worker (T40) is in test_spec_edit_render.py.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, edits, jobs
from app.main import create_app
from app.models import Asset, Clip, ClipSpecRow, Generation, Job, Render, Vod
from tests.dbutil import add_source_asset, make_clip
from tests.specs import make_spec

OLD_VIDEO = b"\x00\x00\x00\x18ftypmp42" + b"x" * 200


@pytest.fixture
def data_dir(tmp_path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    with api_client(create_app(data_dir)) as c:
        yield c


@pytest.fixture
def engine(client, data_dir):
    e = db.make_engine(data_dir / "app.db")
    yield e
    e.dispose()


def spec_dict(sha: str) -> dict:
    data = make_spec("safe-fit-blur", [(1_000, 4_000)]).model_dump(mode="json")
    data["source"]["sha256"] = sha
    return data


@pytest.fixture
def ready_clip(engine, data_dir, tmp_path) -> dict:
    """clp_test at revision 1 with a ready (hand-published) render, shown in its generation's gallery."""
    src = tmp_path / "src.mp4"
    src.write_bytes(b"source video bytes")
    with db.session(engine) as s:
        make_clip(s)
        sha = add_source_asset(s, data_dir, src)
        gen = s.get(Generation, "gen_0")
        gen.selection_json = json.dumps({"clips": [{"clip_id": "clp_test", "rank": 1, "start_ms": 1_000,
                                                     "end_ms": 4_000, "hook_text": None}]})
        s.add(gen)
        s.commit()
        data = spec_dict(sha)
        _, job_id = jobs.add_spec_revision(s, "clp_test", data)
        render = jobs.render_for_job(s, job_id)
        rel = f"media/vod_test/clips/clp_test/1/{render.id}/video.mp4"
        (data_dir / rel).parent.mkdir(parents=True)
        (data_dir / rel).write_bytes(OLD_VIDEO)
        s.add(Asset(id="ast_old", vod_id="vod_test", kind="render", relative_path=rel, sha256="c" * 64,
                    size_bytes=len(OLD_VIDEO)))
        s.flush()
        render.status, render.asset_id = "ready", "ast_old"
        job = s.get(Job, job_id)
        job.status = "succeeded"
        clip = s.get(Clip, "clp_test")
        clip.status, clip.ready_render_id = "ready", render.id
        s.add_all([render, job, clip])
        s.commit()
        return {"spec": data, "render_id": render.id, "job_id": job_id, "sha": sha}


def edited(base: dict) -> dict:
    d = json.loads(json.dumps(base))
    d["overlays"] = []
    d["segments"][0]["source_out_ms"] = 3_500  # a trim
    d["revision"] = 99  # ignored: the server assigns revisions
    return d


def save(client, base_revision, spec, clip_id="clp_test"):
    return client.post(f"/clips/{clip_id}/specs", json={"base_revision": base_revision, "spec": spec})


def assert_error(res, status: int, code: str) -> dict:
    assert res.status_code == status, res.text
    data = res.json()
    assert set(data) == {"code", "message", "retryable"}
    assert data["code"] == code, data
    return data


def rows(engine) -> tuple[int, int, int]:
    with db.session(engine) as s:
        return tuple(len(s.exec(select(m)).all()) for m in (ClipSpecRow, Render, Job))


def clip_row(engine) -> Clip:
    with db.session(engine) as s:
        return s.get(Clip, "clp_test")


# --- T39 ------------------------------------------------------------------


def test_t39_stale_base_revision_is_409_and_stores_nothing(client, engine, ready_clip):
    first = save(client, 1, edited(ready_clip["spec"]))
    assert first.status_code == 202, first.text
    assert first.json()["revision"] == 2
    before = rows(engine)

    # A second tab still editing revision 1.
    other = edited(ready_clip["spec"])
    other["segments"][0]["source_in_ms"] = 1_500
    err = assert_error(save(client, 1, other), 409, "stale_revision")
    assert "revision 2" in err["message"]
    assert rows(engine) == before
    assert clip_row(engine).current_revision == 2

    # The form still holds its edits: sent again on the new base, they save as-is.
    again = save(client, 2, other)
    assert again.status_code == 202, again.text
    stored = client.get("/clips/clp_test").json()["spec"]
    assert stored["revision"] == 3 and stored["segments"][0]["source_in_ms"] == 1_500


def test_base_revision_ahead_of_current_is_stale(client, engine, ready_clip):
    before = rows(engine)
    assert_error(save(client, 5, edited(ready_clip["spec"])), 409, "stale_revision")
    assert rows(engine) == before


def test_save_racing_another_save_is_409(client, engine, ready_clip, monkeypatch):
    """Another request commits between this one's checks and its write: the conditional UPDATE catches it."""
    check = edits._check_assets
    raced = []

    def racing_check(session, clip, spec):
        check(session, clip, spec)
        if not raced:
            raced.append(True)
            with db.session(engine) as other:
                edits.submit_spec(other, "clp_test", 1, edited(ready_clip["spec"]))

    monkeypatch.setattr(edits, "_check_assets", racing_check)
    assert_error(save(client, 1, edited(ready_clip["spec"])), 409, "stale_revision")
    assert clip_row(engine).current_revision == 2
    with db.session(engine) as s:
        assert [r.revision for r in s.exec(select(ClipSpecRow)).all()] == [1, 2]
        assert len(s.exec(select(Render)).all()) == 2


# --- a new revision -------------------------------------------------------


def test_new_revision_renders_and_old_video_stays_playable(client, engine, ready_clip):
    res = save(client, 1, edited(ready_clip["spec"]))
    assert res.status_code == 202, res.text
    out = res.json()
    assert set(out) == {"clip_id", "revision", "render_id", "job_id"}

    with db.session(engine) as s:
        job = s.get(Job, out["job_id"])
        assert (job.stage, job.status, job.clip_id, job.generation_id) == ("render", "pending", "clp_test", "gen_0")
        render = s.get(Render, out["render_id"])
        assert (render.spec_revision, render.kind, render.status, render.job_id) == (2, "final", "pending", job.id)
        clip = s.get(Clip, "clp_test")
        assert (clip.current_revision, clip.ready_render_id, clip.status) == (2, ready_clip["render_id"], "rendering")
        assert s.get(Generation, "gen_0").state == "running"

    old_url = f"/renders/{ready_clip['render_id']}/file"
    assert client.get(old_url).content == OLD_VIDEO
    assert client.get(old_url, headers={"Range": "bytes=0-3"}).status_code == 206

    view = client.get("/clips/clp_test").json()
    assert view["current_revision"] == 2 and view["status"] == "rendering"
    assert view["spec"]["revision"] == 2 and view["spec"]["segments"][0]["source_out_ms"] == 3_500
    assert view["ready_render"]["id"] == ready_clip["render_id"] and view["ready_render"]["url"] == old_url
    assert view["current_render"] == {**view["current_render"], "id": out["render_id"], "spec_revision": 2,
                                      "status": "pending", "url": None, "error": None}
    assert [r["revision"] for r in view["revisions"]] == [2, 1]
    assert [r["spec_revision"] for r in view["renders"]] == [2, 1]
    assert view["edit_error"] is None

    gallery = client.get("/generations/gen_0/clips").json()["clips"]
    assert gallery[0]["render"]["url"] == old_url and gallery[0]["revision"] == 2
    assert gallery[0]["error"] is None
    # The card's times follow the current revision's trim, as its hook text does.
    seg = ready_clip["spec"]["segments"][0]
    assert (gallery[0]["start_ms"], gallery[0]["end_ms"]) == (seg["source_in_ms"], 3_500)


def test_unfinished_renders_of_older_revisions_are_stopped(client, engine, ready_clip):
    r2 = save(client, 1, edited(ready_clip["spec"])).json()
    r3 = save(client, 2, edited(ready_clip["spec"])).json()
    with db.session(engine) as s:
        job2, render2 = s.get(Job, r2["job_id"]), s.get(Render, r2["render_id"])
        assert (job2.status, job2.error_code, render2.status) == ("cancelled", "superseded", "cancelled")
        assert jobs.claim(s).id == r3["job_id"]  # revision 3 is now rendering
    r4 = save(client, 3, edited(ready_clip["spec"])).json()
    with db.session(engine) as s:
        job3 = s.get(Job, r3["job_id"])
        assert (job3.status, job3.cancel_requested) == ("running", True)  # the worker stops it
        assert s.get(Job, r4["job_id"]).status == "pending"
        # The ready render of revision 1 is not touched.
        assert s.get(Render, ready_clip["render_id"]).status == "ready"
        assert s.get(Clip, "clp_test").ready_render_id == ready_clip["render_id"]


def test_replaced_running_render_is_not_retried_after_a_transient_failure(client, engine, ready_clip):
    r2 = save(client, 1, edited(ready_clip["spec"])).json()
    with db.session(engine) as s:
        assert jobs.claim(s).id == r2["job_id"]
    save(client, 2, edited(ready_clip["spec"]))
    with db.session(engine) as s:
        assert jobs.fail(s, r2["job_id"], "io", "temporary", transient=True, on_end=jobs.end_render) is None
        assert s.get(Render, r2["render_id"]).status == "failed"
        assert len(s.exec(select(Render).where(Render.spec_revision == 2)).all()) == 1


def test_retry_racing_a_save_is_409(client, engine, ready_clip, monkeypatch):
    """A save commits while the retry is being handled: no render of the old revision is queued.

    (The guard itself is structural: the revision check is the retry's first
    write, so there is no later gap to inject a save into.)
    """
    out = save(client, 1, edited(ready_clip["spec"])).json()
    fail_job(engine, out["job_id"])
    real = jobs.render_for_job
    raced = []

    def racing(session, job_id):
        row = real(session, job_id)
        if not raced:
            raced.append(True)
            with db.session(engine) as other:
                edits.submit_spec(other, "clp_test", 2, edited(ready_clip["spec"]))
        return row

    monkeypatch.setattr(jobs, "render_for_job", racing)
    before = rows(engine)
    assert_error(client.post(f"/jobs/{out['job_id']}/retry"), 409, "stale_revision")
    monkeypatch.undo()
    with db.session(engine) as s:
        assert len(s.exec(select(Render).where(Render.spec_revision == 2)).all()) == 1
    assert rows(engine)[0] == before[0] + 1  # only the racing save's revision 3


def test_revert_copies_an_old_spec_into_a_new_revision(client, engine, ready_clip):
    save(client, 1, edited(ready_clip["spec"]))
    with db.session(engine) as s:
        rev1 = json.loads(s.get(ClipSpecRow, ("clp_test", 1)).spec_json)
    res = save(client, 2, rev1)
    assert res.status_code == 202 and res.json()["revision"] == 3
    with db.session(engine) as s:
        a, c = s.get(ClipSpecRow, ("clp_test", 1)), s.get(ClipSpecRow, ("clp_test", 3))
        assert json.loads(c.spec_json) == {**json.loads(a.spec_json), "revision": 3}


def test_get_old_revision_spec_for_revert(client, engine, ready_clip):
    """W5-E2: the editor reads an old revision's spec, then saves a copy of it as a new revision."""
    save(client, 1, edited(ready_clip["spec"]))
    res = client.get("/clips/clp_test/specs/1")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["clip_id"] == "clp_test" and body["revision"] == 1
    with db.session(engine) as s:
        assert body["spec"] == json.loads(s.get(ClipSpecRow, ("clp_test", 1)).spec_json)
    assert client.get("/clips/clp_test/specs/2").json()["spec"]["segments"][0]["source_out_ms"] == 3_500

    again = save(client, 2, body["spec"])
    assert again.status_code == 202 and again.json()["revision"] == 3
    assert client.get("/clips/clp_test/specs/3").json()["spec"] == {**body["spec"], "revision": 3}


def test_get_revision_spec_errors(client, engine, ready_clip):
    assert_error(client.get("/clips/clp_test/specs/2"), 404, "not_found")
    assert_error(client.get("/clips/clp_nope/specs/1"), 404, "not_found")
    assert client.get("/clips/clp_test/specs/abc").status_code == 422


def test_trim_outside_the_files_video_frames_is_422(client, engine, ready_clip):
    """A section file's video starts 0-1.5 s after its offset; an edit may not reach before or past it."""
    with db.session(engine) as s:
        asset = s.get(Asset, "asset_src")
        asset.metadata_json = json.dumps({"video_start_ms": 900, "video_end_ms": 8_000})
        s.add(asset)
        s.commit()
    assert client.get("/clips/clp_test").json()["video_range"] == {"start_ms": 900, "end_ms": 8_000}

    before = rows(engine)
    early = edited(ready_clip["spec"])
    early["segments"][0]["source_in_ms"] = 500
    err = assert_error(save(client, 1, early), 422, "outside_video")
    assert "spec.segments" in err["message"] and "900" in err["message"]
    late = edited(ready_clip["spec"])
    late["segments"][0]["source_out_ms"] = 9_000
    assert_error(save(client, 1, late), 422, "outside_video")
    assert rows(engine) == before

    ok = edited(ready_clip["spec"])
    ok["segments"][0].update(source_in_ms=890, source_out_ms=8_010)  # within half a frame
    assert save(client, 1, ok).status_code == 202


def test_video_range_is_null_without_probe_metadata(client, engine, ready_clip):
    assert client.get("/clips/clp_test").json()["video_range"] is None


def test_clip_revisions_carry_a_summary(client, engine, ready_clip):
    """The editor's history lists each revision's preset, range and hook without fetching every spec."""
    base = ready_clip["spec"]
    save(client, 1, edited(base))
    revs = client.get("/clips/clp_test").json()["revisions"]
    assert [r["revision"] for r in revs] == [2, 1]
    seg = base["segments"][0]
    hook = next((o["text"] for o in base["overlays"] if o["kind"] == "hook"), None)
    assert revs[1]["summary"] == {"preset": base["preset"]["id"], "start_ms": seg["source_in_ms"],
                                  "end_ms": seg["source_out_ms"], "length_ms": seg["source_out_ms"] - seg["source_in_ms"],
                                  "hook_text": hook, "words": len(base["captions"]["words"])}
    assert revs[0]["summary"]["end_ms"] == 3_500
    assert revs[0]["summary"]["hook_text"] is None


# --- rejected requests ----------------------------------------------------


@pytest.mark.parametrize("mutate, where", [
    (lambda d: d["segments"][0].update(source_in_ms=-1), "spec.segments"),
    (lambda d: d["segments"][0].update(source_in_ms=5_000, source_out_ms=1_000), "spec.segments"),
    (lambda d: d["layers"][0]["source_crop"].update(x=0.9, w=0.5), "spec.layers"),
    (lambda d: d["layers"][0].update(filter="crop=1:1"), "spec.layers.0.filter"),
    (lambda d: d.update(schema_version=2), "spec.schema_version"),
    (lambda d: d.pop("segments"), "spec.segments"),
])
def test_invalid_spec_is_422_with_field_and_stores_nothing(client, engine, ready_clip, mutate, where):
    data = edited(ready_clip["spec"])
    mutate(data)
    before = rows(engine)
    err = assert_error(save(client, 1, data), 422, "invalid_spec")
    assert where in err["message"], err
    assert rows(engine) == before
    assert clip_row(engine).current_revision == 1


@pytest.mark.parametrize("payload", [
    {"base_revision": "1", "spec": {}},
    {"base_revision": True, "spec": {}},
    {"base_revision": 0, "spec": {}},
    {"spec": {}},
    {"base_revision": 1},
    {"base_revision": 1, "spec": [], },
    {"base_revision": 1, "spec": {}, "extra": 1},
])
def test_malformed_body_is_422(client, engine, ready_clip, payload):
    before = rows(engine)
    assert client.post("/clips/clp_test/specs", json=payload).status_code == 422
    assert rows(engine) == before


@pytest.mark.parametrize("mutate, code", [
    (lambda d, s: d.update(clip_id="clp_other"), "invalid_spec"),
    (lambda d, s: d["source"].update(asset_id="asset_nope"), "invalid_source"),
    (lambda d, s: d["source"].update(sha256="d" * 64), "invalid_source"),
    (lambda d, s: d["source"].update(vod_id="vod_other"), "invalid_source"),
    (lambda d, s: d.update(overlays=[{"id": "hook", "kind": "hook", "text": "hi", "start_ms": 0, "end_ms": 1000,
                                      "anchor_x": 0.5, "anchor_y": 0.07, "font_size_px": 58}]), "invalid_font"),
])
def test_spec_pointing_elsewhere_is_422(client, engine, ready_clip, mutate, code):
    data = edited(ready_clip["spec"])
    mutate(data, ready_clip)
    before = rows(engine)
    assert_error(save(client, 1, data), 422, code)
    assert rows(engine) == before


def test_source_of_another_vod_is_422(client, engine, ready_clip, data_dir, tmp_path):
    other = tmp_path / "other.mp4"
    other.write_bytes(b"another vod")
    with db.session(engine) as s:
        s.add(Vod(id="vod_b", source_url="https://www.twitch.tv/videos/2", platform="twitch", state="ready"))
        s.commit()
        sha = add_source_asset(s, data_dir, other, vod_id="vod_b", asset_id="asset_b")
    data = edited(ready_clip["spec"])
    data["source"].update(asset_id="asset_b", sha256=sha)
    assert_error(save(client, 1, data), 422, "invalid_source")


def test_unknown_clip_is_404_and_unpackaged_clip_is_409(client, engine, ready_clip):
    assert_error(save(client, 1, edited(ready_clip["spec"]), clip_id="clp_nope"), 404, "not_found")
    assert_error(client.get("/clips/clp_nope"), 404, "not_found")
    with db.session(engine) as s:
        make_clip(s, clip_id="clp_new", n=1)
    data = edited(ready_clip["spec"]) | {"clip_id": "clp_new"}
    assert_error(save(client, 1, data, clip_id="clp_new"), 409, "not_packaged")
    view = client.get("/clips/clp_new").json()
    assert (view["spec"], view["current_revision"], view["renders"], view["ready_render"]) == (None, None, [], None)


# --- retry ----------------------------------------------------------------


def fail_job(engine, job_id, code="render_failed", message="boom"):
    with db.session(engine) as s:
        assert jobs.claim(s).id == job_id
        jobs.fail(s, job_id, code, message, on_end=jobs.end_render)


def test_failed_edit_shows_error_beside_old_video_and_retry_queues_a_new_render(client, engine, ready_clip):
    out = save(client, 1, edited(ready_clip["spec"])).json()
    fail_job(engine, out["job_id"])

    clip = clip_row(engine)
    assert (clip.status, clip.ready_render_id, clip.current_revision) == ("ready", ready_clip["render_id"], 2)
    view = client.get("/clips/clp_test").json()
    assert view["edit_error"] == {"stage": "render", "code": "render_failed", "message": "boom"}
    assert view["current_render"]["status"] == "failed"
    assert view["current_render"]["error"]["job_id"] == out["job_id"]
    gallery = client.get("/generations/gen_0/clips").json()["clips"][0]
    assert gallery["error"]["message"] == "boom"
    assert gallery["render"]["id"] == ready_clip["render_id"] and gallery["status"] == "ready"

    res = client.post(f"/jobs/{out['job_id']}/retry")
    assert res.status_code == 202, res.text
    new_job = res.json()["job_id"]
    with db.session(engine) as s:
        new_render = jobs.render_for_job(s, new_job)
        assert (new_render.spec_revision, new_render.status) == (2, "pending")
        clip = s.get(Clip, "clp_test")
        assert (clip.status, clip.ready_render_id) == ("rendering", ready_clip["render_id"])
    assert client.get("/clips/clp_test").json()["edit_error"] is None

    assert_error(client.post(f"/jobs/{out['job_id']}/retry"), 409, "wrong_state")  # already retried
    assert_error(client.post(f"/jobs/{new_job}/retry"), 409, "wrong_state")  # pending, not failed


def test_retry_of_an_older_revision_or_other_stage_is_409(client, engine, ready_clip):
    out = save(client, 1, edited(ready_clip["spec"])).json()
    fail_job(engine, out["job_id"])
    save(client, 2, edited(ready_clip["spec"]))
    assert_error(client.post(f"/jobs/{out['job_id']}/retry"), 409, "stale_revision")
    with db.session(engine) as s:
        ingest = jobs.enqueue(s, jobs.NewJob(stage="ingest", run_key="ingest:x", vod_id="vod_test"))
        s.commit()
    assert_error(client.post(f"/jobs/{ingest}/retry"), 409, "retry_unsupported")
    assert_error(client.post("/jobs/999999/retry"), 404, "not_found")
    assert client.post("/jobs/abc/retry").status_code == 422
