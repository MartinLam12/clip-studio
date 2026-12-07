"""Packager and manual-pipeline pure rules: same inputs give the same spec; windows; sections; state."""

from __future__ import annotations

import pytest

from app import media
from app.analysis.asr import AsrResult, AsrWord
from app.caption_words import Transcript
from app.generations import derive_state
from app.layout import decide_layout
from app.models import Clip, Generation, StreamerProfile, Vod
from app.packager import LAYOUT_WARNING, PinnedFont, PinnedSource, package
from app.pipeline import choose_video_format, merge_windows, section_range

SRC = PinnedSource(vod_id="vod_1", asset_id="ast_sec", sha256="a" * 64, offset_ms=95_000, duration_ms=40_000,
                   width=1920, height=1080)
FONT = PinnedFont("font_01", "b" * 64)
FACE = '{"x": 0.0, "y": 0.0, "w": 0.268, "h": 0.268}'
GAME = '{"x": 0.2865, "y": 0.0, "w": 0.427, "h": 1.0}'


def lacy(**over) -> StreamerProfile:
    kw = dict(id="prf_1", name="Lacy", face_rect=FACE, game_rect=GAME, source_width=1920, source_height=1080,
              default_preset="stacked-facecam", confirmed=True, credit="twitch.tv/lacy")
    kw.update(over)
    return StreamerProfile(**kw)


def transcript(words=((100_500, 101_000, "WAIT"), (101_000, 101_400, "what"))) -> Transcript:
    res = AsrResult(words=tuple(AsrWord(text=t, start_ms=a - 40_000, end_ms=b - 40_000) for a, b, t in words),
                    backend="fake", model="m")
    return Transcript.from_windows([(40_000, 160_000, res)])


def pkg(profile=None, hook="Wait for it", tr=None, **kw):
    decision = decide_layout(profile, SRC.width, SRC.height)
    return package(clip_id="clp_1", source=SRC, start_ms=100_000, end_ms=130_000, decision=decision,
                   transcript=tr if tr is not None else transcript(), font=FONT, hook_text=hook,
                   credit=profile.credit if profile else "", **kw)


def test_same_inputs_same_spec():
    a, b = pkg(lacy()), pkg(lacy())
    assert a.spec.model_dump_json() == b.spec.model_dump_json()
    assert a.warnings == b.warnings == ()


def test_stacked_from_profile():
    spec = pkg(lacy()).spec
    assert spec.preset.id == "stacked-facecam" and spec.revision == 1
    face, game = spec.layers
    assert face.source_crop.model_dump() == {"x": 0.0, "y": 0.0, "w": 0.268, "h": 0.268}
    assert game.source_crop.model_dump() == {"x": 0.2865, "y": 0.0, "w": 0.427, "h": 1.0}
    assert face.destination.h == pytest.approx(0.38) and game.destination.y == pytest.approx(0.38)
    assert face.fit == game.fit == "cover"
    assert spec.captions.style.anchor_y == 0.40 and spec.overlays[0].anchor_y == 0.07
    assert spec.source.offset_ms == 95_000 and spec.segments[0].source_in_ms == 100_000
    assert [(w.text, w.start_offset_ms, w.end_offset_ms) for w in spec.captions.words] == [
        ("WAIT", 500, 1_000), ("what", 1_000, 1_400)]
    assert spec.overlays[0].text == "Wait for it" and spec.overlays[0].end_ms == 30_000
    assert spec.meta.credit == "twitch.tv/lacy"


def test_talking_head_from_profile():
    spec = pkg(lacy(default_preset="talking-head", game_rect=None)).spec
    assert spec.preset.id == "talking-head"
    assert [l.id for l in spec.layers] == ["head"] and spec.layers[0].destination.h == 1
    assert spec.captions.style.anchor_y == 0.70 and spec.overlays[0].anchor_y == 0.10


@pytest.mark.parametrize("profile, code", [
    (None, "no_profile"),
    (lacy(confirmed=False), "profile_draft"),
    (lacy(source_width=1080, source_height=1920), "geometry_mismatch"),
])
def test_fallback_is_safe_fit_with_a_warning(profile, code):
    out = pkg(profile)
    assert out.spec.preset.id == "safe-fit-blur"
    assert [(l.fit, l.effect) for l in out.spec.layers] == [("cover", "blur"), ("contain", "none")]
    assert out.spec.captions.style.anchor_y == 0.70 and out.spec.overlays[0].anchor_y == 0.25
    (warning,) = out.warnings
    assert warning["code"] == LAYOUT_WARNING
    assert warning["message"] == "Safe fit layout: " + decide_layout(profile, 1920, 1080).reason


