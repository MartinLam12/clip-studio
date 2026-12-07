"""Layout decision (docs/SPEC.md "Layout and visual style > Layout decision").

| Saved profile matches the source geometry and sampled frames agree | profile's preset |
| No profile; one large stable face in >= 80% of sampled frames      | talking-head     |
| Anything else                                                      | safe-fit-blur    |

Row 2 is the face check (``app.facecheck``, T37): with no profile the caller
passes its result, and only a passing check gives talking-head, with the
check's 9:16 crop as the face rect. "Sampled frames agree" in row 1 is not
checked yet (callers pass ``frames_agree=None``): a profile is trusted when it
is confirmed and its geometry matches. Every fallback carries a reason so the
clip can show why it got safe fit.

Rectangles are normalized to the source frame (``schemas.Rect``) and stored
on the profile as JSON. "Geometry" is the source aspect ratio: normalized
rectangles from a 1920x1080 setup apply unchanged to a 1280x720 rendition of
the same stream, but not to a 4:3 or vertical source.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from app.facecheck import FaceCheck
from app.geometry import NormRect, to_pixels
from app.models import StreamerProfile
from app.schemas import PresetId, Rect

PROFILE_PRESETS: tuple[PresetId, ...] = ("stacked-facecam", "talking-head")
SAFE_FIT: PresetId = "safe-fit-blur"
# Relative difference in width/height allowed between profile and source.
ASPECT_TOLERANCE = 0.01

ReasonCode = Literal[
    "profile",            # profile used
    "no_profile",
    "profile_draft",
    "profile_no_size",
    "profile_safe_fit",
    "profile_bad_rect",
    "profile_missing_rect",
    "geometry_mismatch",
    "frames_disagree",
    "face_check",         # no profile; face check passed -> talking-head
    "no_detector",
    "face_check_failed",
    "face_too_few",
    "face_out_of_bounds",
]


@dataclass(frozen=True, slots=True)
class LayoutDecision:
    preset: PresetId
    code: ReasonCode
    reason: str
    profile_id: str | None = None
    face_rect: Rect | None = None
    game_rect: Rect | None = None
    face_check: FaceCheck | None = None

    @property
    def is_fallback(self) -> bool:
        return self.preset == SAFE_FIT

    def as_json(self) -> dict:
        return {
            "preset": self.preset,
            "code": self.code,
            "reason": self.reason,
            "profile_id": self.profile_id,
            "face_rect": self.face_rect.model_dump() if self.face_rect else None,
            "game_rect": self.game_rect.model_dump() if self.game_rect else None,
            "face_check": self.face_check.as_json() if self.face_check else None,
        }


class RectError(ValueError):
    pass


def parse_rect(raw: str | None) -> Rect | None:
    """A stored rect column, or None. Raises RectError on anything invalid."""
    if raw is None:
        return None
    try:
        return Rect.model_validate_json(raw)
    except ValidationError as e:
        raise RectError(str(e.errors()[0]["msg"]) if e.errors() else str(e)) from None


def dump_rect(rect: Rect | None) -> str | None:
    return None if rect is None else json.dumps(rect.model_dump(), sort_keys=True)


def profile_preset(default_preset: str | None, has_face: bool, has_game: bool) -> str | None:
    """The preset a profile asks for; inferred from its rects when not set."""
    if default_preset is not None:
        return default_preset
    if has_face and has_game:
        return "stacked-facecam"
    if has_face:
        return "talking-head"
    return None


def required_rects(preset: str) -> tuple[str, ...]:
    return {"stacked-facecam": ("face_rect", "game_rect"), "talking-head": ("face_rect",)}.get(preset, ())


def aspect_matches(a_w: int, a_h: int, b_w: int, b_h: int, tolerance: float = ASPECT_TOLERANCE) -> bool:
    if min(a_w, a_h, b_w, b_h) <= 0:
        return False
    return abs((a_w / a_h) / (b_w / b_h) - 1.0) <= tolerance


def _safe_fit(code: ReasonCode, reason: str, profile_id: str | None = None) -> LayoutDecision:
    return LayoutDecision(preset=SAFE_FIT, code=code, reason=reason, profile_id=profile_id)


def decide_layout(
    profile: StreamerProfile | None,
    source_width: int,
    source_height: int,
    *,
    frames_agree: bool | None = None,
    face_check: FaceCheck | None = None,
) -> LayoutDecision:
    """Pick the preset for a source of ``source_width`` x ``source_height`` (display size).

    ``frames_agree``: result of checking sampled frames against the profile;
    None means no check was run.
    ``face_check``: the face check's result, used only when there is no
    profile; None means it did not run.
    """
    if source_width <= 0 or source_height <= 0:
        raise ValueError("source dimensions must be positive")
    if profile is None:
        if face_check is None:
            return _safe_fit("no_profile", "No streamer profile, and the face check did not run.")
        reason = f"No streamer profile. {face_check.reason}"
        if not face_check.ok or face_check.crop is None:
            return LayoutDecision(preset=SAFE_FIT, code=face_check.code,  # type: ignore[arg-type]
                                  reason=reason, face_check=face_check)
        return LayoutDecision(preset="talking-head", code="face_check", reason=reason,
                              face_rect=face_check.crop, face_check=face_check)

    pid = profile.id
    if not profile.confirmed:
        return _safe_fit("profile_draft", f"Profile {profile.name!r} is a draft; confirm its boxes first.", pid)
    if not profile.source_width or not profile.source_height:
        return _safe_fit("profile_no_size", f"Profile {profile.name!r} has no source size.", pid)
    if not aspect_matches(profile.source_width, profile.source_height, source_width, source_height):
        return _safe_fit(
            "geometry_mismatch",
            f"Profile {profile.name!r} was set up on a {profile.source_width}x{profile.source_height} source, "
            f"but this source is {source_width}x{source_height}.",
            pid,
        )

    try:
        face = parse_rect(profile.face_rect)
        game = parse_rect(profile.game_rect)
    except RectError as e:
        return _safe_fit("profile_bad_rect", f"Profile {profile.name!r} has an invalid box: {e}", pid)

    preset = profile_preset(profile.default_preset, face is not None, game is not None)
    if preset is None or preset == SAFE_FIT:
        return _safe_fit("profile_safe_fit", f"Profile {profile.name!r} uses safe fit.", pid)
    if preset not in PROFILE_PRESETS:
        return _safe_fit("profile_bad_rect", f"Profile {profile.name!r} has an unknown preset {preset!r}.", pid)
    rects = {"face_rect": face, "game_rect": game}
    missing = [name for name in required_rects(preset) if rects[name] is None]
    if missing:
        return _safe_fit("profile_missing_rect",
                         f"Profile {profile.name!r} uses {preset} but has no {' or '.join(missing)}.", pid)
    for name in required_rects(preset):
        r = rects[name]
        try:
            to_pixels(NormRect(r.x, r.y, r.w, r.h), source_width, source_height)
        except ValueError:
            return _safe_fit("profile_bad_rect",
                             f"Profile {profile.name!r} {name} is too small for a {source_width}x{source_height} "
                             "source.", pid)

    if frames_agree is False:
        return _safe_fit("frames_disagree",
                         f"Sampled frames do not match profile {profile.name!r}'s layout.", pid)

    checked = "" if frames_agree else " Frames were not checked."
    return LayoutDecision(
        preset=preset,
        code="profile",
        reason=f"Profile {profile.name!r} matches this source.{checked}",
        profile_id=pid,
        face_rect=face,
        game_rect=game if preset == "stacked-facecam" else None,
    )
