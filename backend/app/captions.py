"""ASS compiler for captions and the hook line (docs/SPEC.md "Layout and visual style > Captions / Hook line").

One compiler draws both, so caption words and hook text are escaped the same
way. Everything the spec supplies as text is escaped; everything else in the
file (styles, positions, colours, times) is built from typed numbers and
validated colours, never from spec text.

Text escaping (checked against libass by rendering, 2026-12-04):

* ``\\`` -> ``\\`` + U+2060 WORD JOINER, so ``\\N``, ``\\h``, ``\\n`` and a
  backslash before a brace lose their meaning and the backslash is drawn.
* ``{`` -> ``\\{`` and ``}`` -> ``\\}``: libass draws these as literal braces,
  so no override block can start inside spec text.
* Line breaks (CR, LF, U+2028/2029, ...) and other control characters become a
  space, so text can never end a ``Dialogue:`` line and start another.

Captions: words are mapped to output time through the frame-quantized
timeline, upper-cased and grouped into lines of up to ``max_words`` words. A
group never spans a cut, a pause of more than ``CAPTION_GAP_MS``, or a
sentence end: a word ending in ``.``, ``?``, ``!`` or ``…`` (before any closing
quote or bracket) ends its line. Each word
gets its own event showing the whole line with that word in the highlight
colour, on exactly the output frames whose time lies in its interval (T17).
Through a short pause inside a line the line stays on screen with no word
lit. A word shorter than a frame gets one frame. A line stays on screen at
least ``MIN_LINE_MS`` from its first word, held (no word lit) into the gap
after its last word, but never past the next line's start or the cut that
ends its segment. Event times sit between
frames (see :func:`frame_cs`). With ``highlight_words`` off, each line is one
event in the base colour, from its first word's start to its last word's end.

Hook: one event per overlay, top-centred at its anchor, bold, on a dark box.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.fonts import FontInfo
from app.schemas import ClipSpec, Overlay
from app.timeline import FPS

ASS_FILENAME = "captions.ass"
CAPTION_GAP_MS = 700
MIN_LINE_MS = 600
SIDE_MARGIN_PX = 60
HOOK_BOX_PAD_PX = 14
HOOK_BOX_ALPHA = 0x40  # ASS alpha: 0 opaque, 255 transparent
HOOK_MIN_WEIGHT = 700

_WORD_JOINER = "⁠"
_LINE_BREAKS = re.compile(r"[\r\n\v\f\x1c-\x1e\x85  ]")


def escape_text(text: str) -> str:
    """Spec text -> ASS event text that libass draws literally."""
    out = []
    for ch in _LINE_BREAKS.sub(" ", text):
        if ch == "\\":
            out.append("\\" + _WORD_JOINER)
        elif ch in "{}":
            out.append("\\" + ch)
        elif unicodedata.category(ch) == "Cc":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def ass_colour(hex_rgb: str, alpha: int = 0) -> str:
    """``#RRGGBB`` (already validated by the schema) -> ``&HAABBGGRR``."""
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", hex_rgb):
        raise ValueError(f"not a #RRGGBB colour: {hex_rgb!r}")
    r, g, b = hex_rgb[1:3], hex_rgb[3:5], hex_rgb[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _override_colour(hex_rgb: str) -> str:
    return "&H" + ass_colour(hex_rgb)[4:] + "&"  # &HBBGGRR&


def frame_cs(frame: int) -> int:
    """ASS time (centiseconds) at which output frame ``frame`` starts showing.

    Halfway between frames ``frame - 1`` and ``frame``, rounded down to a
    centisecond. ffmpeg hands libass ``int(pts * 1000 / 30)`` ms (truncated,
    so up to 1 ms early), so a boundary placed exactly on a frame's time
    would miss that frame. With the half-frame point, an event from
    ``frame_cs(a)`` to ``frame_cs(b)`` covers exactly frames a .. b-1.
    """
    return max(0, (frame * 100 - 50) // FPS)


def _ceil_frame(ms_num: int, ms_den: int = 1) -> int:
    """First frame whose time is >= ms_num / ms_den milliseconds."""
    return -((-ms_num * FPS) // (1000 * ms_den))


def _fmt_time(cs: int) -> str:
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


@dataclass(frozen=True, slots=True)
class WordEvent:
    """A caption word in output frames: visible on frames [first, end)."""

    first: int
    end: int
    text: str
    segment_index: int


@dataclass(frozen=True, slots=True)
class Event:
    start_frame: int
    end_frame: int
    style: str
    text: str  # already escaped / built


def word_frames(spec: ClipSpec) -> list[WordEvent]:
    """Caption words in output frames, ordered by time; empty ones dropped."""
    timeline = spec.timeline()
    index = {e.segment_id: i for i, e in enumerate(timeline)}
    out = []
    for n, word in enumerate(spec.captions.words):
        i = index[word.segment_id]
        entry = timeline[i]
        # Output time of the segment's first frame, exactly: start_frame * 1000 / FPS ms.
        base_num = entry.start_frame * 1000
        first = _ceil_frame(base_num + word.start_offset_ms * FPS, FPS)
        end = _ceil_frame(base_num + word.end_offset_ms * FPS, FPS)
        # A word shorter than a frame still gets one frame, so it stays in its line.
        end = max(end, first + 1)
        first, end = max(first, entry.start_frame), min(end, entry.end_frame)
        text = escape_text(word.text.upper()).strip()
        if end > first and text:
            out.append((first, n, WordEvent(first, end, text, i)))
    return [w for _, _, w in sorted(out, key=lambda t: (t[0], t[1]))]


_CLOSERS = "\"'”’»)]}\\"  # may follow the sentence mark; "\\" because braces are escaped as \}
_SENTENCE_END = (".", "?", "!", "…")


def ends_sentence(text: str) -> bool:
    """True if a (possibly escaped) caption word ends a sentence: "UP.", "WHAT?!", "SAID.\"", "(OK.)"."""
    return text.rstrip(_CLOSERS).endswith(_SENTENCE_END)


def group_words(words: list[WordEvent], max_words: int) -> list[list[WordEvent]]:
    gap_frames = CAPTION_GAP_MS * FPS // 1000
    groups: list[list[WordEvent]] = []
    for w in words:
        if groups:
            g = groups[-1]
            last = g[-1]
            if (len(g) < max_words and w.segment_index == last.segment_index
                    and w.first - last.end <= gap_frames and not ends_sentence(last.text)):
                g.append(w)
                continue
        groups.append([w])
    return groups


def caption_events(spec: ClipSpec) -> list[Event]:
    style = spec.captions.style
    hl, base = _override_colour(style.highlight_color), _override_colour(style.color)
    x = round(style.anchor_x * spec.output.width)
    y = round(style.anchor_y * spec.output.height)
    timeline = spec.timeline()
    min_frames = -(-MIN_LINE_MS * FPS // 1000)
    events = []
    pos = f"{{\\pos({x},{y})}}"
    groups = group_words(word_frames(spec), style.max_words)
    for gi, group in enumerate(groups):
        line = pos + " ".join(o.text for o in group)
        last_end = max(w.end for w in group)
        limit = timeline[group[0].segment_index].end_frame
        if gi + 1 < len(groups):
            limit = min(limit, groups[gi + 1][0].first)
        hold_end = max(last_end, min(group[0].first + min_frames, limit))
        if not style.highlight_words:
            events.append(Event(group[0].first, hold_end, "Caption", line))
            continue
        for k, w in enumerate(group):
            nxt = group[k + 1].first if k + 1 < len(group) else None
            # Lit only inside its own interval, and never past the next word's start.
            end = w.end if nxt is None else min(w.end, nxt)
            if end > w.first:  # else the next word starts on the same frame: it wins
                parts = [f"{{\\1c{hl}}}{o.text}{{\\1c{base}}}" if j == k else o.text for j, o in enumerate(group)]
                events.append(Event(w.first, end, "Caption", pos + " ".join(parts)))
            if nxt is not None and nxt > max(end, w.first):
                # A short pause inside the line: the line stays, no word is lit.
                events.append(Event(max(end, w.first), nxt, "Caption", line))
        if hold_end > last_end:  # held to the minimum length, no word lit
            events.append(Event(last_end, hold_end, "Caption", line))
    return events


def _ms_frame(ms: int) -> int:
    return _ceil_frame(ms)


def overlay_events(spec: ClipSpec) -> list[Event]:
    events = []
    frames = spec.timeline()[-1].end_frame
    for ov in spec.overlays:
        events.append(_overlay_event(ov, spec, frames))
    return [e for e in events if e is not None and e.end_frame > e.start_frame]


def _overlay_event(ov: Overlay, spec: ClipSpec, frames: int) -> Event | None:
    first = min(_ms_frame(ov.start_ms), frames)
    # An overlay that runs to the clip's end covers the last frame too.
    total_ms = sum(s.source_out_ms - s.source_in_ms for s in spec.segments)
    end = frames if ov.end_ms >= total_ms else min(_ms_frame(ov.end_ms), frames)
    x = round(ov.anchor_x * spec.output.width)
    y = round(ov.anchor_y * spec.output.height)
    text = escape_text(ov.text).strip()
    if not text:
        return None
    return Event(first, end, "Hook", f"{{\\pos({x},{y})\\fs{ov.font_size_px}}}{text}")


def needs_font(spec: ClipSpec) -> bool:
    """True when the spec draws any text (and so needs its pinned font)."""
    return bool(spec.captions.words or spec.overlays)


def compile_ass(spec: ClipSpec, font: FontInfo) -> str:
    """The full ASS script for a spec. Same spec and font give the same bytes."""
    style = spec.captions.style
    w, h = spec.output.width, spec.output.height
    white = ass_colour(style.color)
    black = ass_colour("#000000")
    box = ass_colour("#000000", HOOK_BOX_ALPHA)
    hook_size = spec.overlays[0].font_size_px if spec.overlays else style.font_size_px
    fmt = ("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
           "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
           "Alignment, MarginL, MarginR, MarginV, Encoding")
    m = SIDE_MARGIN_PX
    # libass reads Bold as on (-1, weight 700) or off (0, weight 400); any other
    # non-zero value also means 700. Captions use the font's own weight, so a
    # regular font is not faux-bolded; the hook is always bold.
    caption_bold = -1 if font.weight >= HOOK_MIN_WEIGHT else 0
    caption_style = (f"Style: Caption,{font.family},{style.font_size_px},{white},{white},{black},{black},"
                     f"{caption_bold},0,0,0,100,100,0,0,1,{style.outline_px},0,5,{m},{m},0,1")
    hook_style = (f"Style: Hook,{font.family},{hook_size},{white},{white},{box},{box},"
                  f"-1,0,0,0,100,100,0,0,3,{HOOK_BOX_PAD_PX},0,8,{m},{m},0,1")
    lines = [
        "[Script Info]",
        "; Generated by Clip Studio from a validated ClipSpec",
        "ScriptType: v4.00+",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        fmt,
        caption_style,
        hook_style,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    # Hook above captions if they ever meet.
    for layer, events in ((0, caption_events(spec)), (1, overlay_events(spec))):
        for e in events:
            lines.append(f"Dialogue: {layer},{_fmt_time(frame_cs(e.start_frame))},"
                         f"{_fmt_time(frame_cs(e.end_frame))},{e.style},,0,0,0,,{e.text}")
    return "\n".join(lines) + "\n"
