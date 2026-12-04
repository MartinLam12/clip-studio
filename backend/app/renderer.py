"""Renderer: a validated ClipSpec + its source file -> 1080x1920 30 fps H.264/AAC MP4.

The filter graph is built only from typed numbers in the spec (docs/SPEC.md
"Layout and visual style", "ClipSpec v1"); no text from a spec, user or LLM
ever reaches it, and ffmpeg runs from an argv list, never a shell.

Graph shape:

* One input per segment, each opened with ``-ss``/``-t``. Seeking is by
  timestamp: VOD time = ``source.offset_ms`` + file pts, and ffmpeg's ``-ss``
  counts from the container's start time, which is probed. Section files
  start 0-1.5 s after the requested start, so the first frame is never
  assumed to be ``offset_ms``.
* Per segment: ``fps=30`` (60 -> 30 conversion), trimmed to exactly the
  segment's frame count from the quantized timeline; audio resampled to
  48 kHz stereo and padded/trimmed to exactly frames * 1600 samples, so A/V
  stay locked across cuts. A source without audio gets silence.
* Segments are concatenated, then each layer is cropped (source_crop, even
  pixels), fitted (cover: scale up + centre crop; contain: scale to fit,
  centred), optionally blurred (fixed parameters) and overlaid at its
  destination on a black 1080x1920 canvas, in list order.
* Captions and the hook line, when the spec has any, are compiled to
  ``captions.ass`` (``app.captions``) and drawn last with libass. ffmpeg runs
  with the work dir as its current directory and the filter names only the
  fixed relative paths ``captions.ass`` and ``fonts``, so no path or text ever
  needs filter escaping. ``fonts/`` holds a copy of the pinned font (checked
  against the spec's SHA-256) and is removed after the run.
* Audio: optional gain, then loudnorm to -14 LUFS / -1 dBTP when
  ``audio.normalize`` and the source has audio.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from app import proc
from app.captions import ASS_FILENAME, compile_ass, needs_font
from app.files import sha256_file
from app.fonts import FontError, read_font_info
from app.geometry import NormRect, PixelRect, round_even, to_pixels
from app.media import MediaInfo, ProbeError, probe
from app.schemas import Layer, ClipSpec
from app.timeline import FPS, total_frames

AUDIO_RATE = 48_000
SAMPLES_PER_FRAME = AUDIO_RATE // FPS  # 1600
# Extra source read per segment so fps/trim always have enough frames.
SEGMENT_READ_MARGIN_S = 0.5
# A segment may start at most this far before the first video frame (rounding).
HALF_FRAME_S = 0.5 / FPS
# Fixed blur parameters (ClipSpec "effect": "blur"): blur at quarter size, then scale up.
BLUR_DOWNSCALE = 4
BLUR_BOX = "boxblur=10:2"
BLUR_DARKEN = "eq=brightness=-0.08"

# loudnorm outputs NaN for every sample when a short input (< ~3 s) is pure
# digital silence (ffmpeg 8.1, checked 2026-12-04), and the AAC encoder then
# refuses it. Map non-finite samples to silence.
NAN_TO_ZERO = ("aeval=exprs='if(isnan(val(0))+isinf(val(0)),0,val(0))"
               "|if(isnan(val(1))+isinf(val(1)),0,val(1))'")

FONTS_DIRNAME = "fonts"
# Fixed text: the only file names the filter graph ever references.
ASS_FILTER = f"ass=filename={ASS_FILENAME}:fontsdir={FONTS_DIRNAME}"

VIDEO_ENCODE =["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-profile:v", "high", "-r", str(FPS), "-fps_mode", "cfr"]
AUDIO_ENCODE = ["-c:a", "aac", "-b:a", "160k", "-ar", str(AUDIO_RATE), "-ac", "2"]


class RenderError(RuntimeError):
    """The spec cannot be rendered from this source, or ffmpeg failed."""


@dataclass(frozen=True, slots=True)
class RenderResult:
    video_path: Path
    command_path: Path
    argv: list[str]
    frames: int


def _check_source(spec: ClipSpec, info: MediaInfo) -> None:
    src = spec.source
    if info.rotation:
        raise RenderError(f"source is rotated {info.rotation} degrees; rotated sources are not supported yet")
    if info.sar != 1:
        raise RenderError(f"source has non-square pixels (SAR {info.sar}); not supported yet")
    if (info.width, info.height) != (src.canonical_width, src.canonical_height):
        raise RenderError(
            f"source is {info.width}x{info.height} but the spec's canonical size is "
            f"{src.canonical_width}x{src.canonical_height}"
        )


def _segment_seeks(spec: ClipSpec, info: MediaInfo) -> list[tuple[float, float]]:
    """(ss, t) input options per segment, in ffmpeg's file-start-relative seconds."""
    file_end_s = info.video_end_s  # audio may run past video; video frames are what must exist
    seeks = []
    for i, entry in enumerate(spec.timeline()):
        file_in_s = (entry.source_in_ms - spec.source.offset_ms) / 1000
        file_out_s = (entry.source_out_ms - spec.source.offset_ms) / 1000
        if file_in_s < info.video_start_s - HALF_FRAME_S:
            raise RenderError(
                f"segments[{i}] starts at file time {file_in_s:.3f} s, before the source file's first "
                f"video frame at {info.video_start_s:.3f} s; fetch a wider section"
            )
        if file_out_s > file_end_s + HALF_FRAME_S:
            raise RenderError(
                f"segments[{i}] ends at file time {file_out_s:.3f} s, past the end of the source file's "
                f"video ({file_end_s:.3f} s); fetch a wider section"
            )
        ss = max(0.0, file_in_s - info.format_start_s)
        seeks.append((ss, entry.frame_count / FPS + SEGMENT_READ_MARGIN_S))
    return seeks


