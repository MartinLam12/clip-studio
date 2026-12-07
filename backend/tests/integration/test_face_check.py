"""Face check with real ffmpeg frame sampling, the real detector, and the pipeline (W4-L1, T37)."""

from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tests.apiclient import api_client
from sqlmodel import select

from app import db, facecheck
from app.facecheck import Face, grab_frames, run_face_check, sample_times
from app.main import create_app
from app.media import probe
from app.models import Clip, ClipSpecRow
from tests.fakes import URL, ScriptedFaces, extract_audio, fake_stages
from tests.integration.conftest import HAVE_FFMPEG
from tests.integration.test_manual_pipeline import run_worker

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")

INTERVALS = [{"start_ms": 2_000, "end_ms": 8_000}, {"start_ms": 10_000, "end_ms": 14_000}]
STABLE = [[Face(0.44, 0.40, 0.12, 0.22, 0.9)], [Face(0.46, 0.41, 0.12, 0.22, 0.9)]]


@pytest.fixture(scope="module")
def facecam(fixtures):
    fx_dir, fx = fixtures
    return fx_dir / fx["facecam_layout"]["file"], fx["facecam_layout"]


@pytest.fixture(scope="module")
def vod_media(facecam, tmp_path_factory):
    video, _ = facecam
    return {"video": video, "audio": extract_audio(video, tmp_path_factory.mktemp("fc_media") / "audio.mp4")}


def rgb(png: bytes) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         input=png, capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(360, 640, 3)


def is_bars_grey(px) -> bool:
    # smptebars' first bar is 75 % grey (~191).
    return all(160 <= int(v) <= 220 for v in px) and max(px) - min(px) <= 20


def test_frames_are_sampled_at_vod_times_through_the_section_offset(facecam, tmp_path):
    """The fixture's facecam moves at 30 s; pretend the file is a section starting at VOD 100 s."""
    video, fx = facecam
    info = probe(video)
    frames = grab_frames(video, [110_000, 140_000], offset_ms=100_000, format_start_s=info.format_start_s,
                         work_dir=tmp_path)
    before, after = rgb(frames[0]), rgb(frames[1])
    s = facecheck.FRAME_WIDTH / 1920
    bx, by = int((fx["facecam_before"]["x"] + 20) * s), int((fx["facecam_before"]["y"] + 20) * s)
    ax, ay = int((fx["facecam_after"]["x"] + 20) * s), int((fx["facecam_after"]["y"] + 20) * s)
    assert is_bars_grey(before[by, bx]) and not is_bars_grey(before[ay, ax])
    assert is_bars_grey(after[ay, ax]) and not is_bars_grey(after[by, bx])


def test_run_face_check_sends_every_sampled_frame_to_the_detector(facecam, tmp_path):
    video, _ = facecam
    det = ScriptedFaces(STABLE)
    fc = run_face_check(det, video, start_ms=0, end_ms=20_000, offset_ms=0, format_start_s=probe(video).format_start_s,
                        src_w=1920, src_h=1080, work_dir=tmp_path)
    assert len(det.frames) == 10 and len(set(det.frames)) > 1
    assert fc.ok and list(fc.frame_times_ms) == sample_times(0, 20_000)
    assert fc.detector == {"backend": "scripted"}


def test_detector_error_is_safe_fit(facecam, tmp_path):
    class Broken(ScriptedFaces):
        def detect(self, png):
            raise RuntimeError("model crashed")

    video, _ = facecam
    fc = run_face_check(Broken(STABLE), video, start_ms=0, end_ms=6_000, offset_ms=0, format_start_s=0.0,
                        src_w=1920, src_h=1080, work_dir=tmp_path)
    assert (fc.ok, fc.code, fc.crop) == (False, "face_check_failed", None)
    assert "model crashed" in fc.reason


def _vision():
    try:
        return facecheck.VisionDetector()
    except facecheck.DetectorUnavailable as e:
        pytest.skip(str(e))


def test_real_detector_finds_no_face_in_the_facecam_fixture(facecam, tmp_path):
    """The fixture's "facecam" is colour bars: the real detector must not invent a face."""
    video, _ = facecam
    det = _vision()
    assert det.identity()["backend"] == "apple-vision"
    fc = run_face_check(det, video, start_ms=0, end_ms=60_000, offset_ms=0,
                        format_start_s=probe(video).format_start_s, src_w=1920, src_h=1080, work_dir=tmp_path)
    assert len(fc.frame_times_ms) == 30
    assert (fc.ok, fc.code, fc.crop) == (False, "face_too_few", None)
    assert all(f == () for f in fc.faces)


def _generate(vod_media, tmp_path, detector):
    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        res = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                                "intervals": INTERVALS}, headers={"Idempotency-Key": "fc"})
        assert res.status_code == 202, res.text
        gen_id = res.json()["generation_id"]
        _, stages = fake_stages(vod_media, face_detector=detector)
        run_worker(data, stages)
        clips = client.get(f"/generations/{gen_id}/clips").json()["clips"]
        if clips[0]["render"]:
            (data / "tmp").mkdir(exist_ok=True)
            (data / "tmp" / "first.mp4").write_bytes(client.get(clips[0]["render"]["url"]).content)
        with db.session(db.make_engine(data / "app.db")) as s:
            specs = {r.clip_id: json.loads(r.spec_json) for r in s.exec(select(ClipSpecRow)).all()}
            stored = {c.id: json.loads(c.layout_json) for c in s.exec(select(Clip)).all()}
        return data, clips, specs, stored


