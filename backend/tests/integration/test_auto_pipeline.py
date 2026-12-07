"""Auto mode through the API and the worker: T31 and T32.

docs/SPEC.md "Test plan":
  T31  Fan-out dispatched twice -> one clip per generation and candidate.
  T32  Generation outcomes -> correct completed / partial / empty / failed /
       cancelled (the state matrix itself is in tests/unit/test_generation_state.py).

The VOD is synthetic (tests/fakes.py ``synthetic_vod``): 180 s of quiet pink
noise with one loud burst at 8-18 s, and a chat burst at 112-127 s (shifted
back 15 s by the default chat lag). With default weights that gives two
moments: around the audio burst and around the chat burst. yt-dlp, chat and
ASR are faked; ffmpeg, signals, scoring, the renderer and the exporter are
real.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, generations, jobs, proc
from app.analysis import chat_filter, score
from app.analysis import select as sl
from app.analysis import signals as sig
from app.analyze_stage import AnalyzeStage
from app.jobs import NewJob, Outcome
from app.main import create_app
from app.media import ChatMessage
from app.models import Asset, Candidate, Clip, Generation, Job
from app.render_stage import RenderStage
from app.worker import JobContext, JobError, Worker
from tests.fakes import URL, FakeChat, FakeTranscriber, fake_stages, synthetic_vod
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

VOD_S = 180
CHAT = sorted([t * 1000 for t in range(0, VOD_S, 7)] + [112_000 + i * 100 for i in range(150)])
# Refined picks: the audio moment (0-17.5 s, lengthened to the 20 s default)
# and the chat moment (87.5-117.5 s, already 30 s). The fake transcript has
# no sentence ends or pauses, so no edge snaps to a boundary.
EXPECTED = [(0, 20_000), (87_500, 117_500)]


@pytest.fixture(scope="module")
def vod(tmp_path_factory):
    return synthetic_vod(tmp_path_factory.mktemp("auto_vod"), VOD_S, [(8, 10)])


def stages_for(vod, **kw):
    return fake_stages(vod, chat=FakeChat(CHAT), duration_s=VOD_S, **kw)


def auto(**over):
    b = {"source_url": URL, "permission_confirmed": True, "mode": "auto"}
    b.update(over)
    return b


def run_worker(data: Path, stages: dict, max_jobs: int = 40) -> int:
    n = 0
    with Worker(data, stages=stages, heartbeat_s=0.5) as w:
        while w.run_once():
            n += 1
            assert n < max_jobs, "pipeline did not settle"
    return n


def engine(data: Path):
    return db.make_engine(data / "app.db")


class Noop:
    """A stage that does nothing (keeps analysis-only tests from rendering)."""

    def run(self, ctx):
        return Outcome()


class FailRanks(RenderStage):
    """Render failure for the clips at the given selection ranks."""

    def __init__(self, ranks: set[int]):
        self.ranks = ranks

    def run(self, ctx):
        with ctx.session() as s:
            clip = s.get(Clip, ctx.job.clip_id)
            item = generations.selection_item(s.get(Generation, clip.generation_id), clip.id)
        if item["rank"] in self.ranks:
            raise JobError("render_failed", "injected render failure")
        return super().run(ctx)


# --- completed ------------------------------------------------------------

@pytest.fixture(scope="module")
def completed(vod, tmp_path_factory):
    data = tmp_path_factory.mktemp("auto_completed") / "data"
    with api_client(create_app(data)) as client:
        res = client.post("/generations", json=auto(), headers={"Idempotency-Key": "auto"})
        transcriber = FakeTranscriber()
        _, stages = stages_for(vod, transcriber=transcriber)
        run_worker(data, stages)
        yield {"client": client, "data": data, "res": res, "transcriber": transcriber}


def test_auto_request_accepted(completed):
    res = completed["res"]
    assert res.status_code == 202, res.text
    assert res.json()["created"] is True


def test_t32_completed(completed):
    client = completed["client"]
    gen_id = completed["res"].json()["generation_id"]
    gen = client.get(f"/generations/{gen_id}").json()
    assert gen["mode"] == "auto"
    assert gen["state"] == "completed", gen
    assert gen["stage"] == "done" and gen["finished_at"] is not None
    assert gen["counts"] == {"selected": 2, "ready": 2, "warning": 2, "failed": 0}
    assert gen["errors"] == []

    clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
    assert [c["rank"] for c in clips] == [1, 2]
    # The gallery shows each clip's current spec range (W5-E2), which packaging's
    # edge-silence trim (W4-T1) can move: clip 1's silent first 200 ms is cut.
    assert sorted((c["start_ms"], c["end_ms"]) for c in clips) == [(200, 20_000), EXPECTED[1]]
    for c in clips:
        # No profile: blurred safe fit, which is labelled; still a valid video.
        assert c["status"] == "needs_attention"
        assert {w["code"] for w in c["warnings"]} == {"layout_safe_fit"}
        assert c["hook_text"] is None
        assert c["export"]["status"] == "ready"
        assert client.get(c["export"]["url"]).status_code == 200


def test_auto_pipeline_shape(completed):
    """One analyze job, no transcribe job; ASR once on the candidate windows; candidates recorded."""
    data = completed["data"]
    gen_id = completed["res"].json()["generation_id"]
    assert completed["transcriber"].calls == [[(0, 177_500)]]
    with db.session(engine(data)) as s:
        stages = sorted(j.stage for j in s.exec(select(Job)).all())
        assert stages == ["analyze", "export", "export", "ingest", "package", "package", "render", "render"]
        assert all(j.status == "succeeded" for j in s.exec(select(Job)).all())
        cands = s.exec(select(Candidate)).all()
        assert len(cands) == 2 and {c.origin for c in cands} == {"detected"}
        assert all(c.rejection_reason is None and c.heuristic_score >= 1.0 for c in cands)
        gen = s.get(Generation, gen_id)
        sel = generations.selection(gen)
        assert sel["frozen"] is True
        assert sel["analysis"]["candidates"] == 2 and sel["analysis"]["chat"]["available"] is True
        assert [len(sel["words_asset_ids"])] == [1]
        assert len(s.exec(select(Asset).where(Asset.kind == "signals")).all()) == 1
        item = sel["clips"][0]
        assert {"rank", "clip_id", "candidate_id", "start_ms", "end_ms", "peak_ms", "score",
                "start_kind", "end_kind", "candidate_start_ms", "candidate_end_ms", "signoffs"} <= item.keys()
        # W4-X1: the outro rule's phrase list is recorded with the run.
        settings = sel["analysis"]["settings"]
        assert settings["signoff_phrases"] == list(sl.signoff_phrases_setting())
        assert settings["outro_min_signoffs"] == sl.OUTRO_MIN_SIGNOFFS
        # W4-X3: the near-duplicate overlap limit is recorded too.
        assert settings["max_overlap_ms"] == sl.max_overlap_setting() == sl.MAX_OVERLAP_MS
        # W4-X2: the chat filter is recorded too, with how many messages it dropped.
        assert settings["chat_filter"] == {"bots": sorted(chat_filter.DEFAULT_CHAT_BOTS), "drop_commands": True}
        assert sel["analysis"]["chat"]["messages"] == {"total": len(CHAT), "kept": len(CHAT), "bots": 0,
                                                       "commands": 0, "no_author": len(CHAT),
                                                       "senders_recorded": True}


# --- T31 ------------------------------------------------------------------

def test_t31_fan_out_dispatched_twice(vod, tmp_path):
    """Two analyze runs for one generation, both computed before either commits, then a third later."""
    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        gen_id = client.post("/generations", json=auto(), headers={"Idempotency-Key": "k"}).json()["generation_id"]
    _, stages = stages_for(vod, transcriber=FakeTranscriber())
    stage: AnalyzeStage = stages["analyze"]
    with Worker(data, stages=stages, heartbeat_s=0.5) as w:
        assert w.run_once()  # ingest; queues analyze
        eng = w.engine
        with db.session(eng) as s:
            jobs.enqueue(s, NewJob(stage="analyze", run_key=f"analyze:{gen_id}#dispatch2", generation_id=gen_id,
                                   vod_id=s.get(Generation, gen_id).vod_id))
            s.commit()
            first, second = jobs.claim(s), jobs.claim(s)
        assert first.stage == second.stage == "analyze" and first.id != second.id
        outcomes = []
        for j in (first, second):
            tmp = data / "tmp" / str(j.id)
            tmp.mkdir(parents=True)
            outcomes.append(stage.run(JobContext(job=j, data_dir=data, tmp_dir=tmp, cancel=threading.Event(),
                                                 engine=eng)))
        for j, o in zip((first, second), outcomes):
            with db.session(eng) as s:
                jobs.succeed(s, j.id, o)

        # A third dispatch through the worker, after the selection is frozen.
        with db.session(eng) as s:
            jobs.enqueue(s, NewJob(stage="analyze", run_key=f"analyze:{gen_id}#dispatch3", generation_id=gen_id))
            s.commit()
        stages["package"] = stages["render"] = stages["export"] = Noop()
        while w.run_once():
            pass

        with db.session(eng) as s:
            clips = s.exec(select(Clip).where(Clip.generation_id == gen_id)).all()
            assert len(clips) == 2
            assert len({c.candidate_id for c in clips}) == 2
            assert len(s.exec(select(Candidate)).all()) == 2
            package = s.exec(select(Job).where(Job.stage == "package")).all()
            assert sorted(j.clip_id for j in package) == sorted(c.id for c in clips)
            analyze = s.exec(select(Job).where(Job.stage == "analyze")).all()
            assert [j.status for j in analyze] == ["succeeded"] * 3
            sel = generations.selection(s.get(Generation, gen_id))
            assert sorted(i["clip_id"] for i in sel["clips"]) == sorted(c.id for c in clips)
            # Only the winning run's assets got rows.
            assert len(s.exec(select(Asset).where(Asset.kind == "signals")).all()) == 1
            assert len(s.exec(select(Asset).where(Asset.kind == "words")).all()) == 1
            assert sel["words_asset_ids"] == [s.exec(select(Asset.id).where(Asset.kind == "words")).one()]


# --- T32: partial / failed / empty / cancelled ---------------------------

def _run_auto(vod, data: Path, body: dict, **stage_kw) -> tuple[TestClient, str, dict]:
    client = api_client(create_app(data))
    client.__enter__()
    res = client.post("/generations", json=body, headers={"Idempotency-Key": "k"})
    assert res.status_code == 202, res.text
    gen_id = res.json()["generation_id"]
    _, stages = stages_for(vod, **stage_kw)
    return client, gen_id, stages


def test_t32_partial(vod, tmp_path):
    data = tmp_path / "data"
    client, gen_id, stages = _run_auto(vod, data, auto(), transcriber=FakeTranscriber(), render=FailRanks({2}))
    try:
        run_worker(data, stages)
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "partial", gen
        assert gen["counts"] == {"selected": 2, "ready": 1, "warning": 1, "failed": 1}
        clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
        assert [c["status"] for c in clips] == ["needs_attention", "failed"]
        assert clips[0]["export"]["status"] == "ready" and clips[1]["export"] is None
    finally:
        client.__exit__(None, None, None)


def test_t32_failed_when_no_clip_renders(vod, tmp_path):
    data = tmp_path / "data"
    client, gen_id, stages = _run_auto(vod, data, auto(), transcriber=FakeTranscriber(), render=FailRanks({1, 2}))
    try:
        run_worker(data, stages)
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "failed", gen
        assert gen["counts"] == {"selected": 2, "ready": 0, "warning": 0, "failed": 2}
    finally:
        client.__exit__(None, None, None)


def test_t32_empty_when_nothing_above_threshold(vod, tmp_path):
    data = tmp_path / "data"
    transcriber = FakeTranscriber()
    client, gen_id, stages = _run_auto(vod, data, auto(overrides={"threshold": 9.0}), transcriber=transcriber)
    try:
        run_worker(data, stages)
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "empty", gen
        assert gen["stage"] == "done" and gen["finished_at"] is not None
        assert gen["counts"] == {"selected": 0, "ready": 0, "warning": 0, "failed": 0}
        assert gen["errors"] == []
        assert client.get(f"/generations/{gen_id}/clips").json()["clips"] == []
        assert transcriber.calls == []  # no candidates, no ASR
        with db.session(engine(data)) as s:
            assert s.exec(select(Job).where(Job.stage == "package")).all() == []
            assert s.exec(select(Candidate)).all() == []
            sel = generations.selection(s.get(Generation, gen_id))
            assert sel["frozen"] is True and sel["clips"] == [] and sel["analysis"]["candidates"] == 0
    finally:
        client.__exit__(None, None, None)


def _failing_ffmpeg(argv, *, timeout_s=None):
    assert isinstance(argv, list)
    return proc.Completed(1, "", "Invalid data found when processing input")


def test_t32_failed_when_analysis_fails(vod, tmp_path):
    data = tmp_path / "data"
    client, gen_id, stages = _run_auto(vod, data, auto())
    stages["analyze"] = AnalyzeStage(FakeTranscriber(), run=_failing_ffmpeg)
    try:
        run_worker(data, stages)
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "failed", gen
        assert gen["stage"] == "done" and gen["finished_at"] is not None
        assert [(e["stage"], e["code"]) for e in gen["errors"]] == [("analyze", "signals_failed")]
        assert "could not decode" in gen["errors"][0]["message"]
        assert gen["counts"]["selected"] == 0
    finally:
        client.__exit__(None, None, None)


def test_t32_cancelled_before_analysis(vod, tmp_path):
    data = tmp_path / "data"
    transcriber = FakeTranscriber()
    client, gen_id, stages = _run_auto(vod, data, auto(), transcriber=transcriber)
    try:
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:
            assert w.run_once()  # ingest
            with db.session(w.engine) as s:
                g = s.get(Generation, gen_id)
                g.cancel_requested = True
                s.add(g)
                s.commit()
            while w.run_once():
                pass
            with db.session(w.engine) as s:
                analyze = s.exec(select(Job).where(Job.stage == "analyze")).one()
                assert analyze.status == "cancelled"
                assert s.exec(select(Clip)).all() == []
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "cancelled" and gen["stage"] == "done"
        assert transcriber.calls == []
    finally:
        client.__exit__(None, None, None)


class CancelDuringAsr(FakeTranscriber):
    """Sets the generation's cancel flag while ASR runs (after the start-of-run check)."""

    def __init__(self, data: Path, gen_id: str):
        super().__init__()
        self.data, self.gen_id = data, gen_id

    def transcribe(self, ctx, audio_path, windows, *, duration_ms):
        with db.session(ctx.engine) as s:
            g = s.get(Generation, self.gen_id)
            g.cancel_requested = True
            s.add(g)
            s.commit()
        return super().transcribe(ctx, audio_path, windows, duration_ms=duration_ms)


