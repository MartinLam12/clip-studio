"""W1-R1: renderer argv and filter graph, built from typed ClipSpec values only.

No ffmpeg needed here; tests/integration/test_renderer.py renders for real.
"""

from fractions import Fraction
from pathlib import Path

import pytest

from app.media import MediaInfo
from app.renderer import (RenderError, build_command, build_filter_graph, build_loudness_command,
                          find_loudness_gain, parse_ebur128)
from tests.specs import make_spec, with_source_gain

SRC = Path("/media/src.mp4")
OUT = Path("/work/video.partial.mp4")


def info(**kw) -> MediaInfo:
    base = dict(
        width=1920, height=1080, sar=Fraction(1), rotation=0, frame_rate=Fraction(60),
        format_start_s=0.0, video_start_s=0.0, duration_s=10.0, video_codec="h264",
        audio_codec="aac", video_frames=None,
    )
    base.update(kw)
    base.setdefault("video_end_s", base["format_start_s"] + base["duration_s"])
    return MediaInfo(**base)


def inputs(argv: list[str]) -> list[tuple[float, float, str]]:
    """(ss, t, path) for each -i in argv."""
    out = []
    for i, a in enumerate(argv):
        if a == "-i":
            assert argv[i - 4] == "-ss" and argv[i - 2] == "-t"
            out.append((float(argv[i - 3]), float(argv[i - 1]), argv[i + 1]))
    return out


def test_argv_is_a_list_of_strings_with_file_protocol_paths():
    argv = build_command(make_spec("stacked-facecam", [(0, 10_000)]), SRC, OUT, info())
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    assert argv[0] == "ffmpeg"
    assert "-filter_complex" in argv
    assert [p for _, _, p in inputs(argv)] == [f"file:{SRC}"]
    assert argv[-1] == f"file:{OUT}"


def test_stacked_graph_uses_spec_crops_and_seam():
    g = build_filter_graph(make_spec("stacked-facecam", [(0, 10_000)]), info())
    # Face 0.776,0.704,0.208,0.278 of 1920x1080 -> 400x300 at 1490,760.
    assert "crop=400:300:1490:760,scale=1080:730:force_original_aspect_ratio=increase,crop=1080:730" in g
    # Gameplay cover crop (T05): 980x1080 at x=470.
    assert "crop=980:1080:470:0,scale=1080:1190:force_original_aspect_ratio=increase,crop=1080:1190" in g
    assert "overlay=x=0:y=0" in g and "overlay=x=0:y=730" in g


def test_talking_head_graph_is_one_full_frame_cover_layer():
    g = build_filter_graph(make_spec("talking-head", [(0, 10_000)]), info())
    assert "crop=608:1080:656:0,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" in g
    assert g.count("overlay=") == 1


def test_safe_fit_graph_blurs_at_quarter_size_under_a_sharp_strip():
    g = build_filter_graph(make_spec("safe-fit-blur", [(0, 10_000)]), info())
    assert "scale=270:480,boxblur=10:2,scale=1080:1920,eq=brightness=-0.08" in g
    # 1920x1080 contained in 1080x1920 -> 1080x608 centred at y=656.
    assert "scale=1080:608" in g and "overlay=x=0:y=656" in g


def test_60_to_30_fps_and_exact_frame_and_sample_counts():
    spec = make_spec("talking-head", [(0, 1_000), (2_000, 2_510)])
    g = build_filter_graph(spec, info())
    # Timeline: [0,1000) -> frames 0-30; [2000,2510) -> 1000-1510 ms -> frames 30-45.
    assert "fps=30,trim=end_frame=30," in g and "fps=30,trim=end_frame=15," in g
    assert "atrim=end_sample=48000" in g and "atrim=end_sample=24000" in g
    assert "concat=n=2:v=1:a=1" in g
    assert "trim=end_frame=45" in g and "atrim=end_sample=72000" in g


def test_seek_is_by_timestamp_relative_to_the_file_start():
    # A section requested at VOD 100 s whose content starts 1.0 s late (next keyframe);
    # its audio starts at 0.978 s, so ffmpeg's -ss origin is 0.978 s.
    spec = make_spec("talking-head", [(102_000, 104_000)], offset_ms=100_000, duration_ms=5_000)
    argv = build_command(spec, SRC, OUT, info(format_start_s=0.978, video_start_s=1.0, duration_s=4.0))
    [(ss, t, _)] = inputs(argv)
    assert ss == pytest.approx(2.0 - 0.978)
    assert t == pytest.approx(2.0 + 0.5)  # segment length + read margin


def test_segment_before_section_content_is_an_error():
    spec = make_spec("talking-head", [(100_500, 102_000)], offset_ms=100_000, duration_ms=5_000)
    with pytest.raises(RenderError, match="before the source file's first video frame"):
        build_command(spec, SRC, OUT, info(format_start_s=0.978, video_start_s=1.0, duration_s=4.0))


