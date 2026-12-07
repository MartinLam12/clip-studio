"""W1-R2: the ASS compiler for captions and the hook line (T08, T09), no ffmpeg needed.

tests/integration/test_captions_render.py draws the same scripts with libass.
"""

import re
from fractions import Fraction
from pathlib import Path

import pytest

from app import captions
from app.captions import compile_ass, escape_text, frame_cs, needs_font
from app.fonts import SYSTEM_FONT, FontError, FontInfo, read_font_info
from pydantic import ValidationError

from app.media import MediaInfo
from app.schemas import ClipSpec
from app.renderer import ASS_FILTER, RenderError, build_command, build_filter_graph, render
from tests.specs import make_spec

FONT = FontInfo(family="Arial", weight=700)
APP = Path(__file__).resolve().parents[2] / "app"

NASTY = [
    "{\\c&H0000FF&}red",
    "a}b{c",
    "back\\slash \\N \\n \\h \\\\",
    "line1\nline2\rline3\u2028line4",
    "emoji 😀🔥 ünï 中文",
    "\\{\\fs200}",
    "tab\there\x00nul",
]


def word(text, start, end, seg="seg_00"):
    return {"segment_id": seg, "start_offset_ms": start, "end_offset_ms": end, "text": text}


def info(**kw) -> MediaInfo:
    base = dict(width=1920, height=1080, sar=Fraction(1), rotation=0, frame_rate=Fraction(60), video_codec="h264",
                audio_codec="aac", duration_s=10.0, format_start_s=0.0, video_start_s=0.0, video_end_s=10.0,
                video_frames=None)
    base.update(kw)
    return MediaInfo(**base)


def dialogues(ass: str) -> list[tuple[str, str, str, str]]:
    """(start, end, style, text) per Dialogue line."""
    out = []
    for line in ass.splitlines():
        if line.startswith("Dialogue:"):
            _, start, end, style, _, _, _, _, _, text = line[len("Dialogue: "):].split(",", 9)
            out.append((start, end, style, text))
    return out


def override_blocks(text: str) -> tuple[list[str], str]:
    """Split event text the way libass does: (override blocks, drawn text).

    ``\\{`` and ``\\}`` are literal braces; ``{`` opens a block up to the next ``}``.
    """
    blocks, drawn, i = [], [], 0
    while i < len(text):
        if text.startswith(("\\{", "\\}"), i):
            drawn.append(text[i + 1])
            i += 2
        elif text[i] == "{":
            j = text.index("}", i)
            blocks.append(text[i + 1:j])
            i = j + 1
        else:
            drawn.append(text[i])
            i += 1
    return blocks, "".join(drawn)


ALLOWED_BLOCK = re.compile(r"\\pos\(\d+,\d+\)(\\fs\d+)?|\\1c&H[0-9A-F]{6}&")


def literal(escaped_drawn: str) -> str:
    """What libass shows for drawn text: backslash + word joiner is a plain backslash."""
    return escaped_drawn.replace("\\\u2060", "\\")


# ---- T08: escaping -------------------------------------------------------------------------


@pytest.mark.parametrize("text", NASTY)
def test_t08_escaped_text_has_no_override_blocks_or_line_breaks(text):
    esc = escape_text(text)
    blocks, drawn = override_blocks(esc)
    assert blocks == []
    assert not re.search(r"[\r\n\u2028\u2029\x00]", esc)
    # Every backslash is followed by a word joiner or an escaped brace, so no \N, \h, \fs... survives.
    assert not re.search(r"\\(?![\u2060{}])", esc)
    expected = re.sub(r"[\r\n\u2028\u2029]", " ", text).replace("\t", " ").replace("\x00", " ")
    assert literal(drawn) == expected


@pytest.mark.parametrize("text", NASTY)
def test_t08_hook_and_caption_text_shown_literally_in_the_script(text):
    spec = make_spec("talking-head", [(0, 5_000)], hook=text[:40],
                     words=[word(text, 0, 1_000), word("next", 1_000, 2_000)])
    ass = compile_ass(spec, FONT)
    events = dialogues(ass)
    assert [e[2] for e in events] == ["Caption", "Caption", "Hook"]
    for _, _, style, body in events:
        blocks, drawn = override_blocks(body)
        assert all(ALLOWED_BLOCK.fullmatch(b) for b in blocks), blocks
        assert all(r"\fs" not in b or style == "Hook" for b in blocks)
    hook_drawn = override_blocks(events[2][3])[1]
    assert literal(hook_drawn) == escape_and_show(text[:40])
    cap_drawn = override_blocks(events[0][3])[1]
    assert literal(cap_drawn) == escape_and_show(text.upper()) + " NEXT"
    # The script has exactly the lines the compiler wrote: no injected Dialogue or Style line.
    assert sum(line.startswith("Dialogue:") for line in ass.splitlines()) == 3
    assert sum(line.startswith("Style:") for line in ass.splitlines()) == 2


