"""T33: a weight change re-scores without re-running ASR for unchanged windows.

docs/SPEC.md "Cache keys": chat lag, weights, threshold -> recompute fusion
and ranking, then ASR only for new windows; keep audio, chat and cached ASR
windows. Signals depend on the chat lag but not on weights or threshold.

The VOD is 20 minutes of synthetic audio (no video: packaging is stubbed
out). Audio bursts at 300 s and 900 s, chat bursts at 615 s and 915 s
(shifted back 15 s by the default lag), so:

* chat only     -> moments near 600 s and 900 s
* audio + chat  -> moments near 300 s, 600 s and 900 s

and the second ranking shares two of its three ASR windows with the first.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, generations
from app.analysis import chat_filter
from app.jobs import Outcome
from app.main import create_app
from app.models import Asset, Generation
from app.worker import Worker
from tests.fakes import URL, FakeChat, FakeTranscriber, fake_stages, synthetic_vod
from tests.integration.conftest import HAVE_FFMPEG

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

VOD_S = 1200
CHAT = sorted([t * 1000 for t in range(0, VOD_S, 7)]
              + [615_000 + i * 150 for i in range(80)] + [915_000 + i * 150 for i in range(80)])
W300, W600, W900 = (227_500, 377_500), (527_500, 677_500), (827_500, 977_500)


class Noop:
    def run(self, ctx):
        return Outcome()


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    media = synthetic_vod(tmp_path_factory.mktemp("cache_vod"), VOD_S, [(300, 12), (900, 12)], video=False)
    data = tmp_path_factory.mktemp("cache") / "data"
    transcriber = FakeTranscriber()
    _, stages = fake_stages(media, transcriber=transcriber, chat=FakeChat(CHAT), duration_s=VOD_S)
    stages["package"] = Noop()
    client = api_client(create_app(data))
    client.__enter__()
    eng = db.make_engine(data / "app.db")

    def generate(key: str, overrides: dict | None = None) -> dict:
        body = {"source_url": URL, "permission_confirmed": True, "mode": "auto"}
        if overrides is not None:
            body["overrides"] = overrides
        res = client.post("/generations", json=body, headers={"Idempotency-Key": key})
        assert res.status_code == 202, res.text
        calls_before = len(transcriber.calls)
        with Worker(data, stages=stages, heartbeat_s=0.5) as w:
            while w.run_once():
                pass
        with db.session(eng) as s:
            gen = s.get(Generation, res.json()["generation_id"])
            sel = generations.selection(gen)
            signals = s.exec(select(Asset).where(Asset.kind == "signals")).all()
            words = s.exec(select(Asset).where(Asset.kind == "words")).all()
        return {"sel": sel, "asr_calls": transcriber.calls[calls_before:], "signals": len(signals),
                "words": len(words), "state": gen.state}

    out = {"chat_only": generate("a", {"weights": {"audio": 0.0, "chat": 1.0}})}
    out["default"] = generate("b")
    out["default_again"] = generate("c", {"weights": {"audio": 1.0, "chat": 1.0}, "threshold": 1.0})
    out["lag_10s"] = generate("d", {"chat_lag_ms": 10_000})
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(chat_filter.CHAT_BOTS_ENV, "SomeBot")
        out["bots_changed"] = generate("e")
    yield out
    client.__exit__(None, None, None)
    eng.dispose()


def peaks(r: dict) -> list[int]:
    return sorted(round(i["peak_ms"] / 100_000) * 100 for i in r["sel"]["clips"])  # nearest 100 s


def test_t33_first_run_transcribes_its_windows(run):
    r = run["chat_only"]
    assert peaks(r) == [600, 900]
    assert r["asr_calls"] == [[W600, W900]]
    assert r["signals"] == 1 and r["words"] == 2


def test_t33_weight_change_rescores_and_only_transcribes_the_new_window(run):
    r, first = run["default"], run["chat_only"]
    assert peaks(r) == [300, 600, 900]  # re-scored: the audio moment appears
    assert r["asr_calls"] == [[W300]]  # 600 s and 900 s windows came from the cache
    assert r["signals"] == 1  # weights do not change the signals
    assert r["words"] == 3
    ids = r["sel"]["words_asset_ids"]
    assert len(ids) == 3 and set(first["sel"]["words_asset_ids"]) < set(ids)
    assert r["sel"]["analysis"]["asr_windows"] == [list(W300), list(W600), list(W900)]


def test_t33_same_settings_reuse_everything(run):
    r, b = run["default_again"], run["default"]
    assert r["asr_calls"] == []
    assert r["signals"] == 1 and r["words"] == 3
    strip = ("clip_id", "candidate_id")
    assert ([{k: v for k, v in i.items() if k not in strip} for i in r["sel"]["clips"]]
            == [{k: v for k, v in i.items() if k not in strip} for i in b["sel"]["clips"]])


def test_t33_chat_lag_change_recomputes_signals_and_only_new_windows(run):
    r = run["lag_10s"]
    assert r["signals"] == 2  # the chat lag is part of the signals key
    seen = {tuple(w) for res in ("chat_only", "default") for call in run[res]["asr_calls"] for w in call}
    for call in r["asr_calls"]:
        assert not seen & set(call), "a window already transcribed was sent to ASR again"
    assert r["state"] == "running"  # clips queued (packaging is stubbed out here)


def test_w4x2_chat_filter_is_part_of_the_signals_key(run):
    r, b = run["bots_changed"], run["default"]
    assert r["signals"] == 3  # a new bot list means new signals
    assert r["asr_calls"] == []  # the chat has no bot messages: same moments, cached windows
    assert peaks(r) == peaks(b)
    assert r["sel"]["analysis"]["settings"]["chat_filter"] == {"bots": ["somebot"], "drop_commands": True}
    assert b["sel"]["analysis"]["settings"]["chat_filter"] == chat_filter.settings_json(chat_filter.DEFAULT_CHAT_BOTS)
    # Counts come from the signals asset, also on a cache hit.
    n = len(CHAT)
    expected = {"total": n, "kept": n, "bots": 0, "commands": 0, "no_author": n, "senders_recorded": True}
    assert b["sel"]["analysis"]["chat"]["messages"] == expected
    assert run["default_again"]["sel"]["analysis"]["chat"]["messages"] == expected