def test_t32_cancelled_during_analysis_fans_out_nothing(vod, tmp_path):
    data = tmp_path / "data"
    client, gen_id, stages = _run_auto(vod, data, auto())
    transcriber = CancelDuringAsr(data, gen_id)
    stages["analyze"] = AnalyzeStage(transcriber)
    try:
        run_worker(data, stages)
        assert len(transcriber.calls) == 1
        with db.session(engine(data)) as s:
            assert s.exec(select(Job).where(Job.stage == "analyze")).one().status == "cancelled"
            assert s.exec(select(Clip)).all() == [] and s.exec(select(Candidate)).all() == []
            assert s.exec(select(Job).where(Job.stage == "package")).all() == []
            assert s.exec(select(Asset).where(Asset.kind.in_(("signals", "words")))).all() == []
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "cancelled" and gen["stage"] == "done"
    finally:
        client.__exit__(None, None, None)


def test_t32_cancelling_a_pending_analyze_job_ends_the_generation(vod, tmp_path):
    data = tmp_path / "data"
    client, gen_id, stages = _run_auto(vod, data, auto())
    try:
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:
            assert w.run_once()  # ingest; analyze now pending
            with db.session(w.engine) as s:
                job = s.exec(select(Job).where(Job.stage == "analyze")).one()
                assert jobs.request_cancel(s, job.id) == "cancelled"
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "cancelled" and gen["finished_at"] is not None
    finally:
        client.__exit__(None, None, None)


