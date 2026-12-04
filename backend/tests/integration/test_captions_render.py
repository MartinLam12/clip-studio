"""W1-R2: captions and the hook line drawn by libass in real renders (T08, T09).

Uses the black stretches of the flash + beep fixture (white flashes only at
3.0, 7.5 and 12.0 s), so any light pixel is text, and the macOS system font
(Arial Bold) as the pinned font asset. Nothing is downloaded.
"""

import json

import numpy as np
import pytest
from sqlmodel import select

from app import db, jobs
from app.captions import ASS_FILENAME
from app.files import sha256_file
from app.fonts import SYSTEM_FONT, FontError, install_font
from app.models import Asset, Job, Render
from app.renderer import render
from app.worker import Worker
from tests.dbutil import add_source_asset, make_clip, migrated_engine
from tests.integration.conftest import HAVE_FFMPEG
from tests.integration.test_renderer import assert_valid_output, decode
from tests.specs import make_spec

pytestmark = [
    pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed"),
    pytest.mark.skipif(not SYSTEM_FONT.is_file(), reason="macOS Arial Bold not installed"),
]

FONT_SHA = sha256_file(SYSTEM_FONT) if SYSTEM_FONT.is_file() else "0" * 64
# Black in the flash fixture: [0, 2.5) s and [4, 6) s of source time.
SEGMENTS = [(0, 2_500), (4_000, 6_000)]  # 75 + 60 = 135 output frames
HOOK_BAND = slice(60, 300)  # hook at y = 0.07 * 1920 = 134, top-anchored
CAPTION_BAND = slice(1250, 1450)  # captions centred at y = 0.70 * 1920 = 1344
# Would be red, huge and on several lines if injected; the emoji draws as a missing-glyph box.
INJECT_HOOK = "{\\c&H0000FF&\\fs200}RED\\N{\n😀"


def word(text, start, end, seg="seg_00"):
    return {"segment_id": seg, "start_offset_ms": start, "end_offset_ms": end, "text": text}


WORDS = [
    word("wait", 200, 600), word("{\\c&H0000FF&}what", 600, 1_000), word("no", 1_000, 1_400),
    # 1200 ms into seg_01 is output frame 111 exactly (3700 ms), which ffmpeg reports as 3699 ms.
    word("way", 0, 1_200, "seg_01"), word("ok", 1_200, 1_600, "seg_01"),
]
# Output frames per word (first frame with t >= start, up to the first with t >= end; the
# second segment starts at output frame 75), and the next word of a line takes over.
WORD_FRAMES = {"wait": (6, 18), "what": (18, 30), "no": (30, 42), "way": (75, 111), "ok": (111, 123)}


@pytest.fixture(scope="module")
def captioned(fixtures, tmp_path_factory):
    out, meta = fixtures
    spec = make_spec("talking-head", SEGMENTS, duration_ms=15_000, hook=INJECT_HOOK, words=WORDS,
                     font_sha256=FONT_SHA, caption_y=0.70)
    work = tmp_path_factory.mktemp("captioned")
    result = render(spec, out / meta["flash_beep"]["file"], work, font_path=SYSTEM_FONT)
    frames = decode(result.video_path)
    return result, frames


def is_yellow(px):
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    return (r > 200) & (g > 180) & (b < 140)


def is_white(px):
    return (px[..., 0] > 200) & (px[..., 1] > 200) & (px[..., 2] > 200)


def is_red(px):
    return (px[..., 0] > 150) & (px[..., 1] < 90) & (px[..., 2] < 90)


def test_captioned_render_is_valid_and_keeps_its_script(captioned):
    result, _ = captioned
    assert_valid_output(result.video_path, 135)
    names = sorted(p.name for p in result.video_path.parent.iterdir())
    assert names == [ASS_FILENAME, "command.json", "video.mp4"]  # the font copy is gone
    argv = json.loads(result.command_path.read_text())["argv"]
    assert any("ass=filename=captions.ass:fontsdir=fonts" in a for a in argv)


def test_t08_hook_drawn_literally_on_one_line_in_white(captioned):
    _, frames = captioned
    for n in (0, 70, 134):
        band = frames[n, HOOK_BAND]
        assert is_white(band).sum() > 2_000, n  # the text is there
        assert not is_red(frames[n]).any(), n  # \c&H0000FF& was not applied
        rows = np.where(is_white(band).any(axis=1))[0]
        # One line at 58 px, not \fs200 and not broken by \N.
        assert rows.max() - rows.min() < 90, (n, rows.min(), rows.max())
        cols = np.where(is_white(band).any(axis=0))[0]
        # The whole literal text is wide; "RED" alone would be about 130 px.
        assert cols.max() - cols.min() > 500, n
        assert cols.min() > 0 and cols.max() < 1079, n  # inside the frame