def _layer_chain(layer: Layer, info: MediaInfo, width: int, height: int) -> tuple[str, int, int]:
    """Filter chain for one layer and the overlay position of its output."""
    c = layer.source_crop
    crop = to_pixels(NormRect(c.x, c.y, c.w, c.h), info.width, info.height)
    d = layer.destination
    dest: PixelRect = to_pixels(NormRect(d.x, d.y, d.w, d.h), width, height)
    parts = [f"crop={crop.w}:{crop.h}:{crop.x}:{crop.y}"]

    if layer.fit == "cover":
        fw, fh = dest.w, dest.h
        parts.append(f"scale={fw}:{fh}:force_original_aspect_ratio=increase,crop={fw}:{fh}")
    else:  # contain
        scale = min(Fraction(dest.w, crop.w), Fraction(dest.h, crop.h))
        fw = max(2, min(dest.w, round_even(float(crop.w * scale))))
        fh = max(2, min(dest.h, round_even(float(crop.h * scale))))
        parts.append(f"scale={fw}:{fh}")

    if layer.effect == "blur":
        bw = max(2, round_even(fw / BLUR_DOWNSCALE))
        bh = max(2, round_even(fh / BLUR_DOWNSCALE))
        parts.append(f"scale={bw}:{bh},{BLUR_BOX},scale={fw}:{fh},{BLUR_DARKEN}")

    parts.append("setsar=1")
    # Even positions keep yuv420p chroma aligned with luma.
    x = dest.x + 2 * ((dest.w - fw) // 4)
    y = dest.y + 2 * ((dest.h - fh) // 4)
    return ",".join(parts), x, y


def build_filter_graph(spec: ClipSpec, info: MediaInfo) -> str:
    _check_source(spec, info)
    timeline = spec.timeline()
    frames = total_frames(timeline)
    samples = frames * SAMPLES_PER_FRAME
    width, height = spec.output.width, spec.output.height
    chains: list[str] = []

    # Segments: 30 fps, exact frame and sample counts.
    concat_in = []
    for i, entry in enumerate(timeline):
        n = entry.frame_count
        s = n * SAMPLES_PER_FRAME
        chains.append(f"[{i}:v:0]fps={FPS},trim=end_frame={n},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[v{i}]")
        if info.has_audio:
            chains.append(
                f"[{i}:a:0]aresample={AUDIO_RATE}:async=1:first_pts=0,"
                f"aformat=sample_fmts=fltp:sample_rates={AUDIO_RATE}:channel_layouts=stereo,"
                f"apad=whole_len={s},atrim=end_sample={s},asetpts=PTS-STARTPTS[a{i}]"
            )
        else:
            chains.append(
                f"anullsrc=r={AUDIO_RATE}:cl=stereo,aformat=sample_fmts=fltp,"
                f"atrim=end_sample={s},asetpts=PTS-STARTPTS[a{i}]"
            )
        concat_in.append(f"[v{i}][a{i}]")
    chains.append(f"{''.join(concat_in)}concat=n={len(timeline)}:v=1:a=1[vcat][acat]")

    # Layers composited in order onto a black canvas.
    layers = spec.layers
    chains.append(f"[vcat]split={len(layers)}" + "".join(f"[src{j}]" for j in range(len(layers))))
    chains.append(f"color=c=black:s={width}x{height}:r={FPS},format=yuv420p[base]")
    below = "base"
    for j, layer in enumerate(layers):
        chain, x, y = _layer_chain(layer, info, width, height)
        chains.append(f"[src{j}]{chain}[lay{j}]")
        chains.append(f"[{below}][lay{j}]overlay=x={x}:y={y}:shortest=1[comp{j}]")
        below = f"comp{j}"
    text = f",{ASS_FILTER}" if needs_font(spec) else ""
    chains.append(f"[{below}]trim=end_frame={frames},setpts=PTS-STARTPTS,format=yuv420p{text},setsar=1[vout]")

    # Audio: gain, loudness, exact length.
    audio = []
    gain = spec.audio.source_gain_db
    if info.has_audio and gain != 0:
        audio.append(f"volume={gain:.3f}dB")
    if info.has_audio and spec.audio.normalize:
        audio.append(f"loudnorm=I={spec.output.target_lufs}:TP=-1:LRA=11,aresample={AUDIO_RATE},"
                     f"aformat=sample_fmts=fltp:channel_layouts=stereo,{NAN_TO_ZERO}")
    audio.append(f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=PTS-STARTPTS")
    chains.append(f"[acat]{','.join(audio)}[aout]")
    return ";".join(chains)


def build_command(spec: ClipSpec, source_path: Path, out_path: Path, info: MediaInfo) -> list[str]:
    graph = build_filter_graph(spec, info)
    src = f"file:{Path(source_path).resolve()}"
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    for ss, t in _segment_seeks(spec, info):
        argv += ["-ss", f"{ss:.6f}", "-t", f"{t:.6f}", "-i", src]
    argv += ["-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
             *VIDEO_ENCODE, *AUDIO_ENCODE,
             "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
             "-f", "mp4", f"file:{Path(out_path).resolve()}"]
    return argv


def _validate_output(path: Path, spec: ClipSpec, frames: int) -> None:
    try:
        info = probe(path, count_frames=True)
    except ProbeError as e:
        raise RenderError(f"rendered file does not probe: {e}") from e
    problems = []
    if info.video_codec != "h264":
        problems.append(f"video codec {info.video_codec}")
    if info.audio_codec != "aac":
        problems.append(f"audio codec {info.audio_codec}")
    if (info.width, info.height) != (spec.output.width, spec.output.height):
        problems.append(f"size {info.width}x{info.height}")
    if info.frame_rate != FPS:
        problems.append(f"frame rate {info.frame_rate}")
    if info.video_frames != frames:
        problems.append(f"{info.video_frames} frames, expected {frames}")
    if problems:
        raise RenderError("rendered file is invalid: " + "; ".join(problems))


def render(
    spec: ClipSpec,
    source_path: Path,
    work_dir: Path,
    *,
    timeout_s: float | None = None,
    cancel: threading.Event | None = None,
    pgid_file: Path | None = None,
    font_path: Path | None = None,
) -> RenderResult:
    """Render ``spec`` into ``work_dir/video.mp4`` (+ ``command.json``, and
    ``captions.ass`` when the spec draws captions or a hook line).

    The caller resolves the source asset (by ID and SHA-256) to ``source_path``
    and, when the spec draws text, its pinned font asset to ``font_path``;
    passes a fresh ``work_dir`` per render (tmp/{job_id}/) and moves the
    finished work_dir into place. The video is written to a
    partial name, probed (codec, size, 30 fps, exact frame count) and only then
    renamed; on any failure nothing is left in work_dir.

    ffmpeg runs in its own process group (``app.proc``); setting ``cancel``
    stops it and raises ``proc.Cancelled``.
    """
    source_path = Path(source_path)
    if not source_path.is_file():
        raise RenderError(f"source asset {spec.source.asset_id!r} is missing: {source_path}")
    try:
        info = probe(source_path)
    except ProbeError as e:
        raise RenderError(str(e)) from e

    ass_text = None
    if needs_font(spec):
        ass_text = compile_ass(spec, _check_font(spec, font_path))

    work_dir = Path(work_dir)
    partial = work_dir / "video.partial.mp4"
    final = work_dir / "video.mp4"
    command_path = work_dir / "command.json"
    ass_path = work_dir / ASS_FILENAME
    fonts_dir = work_dir / FONTS_DIRNAME
    argv = build_command(spec, source_path, partial, info)  # raises before touching work_dir
    frames = total_frames(spec.timeline())
    if timeout_s is None:
        timeout_s = 120 + 20 * frames / FPS

    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        if ass_text is not None:
            _write_synced(ass_path, ass_text)
            # libass loads every file in fontsdir: start empty, hold only the pinned font.
            shutil.rmtree(fonts_dir, ignore_errors=True)
            fonts_dir.mkdir()
            font_copy = fonts_dir / f"font{Path(font_path).suffix.lower()}"
            shutil.copyfile(font_path, font_copy)
            if sha256_file(font_copy) != spec.captions.style.font_sha256:
                raise RenderError(f"font asset {spec.captions.style.font_asset_id!r} changed while being copied")
        try:
            res = proc.run(argv, timeout_s=timeout_s, cancel=cancel, pgid_file=pgid_file, cwd=work_dir)
        except proc.Timeout as e:
            raise RenderError(f"ffmpeg timed out after {timeout_s:.0f} s") from e
        if res.returncode != 0:
            raise RenderError(f"ffmpeg failed ({res.returncode}): {res.stderr.strip()[-2000:]}")
        _validate_output(partial, spec, frames)
        with open(partial, "rb") as f:
            os.fsync(f.fileno())
        _write_synced(command_path, json.dumps({"argv": argv, "cwd": "."}, indent=2))
        os.replace(partial, final)
        dir_fd = os.open(work_dir, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        # Only this attempt's files; never a previously published video or command.
        for p in (partial, work_dir / "command.json.partial", work_dir / (ASS_FILENAME + ".partial"), ass_path):
            p.unlink(missing_ok=True)
        raise
    finally:
        # The font copy is only for this ffmpeg run; the asset stays in the library.
        shutil.rmtree(fonts_dir, ignore_errors=True)
    return RenderResult(video_path=final, command_path=command_path, argv=argv, frames=frames)


def _write_synced(path: Path, content: str) -> None:
    partial = path.with_name(path.name + ".partial")
    with open(partial, "w", encoding="utf-8") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(partial, path)


def _check_font(spec: ClipSpec, font_path: Path | None):
    """The pinned font's info, after checking the file is the one the spec pins."""
    style = spec.captions.style
    if font_path is None:
        raise RenderError(f"spec draws text but font asset {style.font_asset_id!r} was not supplied")
    font_path = Path(font_path)
    if not font_path.is_file():
        raise RenderError(f"font asset {style.font_asset_id!r} is missing: {font_path}")
    if sha256_file(font_path) != style.font_sha256:
        raise RenderError(f"font asset {style.font_asset_id!r} does not match the spec's font_sha256")
    try:
        return read_font_info(font_path)
    except FontError as e:
        raise RenderError(f"font asset {style.font_asset_id!r}: {e}") from e