def escape_and_show(text: str) -> str:
    return literal(override_blocks(escape_text(text))[1]).strip()


def test_t08_emoji_and_unicode_kept_in_the_script():
    spec = make_spec("talking-head", [(0, 5_000)], hook="🔥 Ünïcode 中文", words=[word("ça", 0, 500)])
    ass = compile_ass(spec, FONT)
    assert "🔥 Ünïcode 中文" in ass and "ÇA" in ass


def test_whitespace_only_text_draws_nothing():
    spec = make_spec("talking-head", [(0, 5_000)], hook="\n", words=[word("\r\n", 0, 500)])
    assert dialogues(compile_ass(spec, FONT)) == []


# ---- Captions: grouping, highlight, timing -------------------------------------------------


def test_words_upper_cased_grouped_and_one_highlighted_per_event():
    words = [word(w, 100 + 400 * i, 500 + 400 * i) for i, w in enumerate(["wait", "what", "was", "that", "no"])]
    spec = make_spec("talking-head", [(0, 5_000)], words=words)
    events = dialogues(compile_ass(spec, FONT))
    lines = [override_blocks(t)[1] for _, _, _, t in events]
    assert lines == ["WAIT WHAT WAS"] * 3 + ["THAT NO"] * 2
    hl = "\\1c&H4DE1FF&"
    for k, (_, _, _, text) in enumerate(events):
        highlighted = re.findall(r"\{\\1c&H4DE1FF&\}([^{]*)\{\\1c&HFFFFFF&\}", text)
        assert highlighted == [["WAIT", "WHAT", "WAS", "THAT", "NO"][k]]
        assert text.count(hl) == 1
        assert text.startswith("{\\pos(540,768)}")  # anchor 0.5, 0.40 of 1080x1920


def test_word_events_land_on_frame_boundaries():
    # 120-600 ms: first frame with t >= 120 ms is 4 (133.3 ms); last frame with t < 600 is 17.
    # Event times sit between frames: 3-4 (100-133 ms) and 17-18 (567-600 ms).
    # The line is then held unlit to 600 ms after its start: frame 4 + 18 = 22 (between 21 and 22: 0.71).
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("a", 120, 600)])
    [(start, end, _, lit), (h_start, h_end, _, held)] = dialogues(compile_ass(spec, FONT))
    assert (start, end) == ("0:00:00.11", "0:00:00.58")
    assert (h_start, h_end) == ("0:00:00.58", "0:00:00.71") and "\\1c" in lit and "\\1c" not in held
    assert (frame_cs(4), frame_cs(18), frame_cs(22)) == (11, 58, 71)
    [w] = captions.word_frames(spec)
    assert (w.first, w.end) == (4, 18)


def ffmpeg_ms(frame: int) -> int:
    """The time ffmpeg's ass filter gives libass for a 1/30 time base frame: truncated float ms."""
    return int(frame * (1 / 30) * 1000)


def test_frame_cs_is_between_the_times_ffmpeg_hands_libass():
    # libass shows an event when start <= now < end, with now = ffmpeg_ms(frame).
    assert frame_cs(0) == 0
    for f in range(1, 2701):
        cs = frame_cs(f)
        assert ffmpeg_ms(f - 1) < cs * 10 <= ffmpeg_ms(f), f
        # Margin both ways, so float rounding never moves a boundary.
        assert ffmpeg_ms(f) - cs * 10 >= 5 and cs * 10 - (f - 1) * 1000 / 30 >= 5, f


def test_boundary_frame_111_switches_on_time():
    # 3700 ms is exactly frame 111; ffmpeg reports that frame as 3699 ms.
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("aa", 3_300, 3_700), word("bb", 3_700, 4_000)])
    (_, end_a, _, _), (start_b, _, _, _) = dialogues(compile_ass(spec, FONT))
    assert end_a == start_b
    seconds = float(start_b.split(":")[2])
    assert ffmpeg_ms(110) < round(seconds * 1000) <= ffmpeg_ms(111)