def test_segment_past_file_end_is_an_error():
    spec = make_spec("talking-head", [(0, 10_000)], duration_ms=20_000)
    with pytest.raises(RenderError, match="past the end of the source file"):
        build_command(spec, SRC, OUT, info(duration_s=8.0))


def test_segment_past_video_end_is_an_error_even_if_audio_runs_longer():
    spec = make_spec("talking-head", [(0, 10_250)], duration_ms=20_000)
    with pytest.raises(RenderError, match="past the end of the source file's video"):
        build_command(spec, SRC, OUT, info(duration_s=10.3, video_end_s=10.0))


def test_contain_layer_positions_are_even():
    # A 4:3 crop contained in the full frame: 1080x810 centred at y=555 would be odd.
    layers = [{"id": "fg", "source_crop": {"x": 0.125, "y": 0, "w": 0.75, "h": 1},
               "destination": {"x": 0, "y": 0, "w": 1, "h": 1}, "fit": "contain", "effect": "none"}]
    g = build_filter_graph(make_spec("safe-fit-blur", [(0, 2_000)], layers=layers), info())
    assert "scale=1080:810" in g and "overlay=x=0:y=554" in g


@pytest.mark.parametrize(
    "bad, match",
    [
        (dict(width=1280, height=720), "canonical size"),
        (dict(rotation=90), "rotated"),
        (dict(sar=Fraction(4, 3)), "non-square"),
    ],
)
def test_source_geometry_must_match_the_spec(bad, match):
    with pytest.raises(RenderError, match=match):
        build_filter_graph(make_spec("talking-head", [(0, 10_000)]), info(**bad))


def test_source_without_audio_gets_a_silent_track():
    g = build_filter_graph(make_spec("talking-head", [(0, 2_000)]), info(audio_codec=None))
    assert "anullsrc=r=48000:cl=stereo" in g
    assert "[0:a" not in g  # no input audio stream referenced
    assert "loudnorm" not in g


def test_audio_normalize_and_gain():
    # W4-A1: the measured gain, then a 4x oversampled limiter at -2.5 dBFS (-1 dBTP after AAC).
    spec = make_spec("talking-head", [(0, 2_000)])
    g = build_filter_graph(spec, info(), norm_gain_db=3.5)
    assert ("volume=3.500dB,aresample=192000,alimiter=limit=0.749894:attack=5:release=50:level=false:"
            "latency=true,aresample=48000") in g
    assert "loudnorm" not in g
    # No measured gain (silence, or normalize off): no gain and no limiter.
    assert "alimiter" not in build_filter_graph(spec, info())
    off = make_spec("talking-head", [(0, 2_000)], normalize=False)
    assert "alimiter" not in build_filter_graph(off, info(), norm_gain_db=3.5)
    assert "alimiter" not in build_filter_graph(spec, info(audio_codec=None), norm_gain_db=3.5)


def test_source_gain_comes_before_the_loudness_gain():
    spec = with_source_gain(make_spec("talking-head", [(0, 2_000)]), 6.0)
    g = build_filter_graph(spec, info(), norm_gain_db=-2.0)
    assert g.index("volume=6.000dB") < g.index("volume=-2.000dB,aresample=192000")


def test_loudness_command_measures_the_same_audio_as_the_render():
    spec = make_spec("talking-head", [(0, 1_000), (2_000, 2_510)])
    argv = build_loudness_command(spec, SRC, info(), norm_gain_db=1.25)
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    render_argv = build_command(spec, SRC, OUT, info(), norm_gain_db=1.25)
    # Same seeks per segment; video is never decoded.
    seeks = [(a, b) for a, b, _ in inputs(render_argv)]
    opened = [i for i, a in enumerate(argv) if a == "-i"]
    assert all(argv[i - 5] == "-ss" and argv[i - 3] == "-t" and argv[i - 1] == "-vn" for i in opened)
    assert [(float(argv[i - 4]), float(argv[i - 2])) for i in opened] == seeks
    graph = argv[argv.index("-filter_complex") + 1]
    render_graph = render_argv[render_argv.index("-filter_complex") + 1]
    audio_tail = render_graph[render_graph.index(";[acat]") + 1:render_graph.index("[aout]")]
    assert audio_tail.startswith("[acat]volume=1.250dB,")
    assert audio_tail + ",ebur128=peak=true[aout]" in graph  # identical gain, limiter and exact length
    for i in range(2):  # identical segment audio
        chain = next(c for c in render_graph.split(";") if c.startswith(f"[{i}:a:0]"))
        assert chain in graph.split(";")
    assert "[0:v" not in graph and "fps=" not in graph
    assert "concat=n=2:v=0:a=1[acat]" in graph
    assert graph.endswith(",ebur128=peak=true[aout]")
    assert argv[-3:] == ["-f", "null", "-"]
    assert "loudnorm" not in graph
    assert "alimiter" not in "".join(build_loudness_command(spec, SRC, info()))