def test_t32_interrupted_analysis_fails_then_retry_fans_out(vod, tmp_path):
    data = tmp_path / "data"
    client, gen_id, stages = _run_auto(vod, data, auto(), transcriber=FakeTranscriber())
    stages["package"] = Noop()
    try:
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:
            assert w.run_once()  # ingest
            with db.session(w.engine) as s:
                claimed = jobs.claim(s)  # the worker "dies" running analyze
                assert claimed.stage == "analyze"
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:  # startup marks it interrupted
            assert client.get(f"/generations/{gen_id}").json()["state"] == "failed"
            with db.session(w.engine) as s:
                assert s.get(Job, claimed.id).status == "interrupted"
                jobs.retry(s, claimed.id)
            while w.run_once():
                pass
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "running" and gen["finished_at"] is None  # clips queued (packaging stubbed)
        assert gen["counts"]["selected"] == 2
    finally:
        client.__exit__(None, None, None)


def test_changed_audio_is_never_transcribed_or_cached(vod, tmp_path):
    data = tmp_path / "data"
    transcriber = FakeTranscriber()
    client, gen_id, stages = _run_auto(vod, data, auto(), transcriber=transcriber)
    try:
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:
            assert w.run_once()  # ingest
            with db.session(w.engine) as s:
                audio = s.exec(select(Asset).where(Asset.kind == "audio")).one()
            path = data / audio.relative_path
            path.write_bytes(path.read_bytes()[:-1000])
            while w.run_once():
                pass
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "failed"
        assert [(e["stage"], e["code"]) for e in gen["errors"]] == [("analyze", "audio_missing")]
        assert transcriber.calls == []
        # Manual mode goes straight to ASR (no signals step): same check.
        manual = client.post("/generations", headers={"Idempotency-Key": "m"}, json={
            "source_url": URL, "permission_confirmed": True, "mode": "manual",
            "intervals": [{"start_ms": 0, "end_ms": 5_000}]}).json()
        run_worker(data, stages)
        gen = client.get(f"/generations/{manual['generation_id']}").json()
        assert gen["state"] == "failed"
        assert [(e["stage"], e["code"]) for e in gen["errors"]] == [("transcribe", "audio_missing")]
        assert transcriber.calls == []
        with db.session(engine(data)) as s:
            assert s.exec(select(Asset).where(Asset.kind == "words")).all() == []
    finally:
        client.__exit__(None, None, None)


