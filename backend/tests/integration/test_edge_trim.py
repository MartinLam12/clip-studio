"""Edge silence trim with real ffmpeg and through the worker (W4-T1, test T38).

The "VOD" is 40 s of testsrc2 whose audio is a 440 Hz tone in [3, 13) s and
[20, 35) s and digital silence elsewhere.
"""

from __future__ import annotations

import json
import subprocess
import threading

import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, edgetrim, proc
from app.analysis.asr import AsrResult, AsrWord
from app.caption_words import Transcript
from app.main import create_app
from app.media import probe
from app.models import ClipSpecRow
from tests.fakes import URL, fake_stages
from tests.integration.conftest import HAVE_FFMPEG
from tests.integration.test_manual_pipeline import run_worker

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

VOD_S = 40
TONE = "between(t,3,13)+between(t,20,35)"
TOL = 40  # ms: AAC frames and the 20 ms analysis frames


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("edge_media")
    audio, video, silent = d / "audio_only.m4a", d / "vod.mp4", d / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi",
                    "-i", f"aevalsrc=exprs='0.5*sin(2*PI*440*t)*({TONE})':sample_rate=48000:duration={VOD_S}",
                    "-c:a", "aac", "-b:a", "96k", str(audio)], check=True, timeout=60)
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi",
                    "-i", f"testsrc2=size=640x360:rate=30:duration={VOD_S}", "-i", str(audio),
                    "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30",
                    "-c:a", "copy", "-shortest", str(video)], check=True, timeout=120)
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(video), "-an", "-c:v", "copy",
                    str(silent)], check=True, timeout=60)
    return {"audio": audio, "video": video, "silent": silent}


def _trim(path, start, end, offset=0, words=(), transcribed=None, **kw):
    if transcribed is None:
        transcribed = [(max(0, start - 60_000), end + 60_000)]
    return edgetrim.trim_clip(path, start_ms=start, end_ms=end, offset_ms=offset, words=words,
                              transcribed=transcribed, work=kw.pop("work"), **kw)


def test_t38_silent_edges_are_trimmed_by_at_most_one_second(media, tmp_path):
    t = _trim(media["video"], 1_000, 14_500, work=tmp_path)
    assert (t.code, t.head_ms, t.tail_ms) == ("trimmed", 1_000, 1_000)
    assert (t.start_ms, t.end_ms) == (2_000, 13_500)


def test_t38_trim_stops_before_the_sound(media, tmp_path):
    t = _trim(media["video"], 19_500, 35_800, work=tmp_path)
    assert abs(t.head_ms - 300) <= TOL and abs(t.tail_ms - 600) <= TOL
    assert t.start_ms <= 20_000 - edgetrim.GUARD_MS + TOL and t.end_ms >= 35_000 + edgetrim.GUARD_MS - TOL


def test_vod_times_go_through_the_section_offset(media, tmp_path):
    """The same file as a section starting at VOD 100 s."""
    t = _trim(media["video"], 101_000, 114_500, offset=100_000, work=tmp_path)
    assert (t.start_ms, t.end_ms) == (102_000, 113_500)
    # A clip starting before the file: the missing head counts as sound.
    t = _trim(media["video"], 99_800, 114_500, offset=100_000, work=tmp_path)
    assert t.head_ms == 0 and t.tail_ms == 1_000


def test_t38_words_in_the_silence_are_kept(media, tmp_path):
    words = [AsrWord(text="hi", start_ms=1_500, end_ms=1_700), AsrWord(text="bye", start_ms=14_100, end_ms=14_300)]
    t = _trim(media["video"], 1_000, 14_500, words=words, work=tmp_path)
    assert (t.head_ms, t.tail_ms) == (300, 0)