@pytest.mark.parametrize("hook", [None, "", "   "])
def test_no_hook_text_no_overlay(hook):
    assert pkg(lacy(), hook=hook).spec.overlays == []


def test_caption_warnings_become_clip_warnings():
    silent = Transcript.from_windows([(40_000, 160_000, AsrResult(words=(), backend="f", model="m"))])
    assert [w["code"] for w in pkg(lacy(), tr=silent).warnings] == ["no_speech"]
    failed = Transcript.from_windows([], failed=[(40_000, 160_000, "model crashed")])
    out = pkg(lacy(), tr=failed)
    assert out.spec.captions.words == []
    assert [(w["code"], w.get("detail")) for w in out.warnings] == [("asr_failed", "model crashed")]


def test_new_specs_have_the_highlight_on_unless_turned_off():
    assert pkg().spec.captions.style.highlight_words is True
    assert pkg(highlight_words=False).spec.captions.style.highlight_words is False


@pytest.mark.parametrize(("value", "on"), [(None, True), ("1", True), ("on", True), ("0", False), ("off", False),
                                           ("FALSE", False), ("no", False)])
def test_highlight_setting(value, on):
    from app.packager import highlight_setting

    assert highlight_setting({} if value is None else {"CLIPSTUDIO_CAPTION_HIGHLIGHT": value}) is on


def test_spec_outside_the_source_is_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        package(clip_id="clp_1", source=SRC, start_ms=90_000, end_ms=100_000,
                decision=decide_layout(None, 1920, 1080), transcript=transcript(), font=FONT)


def test_merge_windows():
    assert merge_windows([(100_000, 130_000)], 3_600_000) == [(40_000, 190_000)]
    assert merge_windows([(10_000, 20_000), (200_000, 230_000), (150_000, 160_000)], 250_000) == [
        (0, 80_000), (90_000, 250_000)]
    assert merge_windows([(5_000, 6_000), (5_000, 6_000)], None) == [(0, 66_000)]


def test_section_range_pads_in_whole_seconds():
    assert section_range(100_000, 130_000, 3_600_000) == (95_000, 135_000)
    assert section_range(2_400, 4_100, None) == (0, 10_000)
    assert section_range(3_595_500, 3_599_000, 3_600_400) == (3_590_000, 3_601_000)


def test_choose_video_format_prefers_1080p():
    info = media.VodInfo(video_id="1", duration_s=10, live_status="was_live", title="", formats=[
        {"format_id": "Audio_Only", "vcodec": "none", "acodec": "mp4a"},
        {"format_id": "720p60", "vcodec": "avc1", "height": 720, "fps": 60},
        {"format_id": "1080p60", "vcodec": "avc1", "height": 1080, "fps": 60, "tbr": 6000},
        {"format_id": "1080p30", "vcodec": "avc1", "height": 1080, "fps": 30},
        {"format_id": "1440p60", "vcodec": "avc1", "height": 1440, "fps": 60},
    ])
    assert choose_video_format(info)["format_id"] == "1080p60"
    with pytest.raises(media.MediaError):
        choose_video_format(media.VodInfo("1", 10, "was_live", "", [{"format_id": "Audio_Only", "vcodec": "none"}]))


def _state(statuses, vod_state="ready", gen_state="running", cancel=False, exports=False):
    gen = Generation(id="g", vod_id="v", mode="manual", request_key="k", request_hash="h", state=gen_state,
                     cancel_requested=cancel)
    vod = Vod(id="v", source_url="u", platform="twitch", state=vod_state)
    clips = [Clip(id=f"c{i}", generation_id="g", candidate_id=f"x{i}", status=s) for i, s in enumerate(statuses)]
    return derive_state(gen, vod, clips, exports_active=exports)


@pytest.mark.parametrize("statuses, kw, expected", [
    (["ready"] * 5, {}, "completed"),
    (["ready", "needs_attention"], {}, "completed"),
    (["ready"] * 4 + ["failed"], {}, "partial"),
    (["failed", "cancelled"], {}, "failed"),
    (["ready", "rendering"], {}, "running"),
    (["queued", "queued"], {"gen_state": "queued"}, "queued"),
    (["queued", "queued"], {"gen_state": "queued", "vod_state": "importing"}, "queued"),
    (["queued", "queued"], {"gen_state": "queued", "vod_state": "failed"}, "failed"),
    (["ready", "rendering"], {"cancel": True}, "cancelled"),
    # The gallery keeps polling until every ready clip's export settles.
    (["ready"] * 5, {"exports": True}, "running"),
    (["ready"] * 4 + ["failed"], {"exports": True}, "running"),
])
def test_generation_state(statuses, kw, expected):
    assert _state(statuses, **kw) == expected