def test_auto_rejects_intervals_and_manual_rejects_analysis_overrides(tmp_path):
    with api_client(create_app(tmp_path / "data")) as client:
        r = client.post("/generations", json=auto(intervals=[{"start_ms": 0, "end_ms": 5_000}]),
                        headers={"Idempotency-Key": "a"})
        assert r.status_code == 422 and r.json()["code"] == "intervals_not_allowed"
        r = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                              "intervals": [{"start_ms": 0, "end_ms": 5_000}],
                                              "overrides": {"threshold": 2.0}},
                        headers={"Idempotency-Key": "b"})
        assert r.status_code == 422 and r.json()["code"] == "overrides_auto_only"
        r = client.post("/generations", json=auto(overrides={"weights": {"audio": 1.0, "chat": 0.0},
                                                             "chat_lag_ms": 10_000, "threshold": 1.5}),
                        headers={"Idempotency-Key": "c"})
        assert r.status_code == 202, r.text
        with db.session(engine(tmp_path / "data")) as s:
            gen = s.get(Generation, r.json()["generation_id"])
            assert json.loads(gen.settings_json)["analysis"] == {
                "weights": {"audio": 1.0, "chat": 0.0}, "chat_lag_ms": 10_000, "threshold": 1.5}


# --- W4-X2: bots and commands do not make moments ---------------------------

