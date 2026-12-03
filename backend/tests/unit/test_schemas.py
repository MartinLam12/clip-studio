import json
import math

import pytest
from pydantic import ValidationError

from app.schemas import ClipSpec, Rect


def errors_for(data: dict) -> list[dict]:
    with pytest.raises(ValidationError) as exc:
        ClipSpec.model_validate(data)
    return exc.value.errors()


def assert_rejected(data: dict, loc: tuple, msg_part: str | None = None) -> None:
    """Rejected with an error at ``loc`` (and ``msg_part`` in its message)."""
    errs = errors_for(data)
    matches = [e for e in errs if tuple(e["loc"]) == loc and (msg_part is None or msg_part in e["msg"])]
    assert matches, f"no error at {loc} containing {msg_part!r}; got {[(e['loc'], e['msg']) for e in errs]}"


def test_example_spec_validates(spec):
    clip = ClipSpec.model_validate(spec)
    assert clip.layers[1].source_crop.w == 0.51
    assert clip.timeline()[0].frame_count == 894  # 29.8 s at 30 fps


def test_example_spec_round_trips_through_json(spec):
    clip = ClipSpec.model_validate_json(json.dumps(spec))
    assert ClipSpec.model_validate_json(clip.model_dump_json()) == clip


# T03: bad times, duplicate IDs, unknown schema, NaN ------------------------


def test_t03_negative_time_rejected(spec):
    spec["segments"][0]["source_in_ms"] = -1
    assert_rejected(spec, ("segments", 0, "source_in_ms"))


def test_t03_inverted_segment_rejected(spec):
    spec["segments"][0]["source_out_ms"] = spec["segments"][0]["source_in_ms"]
    assert_rejected(spec, ("segments", 0, "source_out_ms"), "must be > source_in_ms")


def test_t03_inverted_word_rejected(spec):
    spec["captions"]["words"][0]["end_offset_ms"] = 100
    assert_rejected(spec, ("captions", "words", 0, "end_offset_ms"))


def test_t03_inverted_overlay_rejected(spec):
    spec["overlays"][0]["end_ms"] = 0
    assert_rejected(spec, ("overlays", 0, "end_ms"))


@pytest.mark.parametrize("field", ["segments", "layers", "overlays"])
def test_t03_duplicate_ids_rejected(spec, field):
    spec[field].append(dict(spec[field][0]))
    dup = len(spec[field]) - 1
    if field == "segments":
        spec[field][dup].update(source_in_ms=8131000, source_out_ms=8140000)
    assert_rejected(spec, (field,), f"{field}[{dup}].id: duplicate id")


@pytest.mark.parametrize("version", [0, 2, True, 1.0, "1"])
def test_t03_unknown_schema_version_rejected(spec, version):
    spec["schema_version"] = version
    assert_rejected(spec, ("schema_version",))


@pytest.mark.parametrize(
    "path",
    [
        ("audio", "source_gain_db"),
        ("captions", "style", "anchor_y"),
        ("layers", 0, "source_crop", "x"),
        ("overlays", 0, "anchor_x"),
    ],
)
@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_t03_non_finite_rejected(spec, path, bad):
    target = spec
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = bad
    assert_rejected(spec, path)


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_t03_non_finite_rejected_from_json(spec, token):
    raw = json.dumps(spec).replace('"source_gain_db": 0', f'"source_gain_db": {token}')
    with pytest.raises(ValidationError) as exc:
        ClipSpec.model_validate_json(raw)
    assert [tuple(e["loc"]) for e in exc.value.errors()] == [("audio", "source_gain_db")]


def test_t03_segment_outside_source_rejected(spec):
    spec["source"]["offset_ms"] = 8_110_000  # a section that starts mid-segment
    assert_rejected(spec, ("segments",), "segments[0].source_in_ms")


def test_t03_overlapping_segments_rejected(spec):
    spec["segments"].append({"id": "seg_02", "source_in_ms": 8_130_000, "source_out_ms": 8_140_000})
    assert_rejected(spec, ("segments",), "overlaps")


def test_t03_zero_frame_segment_rejected(spec):
    spec["segments"].append({"id": "seg_02", "source_in_ms": 9_000_000, "source_out_ms": 9_000_010})
    assert_rejected(spec, ("segments",), "zero frames")


# Length is judged on quantized frames: 983 ms -> 29 frames (too short),
# 90_017 ms -> 2701 frames (too long). 999 ms rounds to 30 frames and is valid.
@pytest.mark.parametrize("out_ms", [8_101_200 + 983, 8_101_200 + 90_017])
def test_t03_output_length_limits(spec, out_ms):
    spec["segments"][0]["source_out_ms"] = out_ms
    spec["captions"]["words"] = []
    spec["overlays"] = []
    assert_rejected(spec, ("segments",), "output length")