def test_caption_offsets_rebased_per_segment_and_groups_never_span_a_cut():
    # Segment 1: 2.0 s (60 frames); segment 2 starts at output frame 60.
    spec = make_spec("talking-head", [(0, 2_000), (5_000, 8_000)],
                     words=[word("one", 1_500, 1_900, "seg_00"), word("two", 0, 400, "seg_01")])
    # ONE (frames 45-57) is held only to the cut at frame 60, not its full 600 ms; TWO is held to 60 + 18.
    events = dialogues(compile_ass(spec, FONT))
    assert [override_blocks(t)[1] for *_, t in events] == ["ONE", "ONE", "TWO", "TWO"]
    assert [(s, e) for s, e, *_ in events] == [("0:00:01.48", "0:00:01.88"), ("0:00:01.88", "0:00:01.98"),
                                               ("0:00:01.98", "0:00:02.38"), ("0:00:02.38", "0:00:02.58")]


def test_a_pause_starts_a_new_line():
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("a", 0, 300), word("b", 1_200, 1_500)],
                     highlight=False)
    assert [override_blocks(t)[1] for *_, t in dialogues(compile_ass(spec, FONT))] == ["A", "B"]


def test_word_lit_only_inside_its_interval_and_line_held_unlit_through_a_pause():
    # a: frames 0-9 (0-300 ms), pause 9-15, b: frames 15-24 (500-800 ms).
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("a", 0, 300), word("b", 500, 800)])
    events = dialogues(compile_ass(spec, FONT))
    assert [(s, e) for s, e, *_ in events] == [("0:00:00.00", "0:00:00.28"), ("0:00:00.28", "0:00:00.48"),
                                               ("0:00:00.48", "0:00:00.78")]
    lit = [re.findall(r"\{\\1c&H4DE1FF&\}([^{]*)\{", t) for *_, t in events]
    assert lit == [["A"], [], ["B"]]
    assert {override_blocks(t)[1] for *_, t in events} == {"A B"}


def test_a_line_never_spans_two_sentences():
    # From the W2-A2 clip: "...is up. Tweet is up." used to show "IS UP. TWEET".
    texts = ["tweet", "is", "up.", "tweet", "is", "up!", "what?\"", "3.5", "k", "ok"]
    words = [word(t, 100 + 300 * i, 380 + 300 * i) for i, t in enumerate(texts)]
    events = dialogues(compile_ass(make_spec("talking-head", [(0, 5_000)], words=words, highlight=False), FONT))
    assert [override_blocks(t)[1] for *_, t in events] == ["TWEET IS UP.", "TWEET IS UP!", 'WHAT?"', "3.5 K OK"]


@pytest.mark.parametrize(("text", "ends"), [("UP.", True), ("WHAT?!", True), ('SAID."', True), ("(OK.)", True),
                                            ("DONE…", True), ("\\{IS.\\}", True), ("3.5", False), ("HI,", False),
                                            ("WAIT", False)])
def test_ends_sentence(text, ends):
    assert captions.ends_sentence(text) is ends


def frames_of(spec) -> list[tuple[int, int, str]]:
    return [(e.start_frame, e.end_frame, override_blocks(e.text)[1]) for e in captions.caption_events(spec)]


@pytest.mark.parametrize("highlight", [True, False])
def test_short_line_is_held_600ms_into_the_gap(highlight):
    # "HI" is frames 3-6 (100-200 ms); held to 3 + 18 = 21. "THERE" starts at 1 s (frame 30).
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("hi.", 100, 200), word("there", 1_000, 1_100)],
                     highlight=highlight)
    lines = [(a, b, t) for a, b, t in frames_of(spec)]
    assert min(a for a, _, t in lines if t == "HI.") == 3 and max(b for _, b, t in lines if t == "HI.") == 21
    assert min(a for a, _, t in lines if t == "THERE") == 30 and max(b for _, b, t in lines if t == "THERE") == 48


@pytest.mark.parametrize("highlight", [True, False])
def test_hold_never_overlaps_the_next_line(highlight):
    # "OK." ends at frame 6; the next line starts at frame 12 (400 ms), before the 600 ms mark (frame 21).
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("ok.", 100, 200), word("go", 400, 900)],
                     highlight=highlight)
    lines = frames_of(spec)
    assert max(b for _, b, t in lines if t == "OK.") == 12
    starts = sorted(a for a, _, _ in lines)
    assert all(b <= a2 for (a, b, _), a2 in zip(sorted(lines), starts[1:]))  # no two events overlap


def test_long_line_is_not_extended():
    spec = make_spec("talking-head", [(0, 5_000)], words=[word("a", 0, 400), word("b", 400, 900)], highlight=False)
    assert frames_of(spec) == [(0, 27, "A B")]