BOT_BURST = [55_000 + i * 100 for i in range(150)]  # StreamElements alerts, 55-70 s
CMD_FLOOD = [150_000 + i * 100 for i in range(150)]  # "!gamble", 150-165 s


class AttributedChat:
    """Viewer chat as in CHAT, plus a bot burst and a command flood, all with senders."""

    def fetch(self, video_id, *, cancel):
        msgs = ([ChatMessage(t, "PogChamp", "viewer") for t in CHAT]
                + [ChatMessage(t, "thanks for the sub!", "StreamElements") for t in BOT_BURST]
                + [ChatMessage(t, "!gamble all", "viewer") for t in CMD_FLOOD])
        return sorted(msgs, key=lambda m: m.t_ms)


def test_w4x2_bot_and_command_bursts_make_no_clip(vod, tmp_path):
    # Without the filter, the bot burst is a moment of its own, and with the
    # command flood too the bursts swamp the real chat moment (~102.5 s).
    def chat_peaks(times):
        s = sig.compute_signals(VOD_S * 1000, audio_db=None, chat_times_ms=times)
        return [c.peak_ms for c in score.rank(s, {"audio": 1.0, "chat": 1.0})]

    unfiltered = sorted(CHAT + BOT_BURST + CMD_FLOOD)
    assert any(abs(p - 102_500) <= 15_000 for p in chat_peaks(CHAT))
    assert any(40_000 <= p <= 60_000 for p in chat_peaks(sorted(CHAT + BOT_BURST)))
    assert not any(abs(p - 102_500) <= 15_000 for p in chat_peaks(unfiltered))

    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        res = client.post("/generations", json=auto(), headers={"Idempotency-Key": "bots"})
        assert res.status_code == 202, res.text
        _, stages = fake_stages(vod, chat=AttributedChat(), duration_s=VOD_S, transcriber=FakeTranscriber())
        stages["package"] = Noop()
        run_worker(data, stages)
        with db.session(engine(data)) as s:
            sel = generations.selection(s.get(Generation, res.json()["generation_id"]))
    assert sorted((i["start_ms"], i["end_ms"]) for i in sel["clips"]) == EXPECTED  # same as viewer chat alone
    assert sel["analysis"]["chat"]["messages"] == {
        "total": len(unfiltered), "kept": len(CHAT), "bots": len(BOT_BURST), "commands": len(CMD_FLOOD),
        "no_author": 0, "senders_recorded": True}