def test_t08_caption_word_with_braces_is_drawn_literally(captioned):
    _, frames = captioned
    a, b = WORD_FRAMES["what"]
    band = frames[(a + b) // 2, CAPTION_BAND]
    assert not is_red(band).any()
    cols = np.where((is_white(band) | is_yellow(band)).any(axis=0))[0]
    assert cols.max() - cols.min() > 600  # "WAIT {\C&H0000FF&}WHAT NO" (or wrapped), not "WAIT WHAT NO"


def test_spoken_word_is_yellow_and_captions_only_inside_word_times(captioned):
    _, frames = captioned
    shown = {n for a, b in WORD_FRAMES.values() for n in range(a, b)}
    for n in range(135):
        band = frames[n, CAPTION_BAND]
        has_text = (is_white(band) | is_yellow(band)).sum() > 500
        assert has_text == (n in shown), n
        if n in shown:
            assert is_yellow(band).sum() > 300, n
    # The highlight moves left to right across the first line.
    def yellow_centre(n):
        return np.where(is_yellow(frames[n, CAPTION_BAND]))[1].mean()
    centres = [yellow_centre((a + b) // 2) for a, b in (WORD_FRAMES[w] for w in ("wait", "what", "no"))]
    assert centres == sorted(centres)


def test_highlight_moves_on_the_exact_frame(captioned):
    # "WAY OK": WAY is yellow up to frame 110, OK from frame 111 (a boundary ffmpeg rounds down).
    _, frames = captioned
    def yellow_centre(n):
        return np.where(is_yellow(frames[n, CAPTION_BAND]))[1].mean()
    assert yellow_centre(110) < 540 < yellow_centre(111)


def test_render_job_resolves_the_pinned_font_asset(tmp_path, fixtures):
    fx_dir, _ = fixtures
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        make_clip(s)
        sha = add_source_asset(s, data, fx_dir / "flash_beep.mp4")
        font = install_font(s, data, SYSTEM_FONT, asset_id="font_01")
        assert install_font(s, data, SYSTEM_FONT).id == "font_01"  # same bytes, same asset
        assert font.relative_path == "library/fonts/font_01.ttf" and font.vod_id is None
        spec = make_spec("stacked-facecam", [(0, 2_000)], duration_ms=15_000, hook="Hook {x}",
                         words=[word("hi", 0, 500)], font_sha256=FONT_SHA).model_dump(mode="json")
        spec["source"]["sha256"] = sha
        _, job_id = jobs.add_spec_revision(s, "clp_test", spec)
    with Worker(data) as w:
        assert w.run_once()
    with db.session(engine) as s:
        job = s.get(Job, job_id)
        assert job.status == "succeeded", job.error_message
        render_row = s.exec(select(Render).where(Render.job_id == job_id)).one()
        asset = s.get(Asset, render_row.asset_id)
    folder = (data / asset.relative_path).parent
    assert sorted(p.name for p in folder.iterdir()) == [ASS_FILENAME, "command.json", "manifest.json", "video.mp4"]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["font"] == {"asset_id": "font_01", "sha256": FONT_SHA}
    assert manifest["captions"] == {"file": ASS_FILENAME, "sha256": sha256_file(folder / ASS_FILENAME)}
    engine.dispose()


@pytest.mark.parametrize("problem, code", [("no_asset", "font_missing"), ("wrong_sha", "font_mismatch"),
                                           ("file_gone", "font_missing")])
def test_render_job_fails_without_its_pinned_font(tmp_path, fixtures, problem, code):
    fx_dir, _ = fixtures
    data = tmp_path / "data"
    engine = migrated_engine(data)
    with db.session(engine) as s:
        make_clip(s)
        sha = add_source_asset(s, data, fx_dir / "flash_beep.mp4")
        font_sha = FONT_SHA
        if problem != "no_asset":
            font = install_font(s, data, SYSTEM_FONT, asset_id="font_01")
            if problem == "wrong_sha":
                font_sha = "c" * 64
            else:
                (data / font.relative_path).unlink()
        spec = make_spec("talking-head", [(0, 2_000)], duration_ms=15_000, hook="Hook",
                         font_sha256=font_sha).model_dump(mode="json")
        spec["source"]["sha256"] = sha
        _, job_id = jobs.add_spec_revision(s, "clp_test", spec)
    with Worker(data) as w:
        assert w.run_once()
    with db.session(engine) as s:
        job = s.get(Job, job_id)
        assert (job.status, job.error_code) == ("failed", code)
    assert list((data / "media").rglob("video.mp4")) == []
    engine.dispose()


def test_install_font_never_overwrites_another_font(tmp_path):
    data = tmp_path / "data"
    engine = migrated_engine(data)
    other = tmp_path / "other.ttf"
    other.write_bytes(SYSTEM_FONT.read_bytes()[:-4] + b"\0\0\0\0")  # different bytes, still parses
    with db.session(engine) as s:
        first = install_font(s, data, SYSTEM_FONT, asset_id="font_01")
        before = sha256_file(data / first.relative_path)
        with pytest.raises(FontError, match="already exists"):
            install_font(s, data, other, asset_id="font_01")
        with pytest.raises(FontError, match="already installed as 'font_01'"):
            install_font(s, data, SYSTEM_FONT, asset_id="font_02")
    assert sha256_file(data / first.relative_path) == before
    assert sorted(p.name for p in (data / "library" / "fonts").iterdir()) == ["font_01.ttf"]
    engine.dispose()