def test_hold_stops_at_the_clip_end():
    spec = make_spec("talking-head", [(0, 1_000)], words=[word("end", 800, 900)], highlight=False)
    assert frames_of(spec) == [(24, 30, "END")]


def test_highlight_off_one_unlit_event_per_line():
    # Lines: "WAIT WHAT WAS" (0.1-1.3 s), then "THAT NO" after a pause (2.5-3.3 s), with a short gap inside.
    words = [word("wait", 100, 500), word("what", 500, 900), word("was", 1_000, 1_300),
             word("that", 2_500, 2_900), word("no", 2_900, 3_300)]
    on = dialogues(compile_ass(make_spec("talking-head", [(0, 5_000)], words=words, highlight=True), FONT))
    off = dialogues(compile_ass(make_spec("talking-head", [(0, 5_000)], words=words, highlight=False), FONT))
    assert [override_blocks(t)[1] for *_, t in off] == ["WAIT WHAT WAS", "THAT NO"]
    assert all("\\1c" not in t for *_, t in off)
    assert all(t.startswith("{\\pos(540,768)}") for *_, t in off)
    # Each line is on screen for exactly the frames it is on with the highlight.
    assert [(s, e) for s, e, *_ in off] == [(on[0][0], on[3][1]), (on[4][0], on[5][1])]


def test_specs_without_the_field_keep_the_highlight():
    words = [word("a", 0, 300), word("b", 300, 600)]
    assert make_spec("talking-head", [(0, 5_000)], words=words).captions.style.highlight_words is True
    assert compile_ass(make_spec("talking-head", [(0, 5_000)], words=words), FONT) == \
        compile_ass(make_spec("talking-head", [(0, 5_000)], words=words, highlight=True), FONT)


def test_words_shorter_than_a_frame_stay_in_their_line():
    # ASR gives 20-30 ms words like "I"; they must not vanish from the caption.
    spec = make_spec("talking-head", [(0, 5_000)],
                     words=[word("so", 0, 34), word("i", 34, 60), word("won", 60, 400)])
    events = dialogues(compile_ass(spec, FONT))
    assert {override_blocks(t)[1] for *_, t in events} == {"SO I WON"}
    highlighted = [m[0] for *_, t in events if (m := re.findall(r"\{\\1c&H4DE1FF&\}([^{]*)\{", t))]
    # "i" and "won" both start on frame 2: the later word takes the highlight, "I" stays in the line.
    assert highlighted == ["SO", "WON"]
    assert all(s < e for s, e, *_ in events)


def test_no_words_no_captions_and_no_text_needs_no_font():
    spec = make_spec("talking-head", [(0, 5_000)])
    assert not needs_font(spec)
    assert "ass=" not in build_filter_graph(spec, info())
    assert needs_font(make_spec("talking-head", [(0, 5_000)], hook="hi"))
    assert needs_font(make_spec("talking-head", [(0, 5_000)], words=[word("a", 0, 300)]))


def test_hook_covers_the_whole_clip_top_centred():
    spec = make_spec("stacked-facecam", [(0, 2_000), (3_000, 5_005)], hook="Hook")
    [(start, end, style, text)] = dialogues(compile_ass(spec, FONT))
    frames = spec.timeline()[-1].end_frame
    assert (start, end, style) == ("0:00:00.00", f"0:00:0{frame_cs(frames) // 100}.{frame_cs(frames) % 100:02d}",
                                   "Hook")
    assert text == "{\\pos(540,134)\\fs58}Hook"


def test_styles_follow_the_spec():
    spec = make_spec("talking-head", [(0, 5_000)], hook="x")
    ass = compile_ass(spec, FontInfo(family="Some Font", weight=400))
    styles = {line.split(",")[0]: line.split(",") for line in ass.splitlines() if line.startswith("Style:")}
    cap, hook = styles["Style: Caption"], styles["Style: Hook"]
    assert cap[1:4] == ["Some Font", "64", "&H00FFFFFF"] and cap[7] == "0"  # regular font, no faux bold
    assert cap[16] == "4"  # outline px
    assert hook[7] == "-1"  # hook is always bold
    bold = compile_ass(spec, FONT)
    assert [line.split(",")[7] for line in bold.splitlines() if line.startswith("Style:")] == ["-1", "-1"]
    assert hook[15] == "3"  # opaque box behind the hook
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass


def test_same_spec_same_script():
    spec = make_spec("talking-head", [(0, 5_000)], hook="x", words=[word("a", 0, 300)])
    assert compile_ass(spec, FONT) == compile_ass(spec, FONT)


# ---- T09: no path or filter text from a spec reaches ffmpeg; never a shell -----------------