# --- W4-X3: near-duplicate overlap limit ------------------------------------

@pytest.mark.parametrize("raw, want", [("", None), ("12.5", 12_500)])
def test_w4x3_overlap_setting_reaches_select_and_is_recorded(vod, tmp_path, monkeypatch, raw, want):
    monkeypatch.setenv(sl.MAX_OVERLAP_ENV, raw)
    seen = []
    real = sl.select

    def spy(*a, **kw):
        seen.append(kw.get("max_overlap_ms", "missing"))
        return real(*a, **kw)

    monkeypatch.setattr(sl, "select", spy)
    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        res = client.post("/generations", json=auto(), headers={"Idempotency-Key": "ov"})
        assert res.status_code == 202, res.text
        _, stages = stages_for(vod, transcriber=FakeTranscriber())
        stages["package"] = Noop()
        run_worker(data, stages)
        with db.session(engine(data)) as s:
            sel = generations.selection(s.get(Generation, res.json()["generation_id"]))
    assert seen == [want]
    assert sel["analysis"]["settings"]["max_overlap_ms"] == want


def test_w4x3_bad_overlap_setting_fails_before_any_work(vod, tmp_path, monkeypatch):
    monkeypatch.setenv(sl.MAX_OVERLAP_ENV, "-1")
    data = tmp_path / "data"
    transcriber = FakeTranscriber()
    client, gen_id, stages = _run_auto(vod, data, auto(), transcriber=transcriber)
    try:
        run_worker(data, stages)
        gen = client.get(f"/generations/{gen_id}").json()
        assert gen["state"] == "failed", gen
        assert [(e["stage"], e["code"]) for e in gen["errors"]] == [("analyze", "bad_setting")]
        assert sl.MAX_OVERLAP_ENV in gen["errors"][0]["message"]
        assert transcriber.calls == []
        with db.session(engine(data)) as s:
            assert s.exec(select(Asset).where(Asset.kind == "signals")).all() == []
    finally:
        client.__exit__(None, None, None)
