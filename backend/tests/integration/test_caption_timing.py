"""W2-C1: word-timed captions from transcript words, checked on real renders (T17, T18).

T17 runs the whole caption path: fake ASR on a window (file-relative ms) ->
VOD time -> segment offsets -> ClipSpec -> ASS -> libass. The source is the
flash + beep fixture's black stretches, so any light pixel in the caption band
is text. T18 checks audio/video sync after cuts on the same fixture.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.analysis.asr import AsrWord, FakeAsr
from app.caption_words import Transcript, build_caption_words
from app.files import sha256_file
from app.fonts import SYSTEM_FONT
from app.renderer import render
from tests.integration.conftest import HAVE_FFMPEG
from tests.integration.test_captions_render import CAPTION_BAND, is_white, is_yellow
from tests.integration.test_renderer import assert_valid_output, decode, decode_audio, flash_frames
from tests.specs import make_spec

pytestmark = [
    pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed"),
    pytest.mark.skipif(not SYSTEM_FONT.is_file(), reason="macOS Arial Bold not installed"),
]

FPS = 30
FONT_SHA = sha256_file(SYSTEM_FONT) if SYSTEM_FONT.is_file() else "0" * 64
# Black in the flash fixture: [0, 2.5) s and [4, 6) s. The first segment is 1990 ms, not a
# whole number of frames, so the cut lands on frame round(59.7) = 60 and the second segment's
# words are timed from there (cumulative boundaries are quantized, SPEC "ClipSpec v1 > Rules").
SEGMENTS = [(510, 2_500), (4_000, 6_000)]  # 60 + 60 = 120 output frames
WINDOW = (510, 7_000)  # VOD ms; the fake ASR reports times relative to its start

# (text, VOD start, VOD end, joins previous). Lines split at a cut or a pause > 700 ms.
VOD_WORDS = [
    ("hey", 1_200, 1_500, False), ("you", 1_500, 2_000, False),
    ("502", 2_000, 2_300, False), (",000", 2_300, 2_600, True),  # one word; cut at 2.5 s
    ("gone", 3_000, 3_500, False),  # inside the cut: never shown
    ("back", 4_200, 4_500, False),
    ("again", 4_800, 5_100, False),  # 300 ms pause before it: same line, nothing lit in the pause
    ("end", 5_850, 6_400, False),  # 750 ms pause: new line; cut by the clip end at 6.0 s
]
LINES = [["HEY", "YOU", "502,000"], ["BACK", "AGAIN"], ["END"]]


def ceil_frames(ms: int) -> int:
    return -(-ms * FPS // 1000)


def word_frames_expected() -> dict[str, range]:
    """First principles: a word is lit on the output frames whose time lies in its clipped interval."""
    merged: list[list] = []
    for text, a, b, joins in VOD_WORDS:
        if joins:
            merged[-1][0] += text
            merged[-1][2] = b
        else:
            merged.append([text, a, b])
    starts, cum = [], 0
    for lo, hi in SEGMENTS:
        starts.append((cum * FPS * 2 + 1000) // 2000)  # nearest frame, half up
        cum += hi - lo
    out = {}
    for text, a, b in merged:
        for (lo, hi), f0 in zip(SEGMENTS, starts):
            ca, cb = max(a, lo), min(b, hi)
            if cb > ca:
                out[text.upper()] = range(f0 + ceil_frames(ca - lo), f0 + ceil_frames(cb - lo))
    return out


EXPECTED = word_frames_expected()
LIT = {n: word for word, r in EXPECTED.items() for n in r}
PAUSE = set(range(EXPECTED["BACK"].stop, EXPECTED["AGAIN"].start))  # line shown, nothing lit


@pytest.fixture(scope="module")
def t17(fixtures, tmp_path_factory):
    out, meta = fixtures
    start = WINDOW[0]
    asr = FakeAsr([AsrWord(text=t, start_ms=a - start, end_ms=b - start, joins_previous=j)
                   for t, a, b, j in VOD_WORDS])
    result = asr.transcribe(Path("window.wav"), duration_ms=WINDOW[1] - WINDOW[0])
    transcript = Transcript.from_windows([(WINDOW[0], WINDOW[1], result)])
    spec = make_spec("talking-head", SEGMENTS, duration_ms=15_000, font_sha256=FONT_SHA, caption_y=0.70)
    built = build_caption_words(spec.segments, transcript)
    assert built.warnings == ()
    spec = make_spec("talking-head", SEGMENTS, duration_ms=15_000, font_sha256=FONT_SHA, caption_y=0.70,
                     words=built.word_dicts())
    work = tmp_path_factory.mktemp("t17")
    rendered = render(spec, out / meta["flash_beep"]["file"], work, font_path=SYSTEM_FONT)
    return rendered, decode(rendered.video_path), built


def test_t17_expected_frames_are_what_the_test_thinks():
    # Guard the table the render is checked against.
    assert {k: (r.start, r.stop) for k, r in EXPECTED.items()} == {
        "HEY": (21, 30), "YOU": (30, 45), "502,000": (45, 60),
        "BACK": (66, 75), "AGAIN": (84, 93), "END": (116, 120),
    }
    assert PAUSE == set(range(75, 84))


def test_t17_words_reach_the_spec_in_segment_offsets(t17):
    _, _, built = t17
    assert [(w.segment_id, w.start_offset_ms, w.end_offset_ms, w.text) for w in built.words] == [
        ("seg_00", 690, 990, "hey"), ("seg_00", 990, 1_490, "you"), ("seg_00", 1_490, 1_990, "502,000"),
        ("seg_01", 200, 500, "back"), ("seg_01", 800, 1_100, "again"), ("seg_01", 1_850, 2_000, "end"),
    ]


def text_px(band) -> int:
    return int((is_white(band) | is_yellow(band)).sum())


def yellow_span(frame) -> tuple[float, int]:
    cols = np.where(is_yellow(frame[CAPTION_BAND]).any(axis=0))[0]
    return float(cols.mean()), int(cols.max() - cols.min())


def test_t17_sampled_frames_show_a_word_only_inside_its_interval(t17):
    rendered, frames, _ = t17
    assert_valid_output(rendered.video_path, 120)
    # Where each word sits when lit, measured at the middle of its interval.
    centre = {w: yellow_span(frames[(r.start + r.stop - 1) // 2])[0] for w, r in EXPECTED.items()}
    for line in LINES:  # words of a line sit left to right, well apart
        xs = [centre[w] for w in line]
        assert all(b - a > 40 for a, b in zip(xs, xs[1:])), (line, xs)
    for n in range(120):
        band = frames[n, CAPTION_BAND]
        assert (text_px(band) > 500) == (n in LIT or n in PAUSE), n
        lit = is_yellow(band).sum() > 300
        assert lit == (n in LIT), n
        if lit:  # and it is the word whose interval holds this frame
            assert abs(yellow_span(frames[n])[0] - centre[LIT[n]]) < 5, (n, LIT[n])


def test_t17_joined_tokens_light_as_one_word(t17):
    _, frames, _ = t17
    mid = {w: (r.start + r.stop - 1) // 2 for w, r in EXPECTED.items()}
    # The joined number is one lit word (~200 px). A split "502 ,000" would light only "502",
    # about as wide as "HEY" (~110 px).
    assert yellow_span(frames[mid["502,000"]])[1] > 1.5 * yellow_span(frames[mid["HEY"]])[1]


def onsets_s(path: Path, around: list[float]) -> list[float]:
    a = np.abs(decode_audio(path))
    out = []
    for t in around:
        lo = int((t - 0.4) * 48_000)
        seg = a[lo:int((t + 0.4) * 48_000)]
        loud = np.flatnonzero(seg > 0.25 * seg.max()) if seg.size and seg.max() > 0.05 else []
        assert len(loud), f"no beep near {t} s"
        out.append((lo + int(loud[0])) / 48_000)
    return out


def test_t18_flash_and_beep_stay_together_after_cuts(fixtures, tmp_path):
    # Three segments, each holding one flash + beep (3.0, 7.5, 12.0 s): outputs at 1.0, 2.0, 3.0 s.
    out, meta = fixtures
    spec = make_spec("stacked-facecam", [(2_000, 3_500), (7_000, 8_000), (11_500, 12_500)], duration_ms=15_000)
    result = render(spec, out / meta["flash_beep"]["file"], tmp_path)
    assert_valid_output(result.video_path, 105)
    assert flash_frames(result.video_path) == [30, 31, 32, 60, 61, 62, 90, 91, 92]
    for want, got in zip((1.0, 2.0, 3.0), onsets_s(result.video_path, [1.0, 2.0, 3.0])):
        assert abs(got - want) < 1 / FPS, (want, got)