def test_loudness_command_needs_source_audio():
    with pytest.raises(RenderError, match="no audio"):
        build_loudness_command(make_spec("talking-head", [(0, 1_000)]), SRC, info(audio_codec=None))


EBUR128_TAIL = """[Parsed_ebur128_0 @ 0x1] t: 9.9 TARGET:-23 LUFS M: -14.2 S: -14.1 I: -14.0 LUFS LRA: 0.0 LU
[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         {i} LUFS
    Threshold: -24.0 LUFS

  Loudness range:
    LRA:         0.0 LU
    Threshold:   0.0 LUFS
    LRA low:     0.0 LUFS
    LRA high:    0.0 LUFS

  True peak:
    Peak:      {tp} dBFS
"""


def test_parse_ebur128_summary():
    assert parse_ebur128(EBUR128_TAIL.format(i="-14.0", tp="-2.6")) == (-14.0, -2.6)
    i, tp = parse_ebur128(EBUR128_TAIL.format(i="-70.0", tp="-inf"))
    assert i == -70.0 and tp == float("-inf")
    with pytest.raises(RenderError, match="loudness"):
        parse_ebur128("no summary here")


class FakeMeter:
    """Loudness after gain g: linear below a knee, then the limiter takes `squash` of each extra dB."""

    def __init__(self, source_lufs, knee=None, squash=0.0):
        self.source, self.knee, self.squash = source_lufs, knee, squash
        self.calls: list[float | None] = []

    def __call__(self, gain):
        self.calls.append(gain)
        if gain is None:
            return self.source, -6.0
        out = self.source + gain
        if self.knee is not None and out > self.knee:
            out = self.knee + (out - self.knee) * (1 - self.squash)
        return out, -2.5


def test_gain_search_hits_target_in_one_pass_when_nothing_is_limited():
    meter = FakeMeter(-21.8)
    result = find_loudness_gain(meter, target_lufs=-14)
    assert result.gain_db == pytest.approx(7.8)
    assert result.input_lufs == -21.8 and result.output_lufs == pytest.approx(-14)
    assert meter.calls == [None, pytest.approx(7.8)] and result.passes == 2


def test_gain_search_makes_up_what_the_limiter_takes():
    meter = FakeMeter(-26.4, knee=-16.0, squash=0.4)
    result = find_loudness_gain(meter, target_lufs=-14)
    assert abs(result.output_lufs + 14) <= 0.2
    assert meter(result.gain_db)[0] == pytest.approx(result.output_lufs)
    assert result.gain_db > 12.4  # more than the plain difference


def test_gain_search_stops_after_the_pass_limit_with_a_measured_gain():
    meter = FakeMeter(-30.0, knee=-20.0, squash=0.95)  # the limiter takes almost everything
    result = find_loudness_gain(meter, target_lufs=-14, max_passes=4)
    assert len(meter.calls) == 4 and result.passes == 4
    # The gain used is one that was measured, never an extrapolated one.
    assert result.gain_db == meter.calls[-1]
    assert result.output_lufs == pytest.approx(meter(result.gain_db)[0])
    # A miss beyond ±1 LU is recorded, not hidden.
    assert result.on_target is False and result.as_json()["on_target"] is False


def test_on_target_flag():
    assert find_loudness_gain(FakeMeter(-21.8), target_lufs=-14).on_target is True
    assert find_loudness_gain(FakeMeter(-80.0), target_lufs=-14).on_target is None


def test_source_gain_does_not_make_a_quiet_source_count_as_silence():
    # -45 LUFS source turned down 30 dB reads -75 (gated out) but is still normalized.
    meter = FakeMeter(-75.0)
    result = find_loudness_gain(meter, target_lufs=-14, source_gain_db=-30.0)
    assert result.gain_db is not None and abs(result.output_lufs + 14) <= 0.2
    # Real silence stays silence whatever the source gain.
    assert find_loudness_gain(FakeMeter(float("-inf")), target_lufs=-14, source_gain_db=-30.0).gain_db is None
    assert find_loudness_gain(FakeMeter(-71.0), target_lufs=-14, source_gain_db=+3.0).gain_db is None


@pytest.mark.parametrize("silent", [-70.0, -75.2, float("-inf"), float("nan")])
def test_gain_search_leaves_silence_alone(silent):
    meter = FakeMeter(silent)
    result = find_loudness_gain(meter, target_lufs=-14)
    assert result.gain_db is None and meter.calls == [None] and result.passes == 1


def test_spec_text_never_reaches_the_command():
    hook = "x';[0:v]drawtext=text=pwn[v]"
    spec = make_spec("stacked-facecam", [(0, 10_000)], hook=hook[:40])
    argv = build_command(spec, SRC, OUT, info())
    joined = "\n".join(argv)
    assert "drawtext" not in joined and "pwn" not in joined