def test_t03_too_many_segments_rejected(spec):
    spec["segments"] = [
        {"id": f"s{i}", "source_in_ms": 1_000 * i * 2, "source_out_ms": 1_000 * i * 2 + 1_000} for i in range(17)
    ]
    assert_rejected(spec, ("segments",))


def test_t03_word_in_unknown_segment_rejected(spec):
    spec["captions"]["words"][0]["segment_id"] = "seg_99"
    assert_rejected(spec, ("captions",), "words[0].segment_id")


def test_t03_word_past_segment_end_rejected(spec):
    spec["captions"]["words"][1]["end_offset_ms"] = 29_801
    assert_rejected(spec, ("captions",), "words[1].end_offset_ms")


def test_t03_overlay_past_clip_end_rejected(spec):
    spec["overlays"][0]["end_ms"] = 29_801
    assert_rejected(spec, ("overlays",), "overlays[0].end_ms")


def test_t03_hook_longer_than_40_rejected(spec):
    spec["overlays"][0]["text"] = "x" * 41
    assert_rejected(spec, ("overlays", 0, "text"), "at most 40")
    spec["overlays"][0]["text"] = "x" * 40
    ClipSpec.model_validate(spec)


@pytest.mark.parametrize(
    "path, value",
    [
        (("output", "width"), 1080.0),
        (("output", "fps"), 60),
        (("preset", "id"), "custom"),
        (("layers", 0, "fit"), "fill"),
        (("layers", 0, "effect"), "boxblur=10:2"),
        (("source", "sha256"), "aaaa…aaaa"),
        (("source", "asset_id"), "../../etc/passwd"),
        (("captions", "style", "color"), "white"),
    ],
)
def test_t03_closed_value_sets(spec, path, value):
    target = spec
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert_rejected(spec, path)


def test_t03_unknown_field_rejected(spec):
    spec["layers"][0]["filter"] = "crop=1:1"
    assert_rejected(spec, ("layers", 0, "filter"))


def test_spec_is_immutable(spec):
    clip = ClipSpec.model_validate(spec)
    with pytest.raises(ValidationError):
        clip.revision = 2


# T04: crops ---------------------------------------------------------------


@pytest.mark.parametrize("rect_field", ["source_crop", "destination"])
@pytest.mark.parametrize(
    "rect, bad_field",
    [
        ({"x": -0.1, "y": 0, "w": 0.5, "h": 0.5}, "x"),
        ({"x": 0, "y": -0.1, "w": 0.5, "h": 0.5}, "y"),
        ({"x": 0.6, "y": 0, "w": 0.5, "h": 0.5}, "w"),  # x + w > 1
        ({"x": 0, "y": 0.6, "w": 0.5, "h": 0.5}, "h"),  # y + h > 1
        ({"x": 0, "y": 0, "w": 0, "h": 0.5}, "w"),  # zero area
        ({"x": 0, "y": 0, "w": 0.5, "h": 0}, "h"),
        ({"x": 0, "y": 0, "w": 1.5, "h": 0.5}, "w"),
    ],
)
def test_t04_crop_out_of_bounds_or_zero_area_rejected(spec, rect_field, rect, bad_field):
    spec["layers"][0][rect_field] = rect
    assert_rejected(spec, ("layers", 0, rect_field, bad_field))


@pytest.mark.parametrize(
    "rect",
    [
        {"x": 0, "y": 0, "w": 1, "h": 1},
        {"x": 0.776, "y": 0.704, "w": 0.224, "h": 0.296},  # touches the edge; float sum may exceed 1 by ~1e-16
        {"x": 0.7, "y": 0.1, "w": 0.3, "h": 0.9},
    ],
)
def test_t04_crop_on_the_edge_accepted(rect):
    Rect.model_validate(rect)


# strict=True still accepts JSON integers for float fields -----------------


def test_strict_accepts_json_integers_for_float_fields(spec):
    spec["layers"][0]["destination"] = {"x": 0, "y": 0, "w": 1, "h": 1}
    spec["captions"]["style"]["anchor_x"] = 0
    spec["overlays"][0]["anchor_y"] = 1
    spec["audio"]["source_gain_db"] = -3
    raw = json.dumps(spec)
    assert '"x": 0,' in raw and '"source_gain_db": -3' in raw  # really ints in the JSON
    clip = ClipSpec.model_validate_json(raw)
    dest = clip.layers[0].destination
    assert (dest.x, dest.w) == (0.0, 1.0) and type(dest.x) is float
    assert clip.audio.source_gain_db == -3.0
    assert ClipSpec.model_validate(spec) == clip  # same from a Python dict


def test_strict_rejects_bool_and_string_for_float_fields(spec):
    spec["audio"]["source_gain_db"] = True
    assert_rejected(spec, ("audio", "source_gain_db"))
    spec["audio"]["source_gain_db"] = "0"
    assert_rejected(spec, ("audio", "source_gain_db"))