@pytest.mark.parametrize("path, value", [
    (("source", "asset_id"), "../../etc/passwd"),
    (("source", "asset_id"), "/tmp/x"),
    (("captions", "style", "font_asset_id"), "../fonts/evil"),
    (("captions", "style", "font_asset_id"), "a:fontsdir=/"),
    (("captions", "style", "color"), "#FFF'};"),
])
def test_t09_unsafe_ids_and_values_rejected(spec, path, value):
    target = spec
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        ClipSpec.model_validate(spec)


@pytest.mark.parametrize("where, key", [
    (("captions", "style"), "fontsdir"), (("captions", "style"), "font_path"), ((), "filter"),
    (("overlays", 0), "filter"), (("source",), "path"),
])
def test_t09_unknown_path_or_filter_fields_rejected(spec, where, key):
    target = spec
    for k in where:
        target = target[k]
    target[key] = "/etc/passwd"
    with pytest.raises(ValidationError):
        ClipSpec.model_validate(spec)


def test_t09_text_never_reaches_the_filter_graph():
    hook = "x:fontsdir=/etc',[0:v]drawtext"
    spec = make_spec("talking-head", [(0, 5_000)], hook=hook, words=[word("[v];movie=/etc/passwd", 0, 500)])
    graph = build_filter_graph(spec, info())
    assert graph.count("ass=") == 1 and ASS_FILTER in graph
    assert ASS_FILTER == "ass=filename=captions.ass:fontsdir=fonts"
    argv = build_command(spec, Path("/src/in.mp4"), Path("/out/video.partial.mp4"), info())
    joined = "\n".join(argv)
    for bad in ("drawtext", "/etc", "movie=", "passwd"):
        assert bad not in joined


def test_t09_no_shell_anywhere_in_the_app():
    files = [*APP.rglob("*.py"), *(APP.parents[1] / "scripts").rglob("*.py")]
    assert len(files) > 10
    for py in files:
        src = py.read_text()
        code = re.sub(r"#.*", "", src)  # comments may say "never shell=True"
        assert not re.search(r"shell\s*=\s*True", code), py
        assert not re.search(r"os\.(system|popen|exec\w*|spawn\w*)\(", code), py


def test_render_with_text_needs_the_pinned_font(tmp_path, monkeypatch):
    monkeypatch.setattr("app.renderer.probe", lambda *a, **k: info())
    src = tmp_path / "in.mp4"
    src.write_bytes(b"x")
    spec = make_spec("talking-head", [(0, 5_000)], hook="hi")
    with pytest.raises(RenderError, match="font asset 'font_01' was not supplied"):
        render(spec, src, tmp_path / "w1")
    font = tmp_path / "f.ttf"
    font.write_bytes(b"not the pinned font")
    with pytest.raises(RenderError, match="does not match the spec's font_sha256"):
        render(spec, src, tmp_path / "w2", font_path=font)
    assert not (tmp_path / "w1").exists() and not (tmp_path / "w2").exists()


# ---- Fonts ---------------------------------------------------------------------------------


@pytest.mark.skipif(not SYSTEM_FONT.is_file(), reason="macOS Arial Bold not installed")
def test_reads_family_and_weight_from_the_font():
    assert read_font_info(SYSTEM_FONT) == FontInfo(family="Arial", weight=700)


SPLIT_NAME_FONT = Path("/System/Library/Fonts/Supplemental/NotoSansOldHungarian-Regular.ttf")


@pytest.mark.skipif(not SPLIT_NAME_FONT.is_file(), reason="macOS Noto Sans Old Hungarian not installed")
def test_family_is_the_legacy_name_libass_matches_not_the_typographic_one():
    # name ID 1 is "Noto Sans OldHung", ID 16 "Noto Sans Old Hungarian"; libass only matches ID 1
    # for fonts loaded from fontsdir, and would otherwise fall back to a system font.
    assert read_font_info(SPLIT_NAME_FONT) == FontInfo(family="Noto Sans OldHung", weight=400)


@pytest.mark.parametrize("name, data, match", [
    ("x.ttf", b"ttcf" + b"\0" * 20, "collections"),
    ("x.ttf", b"<html>not a font</html>", "not a TrueType"),
    ("x.ttf", b"\x00\x01\x00\x00\x00\x05" + b"\0" * 6, "truncated"),
    ("x.woff", b"wOFF", "must be one of"),
])
def test_bad_font_files_rejected(tmp_path, name, data, match):
    p = tmp_path / name
    p.write_bytes(data)
    with pytest.raises(FontError, match=match):
        read_font_info(p)
