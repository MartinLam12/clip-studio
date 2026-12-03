"""W1-R1: renderer argv and filter graph, built from typed ClipSpec values only.

No ffmpeg needed here; tests/integration/test_renderer.py renders for real.
"""

from fractions import Fraction
from pathlib import Path

import pytest

from app.media import MediaInfo
from app.renderer import RenderError, build_command, build_filter_graph
from tests.specs import make_spec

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
    spec = make_spec("talking-head", [(0, 2_000)])
    assert "loudnorm=I=-14:TP=-1:LRA=11" in build_filter_graph(spec, info())
    off = make_spec("talking-head", [(0, 2_000)], normalize=False)
    assert "loudnorm" not in build_filter_graph(off, info())


def test_spec_text_never_reaches_the_command():
    hook = "x';[0:v]drawtext=text=pwn[v]"
    spec = make_spec("stacked-facecam", [(0, 10_000)], hook=hook[:40])
    argv = build_command(spec, SRC, OUT, info())
    joined = "\n".join(argv)
    assert "drawtext" not in joined and "pwn" not in joined
