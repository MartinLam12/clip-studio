"""T40 through the worker with the real renderer and exporter (W5-E1).

docs/SPEC.md "Test plan":
  T40  Edit whose render fails -> old video still plays; failure shown;
       retry promotes only on success.
Week 5 gate: an edit rerenders only that clip; the old video stays playable
until the new one is ready.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, jobs
from app.export import ExportStage
from app.main import create_app
from app.media import probe
from app.models import Asset, Candidate, Clip, Export, Generation, Job, Render
from app.render_stage import RenderStage, sha256_file
from app.worker import JobError, Worker
from tests.dbutil import add_source_asset, make_clip
from tests.integration.conftest import HAVE_FFMPEG
from tests.specs import make_spec

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


class FlakyRender(RenderStage):
    """Fails every render of revision ``fail_revision`` while ``failing`` is set."""

    def __init__(self, fail_revision: int):
        self.fail_revision = fail_revision
        self.failing = True
        self.ran: list[tuple[str, int]] = []

    def run(self, ctx):
        with ctx.session() as s:
            render = jobs.render_for_job(s, ctx.job.id)
        self.ran.append((render.clip_id, render.spec_revision))
        if self.failing and render.spec_revision == self.fail_revision:
            raise JobError("render_failed", "injected render failure")
        return super().run(ctx)


def run_worker(data, render_stage, max_jobs=20) -> int:
    n = 0
    with Worker(data, stages={"render": render_stage, "export": ExportStage()}, heartbeat_s=0.5) as w:
        while w.run_once():
            n += 1
            assert n < max_jobs, "jobs did not settle"
    return n


def cards(client) -> dict[str, dict]:
    return {c["id"]: c for c in client.get("/generations/gen_0/clips").json()["clips"]}


def setup_two_clips(engine, data, video) -> dict:
    """Two clips of one generation at revision 1 (2 s each, safe fit), not rendered yet."""
    with db.session(engine) as s:
        make_clip(s)
        sha = add_source_asset(s, data, video)
        s.add(Candidate(id="cand_0b", vod_id="vod_test", origin="manual", start_ms=6_000, end_ms=8_000))
        s.flush()
        s.add(Clip(id="clp_other", generation_id="gen_0", candidate_id="cand_0b"))
        gen = s.get(Generation, "gen_0")
        gen.selection_json = json.dumps({"clips": [
            {"clip_id": "clp_test", "rank": 1, "start_ms": 2_000, "end_ms": 4_000, "hook_text": None},
            {"clip_id": "clp_other", "rank": 2, "start_ms": 6_000, "end_ms": 8_000, "hook_text": None}]})
        s.add(gen)
        s.commit()
        base = make_spec("safe-fit-blur", [(2_000, 4_000)], duration_ms=60_000).model_dump(mode="json")
        base["source"]["sha256"] = sha
        jobs.add_spec_revision(s, "clp_test", base)
        other = make_spec("safe-fit-blur", [(6_000, 8_000)], duration_ms=60_000).model_dump(mode="json")
        other["source"]["sha256"] = sha
        jobs.add_spec_revision(s, "clp_other", other | {"clip_id": "clp_other"})
    return base


def test_t40_failed_edit_keeps_old_video_and_retry_promotes_only_on_success(tmp_path, fixtures):
    fx_dir, fx = fixtures
    data = tmp_path / "data"
    stage = FlakyRender(fail_revision=2)
    with api_client(create_app(data)) as client:
        engine = db.make_engine(data / "app.db")
        base = setup_two_clips(engine, data, fx_dir / fx["facecam_layout"]["file"])
        run_worker(data, stage)

        before = cards(client)
        assert {c["status"] for c in before.values()} == {"ready"}
        assert client.get("/generations/gen_0").json()["state"] == "completed"
        old = before["clp_test"]["render"]
        other_render = before["clp_other"]["render"]["id"]
        old_bytes = client.get(old["url"]).content

        # Edit: trim to 2.0-3.5 s. Its render fails.
        edit = json.loads(json.dumps(base))
        edit["segments"][0]["source_out_ms"] = 3_500
        res = client.post("/clips/clp_test/specs", json={"base_revision": 1, "spec": edit})
        assert res.status_code == 202, res.text
        failed_job = res.json()["job_id"]
        stage.ran.clear()
        run_worker(data, stage)
        assert stage.ran == [("clp_test", 2)]  # only the edited clip rerenders

        # The old video still plays, and the failure is shown.
        view = client.get("/clips/clp_test").json()
        assert view["status"] == "ready" and view["current_revision"] == 2
        assert view["ready_render"]["id"] == old["id"] and view["ready_render"]["spec_revision"] == 1
        assert view["edit_error"]["message"] == "injected render failure"
        assert view["current_render"]["status"] == "failed"
        got = client.get(old["url"], headers={"Range": "bytes=0-99"})
        assert got.status_code == 206 and got.content == old_bytes[:100]
        card = cards(client)
        assert card["clp_test"]["render"]["id"] == old["id"] and card["clp_test"]["export"]["status"] == "ready"
        assert card["clp_test"]["error"]["message"] == "injected render failure"
        assert card["clp_other"]["render"]["id"] == other_render and card["clp_other"]["error"] is None

        # Retry, and it fails again: still the old video.
        res = client.post(f"/jobs/{failed_job}/retry")
        assert res.status_code == 202, res.text
        second_job = res.json()["job_id"]
        assert client.get("/clips/clp_test").json()["ready_render"]["id"] == old["id"]
        run_worker(data, stage)
        view = client.get("/clips/clp_test").json()
        assert view["ready_render"]["id"] == old["id"] and view["edit_error"] is not None
        assert client.get(old["url"]).content == old_bytes

        # Retry once more; this time the render succeeds and is promoted.
        stage.failing = False
        res = client.post(f"/jobs/{second_job}/retry")
        assert res.status_code == 202, res.text
        run_worker(data, stage)
        view = client.get("/clips/clp_test").json()
        new = view["ready_render"]
        assert new["id"] != old["id"] and new["spec_revision"] == 2
        assert view["status"] == "ready" and view["edit_error"] is None
        assert view["current_render"]["id"] == new["id"]
        assert [(r["spec_revision"], r["status"]) for r in view["renders"]] == [
            (2, "ready"), (2, "failed"), (2, "failed"), (1, "ready")]

        with db.session(engine) as s:
            asset = s.get(Asset, s.get(Render, new["id"]).asset_id)
            path = data / asset.relative_path
            assert sha256_file(path) == asset.sha256
            # The new render was exported on ready; the old export stays.
            exports = s.exec(select(Export).join(Render, Render.id == Export.render_id)
                             .where(Render.clip_id == "clp_test")).all()
            assert sorted(e.status for e in exports) == ["ready", "ready"]
            assert s.exec(select(Job).where(Job.status.in_(("pending", "running")))).all() == []
        assert round(probe(path).duration_s * 30) == 45  # the trim: 1.5 s at 30 fps
        assert client.get(new["url"]).status_code == 200
        assert client.get(old["url"]).status_code == 200  # prior renders are kept
        card = cards(client)["clp_test"]
        assert card["render"]["id"] == new["id"] and card["error"] is None and card["revision"] == 2
        assert client.get("/generations/gen_0").json()["state"] == "completed"
        engine.dispose()