def test_no_audio_failure_switch_and_cancel(media, tmp_path):
    assert _trim(media["silent"], 1_000, 14_500, work=tmp_path).code == "no_audio"
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    failed = _trim(bad, 1_000, 14_500, work=tmp_path)
    assert (failed.code, failed.start_ms, failed.end_ms) == ("trim_failed", 1_000, 14_500)
    unknown = _trim(media["video"], 1_000, 14_500, work=tmp_path, transcribed=[])
    assert (unknown.code, unknown.head_ms, unknown.tail_ms) == ("no_transcript", 0, 0)
    off = _trim(media["video"], 1_000, 14_500, work=tmp_path, environ={"CLIPSTUDIO_EDGE_TRIM": "0"})
    assert (off.code, off.head_ms, off.tail_ms) == ("off", 0, 0)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(proc.Cancelled):
        _trim(media["video"], 1_000, 14_500, work=tmp_path, cancel=cancel)


class ScriptedWords:
    """Fixed words in VOD time, cut to each window."""

    def __init__(self, words: list[tuple[int, int]]):
        self.words = words

    def identity(self):
        return {"backend": "scripted-words"}

    def transcribe(self, ctx, audio_path, windows, *, duration_ms):
        results = []
        for a, b in windows:
            words = tuple(AsrWord(text=f"w{s}", start_ms=s - a, end_ms=e - a) for s, e in self.words if a <= s < b)
            results.append((a, b, AsrResult(words=words, backend="scripted", model="fixed")))
        return Transcript.from_windows(results)


INTERVALS = [{"start_ms": 1_000, "end_ms": 14_500, "hook_text": "Trimmed"}, {"start_ms": 19_500, "end_ms": 36_000}]


def _generate(media, tmp_path, transcriber):
    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        res = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                                "intervals": INTERVALS}, headers={"Idempotency-Key": "trim"})
        assert res.status_code == 202, res.text
        gen_id = res.json()["generation_id"]
        _, stages = fake_stages(media, transcriber=transcriber, duration_s=VOD_S)
        run_worker(data, stages)
        clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
        renders = [client.get(c["render"]["url"]).content for c in clips]
    with db.session(db.make_engine(data / "app.db")) as s:
        specs = {r.clip_id: json.loads(r.spec_json) for r in s.exec(select(ClipSpecRow)).all()}
    return clips, specs, renders


def test_t38_pipeline_without_asr_does_not_trim(media, tmp_path):
    clips, specs, _ = _generate(media, tmp_path, None)  # NoAsr: speech at the edges is unknown
    for c, iv in zip(clips, INTERVALS):
        assert c["status"] in ("ready", "needs_attention")
        seg = specs[c["id"]]["segments"][0]
        assert (seg["source_in_ms"], seg["source_out_ms"]) == (iv["start_ms"], iv["end_ms"])
        assert c["layout"]["edge_trim"]["code"] == "no_transcript"


def test_t38_pipeline_trims_the_spec_and_never_cuts_a_word(media, tmp_path):
    words = [(5_000, 5_400), (35_600, 35_900)]  # the second one is in the silence after the tone
    clips, specs, renders = _generate(media, tmp_path, ScriptedWords(words))
    first, second = clips
    assert first["status"] in ("ready", "needs_attention") and second["status"] in ("ready", "needs_attention")
    seg1 = specs[first["id"]]["segments"][0]
    assert (seg1["source_in_ms"], seg1["source_out_ms"]) == (2_000, 13_500)
    assert first["layout"]["edge_trim"] | {"reason": ""} == {"start_ms": 2_000, "end_ms": 13_500, "head_ms": 1_000,
                                                             "tail_ms": 1_000, "code": "trimmed", "reason": ""}
    assert specs[first["id"]]["overlays"][0]["end_ms"] == 11_500  # the hook follows the trimmed length
    cap = specs[first["id"]]["captions"]["words"]
    assert [(w["start_offset_ms"], w["end_offset_ms"]) for w in cap] == [(3_000, 3_400)]  # rebased on 2 s

    seg2 = specs[second["id"]]["segments"][0]
    assert abs(seg2["source_in_ms"] - 19_800) <= TOL
    assert seg2["source_out_ms"] == 36_000  # the word at 35.6-35.9 s is in silence, but it is speech
    assert second["layout"]["edge_trim"]["tail_ms"] == 0

    path = tmp_path / "first.mp4"
    path.write_bytes(renders[0])
    info = probe(path, count_frames=True)
    assert (info.width, info.height, info.video_frames) == (1080, 1920, 345)  # 11.5 s at 30 fps