def test_pipeline_stable_face_without_profile_renders_talking_head(vod_media, tmp_path):
    det = ScriptedFaces(STABLE)
    data, clips, specs, stored = _generate(vod_media, tmp_path, det)
    assert len(det.frames) == 3 + 3  # 6 s and 4 s clips: 3 frames each (minimum)
    for c in clips:
        assert c["status"] in ("ready", "needs_attention"), c
        assert c["preset"] == "talking-head"
        assert "layout_safe_fit" not in {w["code"] for w in c["warnings"]}
        layout = c["layout"]
        assert layout == stored[c["id"]]
        assert layout["code"] == "face_check" and layout["profile_id"] is None
        fc = layout["face_check"]
        assert fc["frame_times_ms"] == sample_times(c["start_ms"], c["end_ms"])
        assert fc["hits"] == 3 and fc["frames"] == 3 and fc["detector"] == {"backend": "scripted"}
        spec = specs[c["id"]]
        assert [l["id"] for l in spec["layers"]] == ["head"]
        assert spec["layers"][0]["source_crop"] == fc["crop"] == layout["face_rect"]
        assert fc["crop"]["h"] == 1.0 and fc["crop"]["w"] == pytest.approx(0.3164, abs=1e-4)
    info = probe(data / "tmp" / "first.mp4", count_frames=True)
    assert (info.width, info.height, info.video_frames) == (1080, 1920, 180)


def test_pipeline_t37_flickering_face_without_profile_is_safe_fit(vod_media, tmp_path):
    det = ScriptedFaces([[Face(0.44, 0.40, 0.12, 0.22, 0.9)], []])  # found in every other frame
    _, clips, specs, stored = _generate(vod_media, tmp_path, det)
    for c in clips:
        assert c["preset"] == "safe-fit-blur"
        assert c["layout"]["code"] == "face_too_few" and c["layout"]["face_rect"] is None
        assert c["layout"]["face_check"]["crop"] is None
        warning = next(w for w in c["warnings"] if w["code"] == "layout_safe_fit")
        assert "sampled frames" in warning["message"]
        assert all(l["id"] != "head" for l in specs[c["id"]]["layers"])


def test_pipeline_without_detector_is_safe_fit_with_reason(vod_media, tmp_path):
    from app.pipeline import PackageStage, YtDlpSections

    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        gen_id = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                                   "intervals": INTERVALS[:1]},
                             headers={"Idempotency-Key": "nd"}).json()["generation_id"]
        yt, stages = fake_stages(vod_media)
        stages["package"] = PackageStage(fetcher=YtDlpSections(run=yt, disk_reserve_bytes=0), face_detector=None)
        run_worker(data, stages)
        (c,) = client.get(f"/generations/{gen_id}/clips").json()["clips"]
    assert c["preset"] == "safe-fit-blur" and c["layout"]["code"] == "no_detector"
    assert c["layout"]["face_check"]["frame_times_ms"] == sample_times(2_000, 8_000)


def _one_clip_with_default_detector(vod_media, tmp_path):
    """PackageStage built without ``face_detector``, so it loads the configured one."""
    from app.pipeline import PackageStage, YtDlpSections

    data = tmp_path / "data"
    with api_client(create_app(data)) as client:
        gen_id = client.post("/generations", json={"source_url": URL, "permission_confirmed": True, "mode": "manual",
                                                   "intervals": INTERVALS[:1]},
                             headers={"Idempotency-Key": "dd"}).json()["generation_id"]
        yt, stages = fake_stages(vod_media)
        stages["package"] = PackageStage(fetcher=YtDlpSections(run=yt, disk_reserve_bytes=0))
        run_worker(data, stages)
        (c,) = client.get(f"/generations/{gen_id}/clips").json()["clips"]
    return c


def test_pipeline_face_check_turned_off_by_env(vod_media, tmp_path, monkeypatch):
    monkeypatch.setenv(facecheck.ENV_SWITCH, "0")
    c = _one_clip_with_default_detector(vod_media, tmp_path)
    assert c["status"] in ("ready", "needs_attention") and c["preset"] == "safe-fit-blur"
    assert c["layout"]["code"] == "no_detector" and "turned off" in c["layout"]["reason"]


def test_pipeline_detector_that_cannot_start_is_safe_fit_not_a_failure(vod_media, tmp_path, monkeypatch):
    def broken():
        raise OSError("Vision framework mismatch")

    monkeypatch.setattr(facecheck, "default_detector", broken)
    c = _one_clip_with_default_detector(vod_media, tmp_path)
    assert c["status"] in ("ready", "needs_attention") and c["preset"] == "safe-fit-blur"
    assert c["layout"]["code"] == "no_detector" and "Vision framework mismatch" in c["layout"]["reason"]


def test_probe_failure_in_the_face_check_is_safe_fit(tmp_path):
    from types import SimpleNamespace

    from app.packager import PinnedSource
    from app.pipeline import PackageStage

    stage = PackageStage(fetcher=object(), face_detector=ScriptedFaces(STABLE))
    src = PinnedSource(vod_id="v", asset_id="a", sha256="0" * 64, offset_ms=0, duration_ms=10_000, width=1920,
                       height=1080)
    ctx = SimpleNamespace(tmp_dir=tmp_path, cancel=None)
    fc = stage._face_check(ctx, tmp_path / "missing.mp4", src, 0, 6_000)
    assert (fc.ok, fc.code, fc.crop) == (False, "face_check_failed", None)
    assert list(fc.frame_times_ms) == sample_times(0, 6_000)
