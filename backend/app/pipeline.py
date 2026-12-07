"""Manual-mode pipeline stages after ingest (docs/SPEC.md "Architecture > Pipeline order").

``transcribe`` (one job per generation, pipeline step 4)
    Merges ±60 s windows around the clips' intervals and hands them to a
    :class:`Transcriber`. The default is :class:`WindowsTranscriber` over
    whisper.cpp (W2-A2): each window is cut to its own 16 kHz WAV and
    transcribed alone. A window whose ASR fails is marked failed; its clips
    render without captions and with the ``asr_failed`` warning (ASR failure
    is a warning, not a crash).
    Each window's transcript is its own ``words`` asset under
    ``media/{vod}/derived/{input_hash}/`` (:func:`transcribe_windows`, shared
    with auto mode); a complete transcript of the same window is reused.
    Then one ``package`` job per clip is queued.

``package`` (one job per clip, pipeline steps 6-8)
    Finds a fetched video asset that covers the interval, or fetches a
    section padded by 5 s through a :class:`VideoFetcher` (default: yt-dlp
    ``--download-sections``). Trims up to 1 s of silence per edge
    (:mod:`app.edgetrim`; the decision is stored as ``layout_json.edge_trim``),
    decides the layout from the generation's profile, builds ClipSpec revision 1 (:mod:`app.packager`) and commits
    the section asset, the spec, the render job and the clip's warnings
    together with the job's success. A failure fails only this clip.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import wave
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from pydantic import ValidationError
from sqlmodel import Session, select

from app import edgetrim, facecheck, generations, jobs, media, proc
from app.facecheck import FaceDetector
from app.analysis.asr import AsrBackend, AsrError, WhisperCppAsr, drop_window_tail
from app.analysis.select import ASR_PAD_MS, MIN_LEN_MS, merge_windows  # noqa: F401  (shared with auto mode)
from app.caption_words import FailedWindow, Transcript, Window
from app.files import fsync_dir, fsync_file, resolve_data_path, sha256_file, write_synced
from app.fonts import SYSTEM_FONT, FontError, install_font
from app.jobs import NewJob, Outcome
from app.layout import decide_layout
from app.models import Asset, Clip, Generation, Job, StreamerProfile, Vod, new_id
from app.packager import PinnedFont, PinnedSource, highlight_setting, package
from app.worker import JobContext, JobError, disk_full_error, is_disk_full

SECTION_PAD_MS = 5_000
WORDS_SCHEMA_VERSION = 2  # 2: one words asset per ASR window (was one per window set)
VIDEO_KINDS = ("source", "section")
HALF_FRAME_MS = 17
VOD_END_SLACK_MS = 1_000  # a clip ending this close to the VOD end may be cut to where the video stops
END_CLAMPED = "end_clamped"
DEFAULT_SECTION_KBPS = 8000  # 1080p60 measured ~6 Mbps in W1-X1; estimate high
NO_ASR_MESSAGE = "No ASR backend is set up, so there is no transcript."
WINDOW_CUT_TIMEOUT_S = 300
WINDOW_SHORT_MS = 1_000  # a cut this much shorter than its window is missing audio, not silent
NOT_COVERED = "ASR returned nothing for this part of the window"


# --- transcription --------------------------------------------------------

class Transcriber(Protocol):
    def identity(self) -> dict[str, Any]:
        """What the cached transcript depends on (backend, model, version, language)."""
        ...

    def transcribe(self, ctx: JobContext, audio_path: Path, windows: list[tuple[int, int]], *,
                   duration_ms: int) -> Transcript:
        """Words in VOD time for each window; a window that fails goes in ``Transcript.failed``.

        ``duration_ms`` is the VOD's length (a window ending there is not cut off).
        """
        ...


class NoAsr:
    """No ASR: every window fails, honestly labelled."""

    def identity(self) -> dict[str, Any]:
        return {"backend": "none"}

    def transcribe(self, ctx: JobContext, audio_path: Path, windows: list[tuple[int, int]], *,
                   duration_ms: int) -> Transcript:
        return Transcript(windows=(), words=(),
                          failed=tuple(FailedWindow(start_ms=a, end_ms=b, error=NO_ASR_MESSAGE) for a, b in windows))



class WindowsTranscriber:
    """Windows-only transcription (docs/SPEC.md "Transcribe"): one ASR call per window.

    Each window ``[a, b)`` of the VOD audio is cut by ffmpeg to a 16 kHz mono
    WAV in the job's tmp dir and transcribed alone. Words in the window's last
    500 ms are dropped unless it ends at the VOD end (:func:`drop_window_tail`),
    then moved to VOD time. A window whose cut or ASR fails is marked failed
    and the others go on.
    """

    def __init__(self, backend: AsrBackend) -> None:
        self.backend = backend

    def identity(self) -> dict[str, Any]:
        ident = getattr(self.backend, "identity", None)
        return dict(ident()) if callable(ident) else {"backend": self.backend.name, "model": self.backend.model}

    def transcribe(self, ctx: JobContext, audio_path: Path, windows: list[tuple[int, int]], *,
                   duration_ms: int) -> Transcript:
        language = getattr(self.backend, "language", None)
        done, failed = [], []
        for i, (a, b) in enumerate(windows):
            wav = ctx.tmp_dir / f"asr_window_{i}.wav"
            try:
                file_ms = cut_window(ctx, audio_path, a, b, wav)
                res = self.backend.transcribe(wav, duration_ms=file_ms, language=language, cancel=ctx.cancel)
            except AsrError as e:
                failed.append((a, b, str(e) or "ASR failed"))
                continue
            finally:
                wav.unlink(missing_ok=True)
            done.append((a, b, drop_window_tail(res, window_ms=b - a, at_vod_end=b >= duration_ms)))
        return Transcript.from_windows(done, failed=failed)


def cut_window(ctx: JobContext, audio_path: Path, start_ms: int, end_ms: int, dst: Path) -> int:
    """VOD audio ``[start_ms, end_ms)`` as 16 kHz mono 16-bit WAV; returns the file's length in ms.

    ffmpeg writes an empty file, without an error, when the window is past the
    audio's end; that must fail the window, never read as confirmed silence.
    """
    res = ctx.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start_ms / 1000:.3f}",
                   "-t", f"{(end_ms - start_ms) / 1000:.3f}", "-i", f"file:{audio_path}", "-map", "0:a:0",
                   "-vn", "-sn", "-dn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", f"file:{dst}"],
                  timeout_s=WINDOW_CUT_TIMEOUT_S)
    if res.returncode != 0 and proc.says_disk_full(res.stderr):
        # Not an ASR failure: a full disk must stop the job, not cache a captionless window.
        raise disk_full_error("transcribe", f"cutting the ASR window: {res.stderr.strip()[-300:]}")
    if res.returncode != 0 or not dst.is_file():
        raise AsrError(f"could not cut the ASR window: {res.stderr.strip()[-500:]}")
    try:
        with wave.open(str(dst)) as w:
            file_ms = w.getnframes() * 1000 // w.getframerate()
    except (wave.Error, EOFError) as e:
        raise AsrError(f"cut ASR window is not a valid WAV: {e}") from e
    if file_ms < end_ms - start_ms - WINDOW_SHORT_MS:
        raise AsrError(f"audio for window [{start_ms}, {end_ms}) ms is only {file_ms} ms long")
    return file_ms


_default_lock = threading.Lock()
_default: Transcriber | None = None


def default_transcriber() -> Transcriber:
    """whisper.cpp large-v3-turbo over windows, shared by every stage so the model loads once."""
    global _default
    with _default_lock:
        if _default is None:
            _default = WindowsTranscriber(WhisperCppAsr.from_env())
        return _default

def canonical_hash(data: dict[str, Any]) -> str:
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def cached_asset(ctx: JobContext, kind: str, input_hash: str, *, complete_only: bool = False) -> Asset | None:
    """A ready ``kind`` asset under ``derived/{input_hash}/`` whose DB row, metadata and file agree."""
    with ctx.session() as s:
        rows = s.exec(select(Asset).where(Asset.kind == kind, Asset.state == "ready",
                                          Asset.relative_path.contains(f"/derived/{input_hash}/"))
                      .order_by(Asset.id)).all()
        for a in rows:
            meta = json.loads(a.metadata_json or "{}")
            if meta.get("input_hash") != input_hash or (complete_only and not meta.get("complete")):
                continue
            path = resolve_data_path(ctx.data_dir, a.relative_path)
            if path.is_file() and path.stat().st_size == a.size_bytes and sha256_file(path) == a.sha256:
                s.expunge(a)
                return a
    return None


@dataclass(frozen=True, slots=True)
class NewAsset:
    """A file already renamed into media/; its row is written with the job's success."""

    id: str
    vod_id: str
    kind: str
    relative_path: str
    sha256: str
    size_bytes: int
    meta: dict[str, Any]

    def row(self) -> Asset:
        return Asset(id=self.id, vod_id=self.vod_id, kind=self.kind, relative_path=self.relative_path,
                     sha256=self.sha256, size_bytes=self.size_bytes, metadata_json=json.dumps(self.meta, sort_keys=True))


def publish_derived(ctx: JobContext, tmp: Path, *, vod_id: str, kind: str, input_hash: str,
                    meta: dict[str, Any]) -> NewAsset:
    """Rename a finished temp file into ``media/{vod}/derived/{input_hash}/``. The row is the caller's."""
    asset_id = new_id("ast")
    rel = PurePosixPath("media", vod_id, "derived", input_hash, f"{kind}_{asset_id}.json")
    sha, size = sha256_file(tmp), tmp.stat().st_size
    if ctx.cancel.is_set():
        raise proc.Cancelled("cancelled before publish")
    dst = ctx.data_dir / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, dst)
    fsync_dir(dst.parent)
    return NewAsset(asset_id, vod_id, kind, str(rel), sha, size, {"input_hash": input_hash, **meta})


def load_transcript(data_dir: Path, asset: Asset | None) -> Transcript:
    if asset is None:
        return Transcript(windows=(), words=())
    path = resolve_data_path(data_dir, asset.relative_path)
    if not path.is_file() or sha256_file(path) != asset.sha256:
        raise JobError("words_missing", f"transcript asset {asset.id} is missing or changed")
    raw = json.loads(path.read_text())
    return Transcript.model_validate(raw["transcript"])


def merge_transcripts(parts: list[Transcript]) -> Transcript:
    """Transcripts of separate (non-overlapping) ASR windows as one."""
    return Transcript(windows=tuple(sorted((w for t in parts for w in t.windows), key=lambda w: w.start_ms)),
                      words=tuple(sorted((w for t in parts for w in t.words), key=lambda w: (w.start_ms, w.end_ms))),
                      failed=tuple(sorted((w for t in parts for w in t.failed), key=lambda w: w.start_ms)))


def _part_of(t: Transcript, a: int, b: int) -> Transcript:
    """The part of ``t`` inside window ``[a, b)``.

    Any stretch of the window ASR said nothing about (neither transcribed nor
    failed) is added as failed, so a partly covered window is never cached
    as complete.
    """
    windows = tuple(w for w in t.windows if a <= w.start_ms and w.end_ms <= b)
    failed = [w for w in t.failed if a <= w.start_ms and w.end_ms <= b]
    words = tuple(w for w in t.words if any(x.start_ms <= w.start_ms and w.end_ms <= x.end_ms for x in windows))
    pos = a
    for x in sorted((*windows, *failed), key=lambda x: x.start_ms):
        if x.start_ms > pos:
            failed.append(FailedWindow(start_ms=pos, end_ms=x.start_ms, error=NOT_COVERED))
        pos = max(pos, x.end_ms)
    if pos < b:
        failed.append(FailedWindow(start_ms=pos, end_ms=b, error=NOT_COVERED))
    return Transcript(windows=windows, words=words, failed=tuple(sorted(failed, key=lambda x: x.start_ms)))


@dataclass(frozen=True, slots=True)
class WindowsResult:
    transcript: Transcript
    asset_ids: list[str]  # one words asset per window, in window order
    new_assets: list[NewAsset]
    transcribed: list[tuple[int, int]]  # windows ASR actually ran on (not cached)


def transcribe_windows(ctx: JobContext, transcriber: Transcriber, *, vod_id: str, audio_rel: str, audio_sha: str,
                       windows: list[tuple[int, int]], duration_ms: int) -> WindowsResult:
    """ASR on ``windows`` with one cached ``words`` asset per window (docs/SPEC.md "Cache keys").

    A window whose complete transcript is cached (same audio, window and
    transcriber) is reused; ASR runs once, on the others only. A failed
    window is stored, so its clips say why they have no captions, but never
    reused. An ASR crash fails every window it was given (a warning, not a
    crash). Files are published here; the caller writes the rows with its
    success.
    """
    identity = transcriber.identity()
    keys = {w: canonical_hash({"stage": "asr", "schema_version": WORDS_SCHEMA_VERSION, "audio_sha256": audio_sha,
                               "window": list(w), "transcriber": identity}) for w in windows}
    found: dict[tuple[int, int], Asset] = {}
    for w in windows:
        a = cached_asset(ctx, "words", keys[w], complete_only=True)
        if a is not None:
            found[w] = a
    missing = [w for w in windows if w not in found]
    fresh: Transcript | None = None
    if missing:
        audio_path = resolve_data_path(ctx.data_dir, audio_rel)
        # The result is cached under audio_sha: the file must be those bytes.
        if not audio_path.is_file() or sha256_file(audio_path) != audio_sha:
            raise JobError("audio_missing", f"audio file is missing or changed: {audio_rel}")
        try:
            fresh = transcriber.transcribe(ctx, audio_path, missing, duration_ms=duration_ms)
        except proc.Cancelled:
            raise
        except Exception as e:  # ASR failure is a warning, not a crash: clips render without captions
            if is_disk_full(e) or (isinstance(e, JobError) and e.code == "disk_full"):
                raise  # a full disk is not an ASR failure; it waits for you
            error = f"ASR failed: {type(e).__name__}: {e}"[:2_000]
            fresh = Transcript(windows=(), words=(), failed=tuple(
                FailedWindow(start_ms=a, end_ms=b, error=error) for a, b in missing))
        for x in (*fresh.windows, *fresh.failed):
            if not any(a <= x.start_ms and x.end_ms <= b for a, b in missing):
                raise JobError("asr_invalid", f"ASR returned window [{x.start_ms}, {x.end_ms}) it was not asked for")

    parts: list[Transcript] = []
    asset_ids: list[str] = []
    new_assets: list[NewAsset] = []
    for i, w in enumerate(windows):
        if w in found:
            part = load_transcript(ctx.data_dir, found[w])
            asset_ids.append(found[w].id)
        else:
            assert fresh is not None
            part = _part_of(fresh, *w)
            tmp = ctx.tmp_dir / f"words_{i}.json"
            write_synced(tmp, json.dumps({"schema_version": WORDS_SCHEMA_VERSION, "input_hash": keys[w],
                                          "window": list(w), "transcript": part.model_dump(mode="json")},
                                         ensure_ascii=False))
            new = publish_derived(ctx, tmp, vod_id=vod_id, kind="words", input_hash=keys[w], meta={
                "complete": not part.failed, "window": list(w), "failed": len(part.failed),
                "words": len(part.words), "transcriber": identity})
            new_assets.append(new)
            asset_ids.append(new.id)
        parts.append(part)
    return WindowsResult(merge_transcripts(parts), asset_ids, new_assets, missing)


class TranscribeStage:
    def __init__(self, transcriber: Transcriber | None = None) -> None:
        self.transcriber = transcriber or default_transcriber()

    def run(self, ctx: JobContext) -> Outcome:
        with ctx.session() as s:
            gen = s.get(Generation, ctx.job.generation_id) if ctx.job.generation_id else None
            if gen is None:
                raise JobError("generation_missing", f"job {ctx.job.id} has no generation")
            vod = s.get(Vod, gen.vod_id)
            if vod is None or vod.state != "ready":
                raise JobError("vod_not_ready", f"VOD {gen.vod_id} is not ingested")
            audio = s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind == "audio",
                                               Asset.state == "ready")).first()
            if audio is None:
                raise JobError("audio_missing", f"VOD {vod.id} has no ready audio asset")
            if gen.state == "queued":
                gen.state = "running"
                s.add(gen)
                s.commit()
            items = generations.selection(gen)["clips"]
            gen_id, vod_id, duration_ms = gen.id, vod.id, vod.duration_ms
            audio_rel, audio_sha = audio.relative_path, audio.sha256
            clip_ids = [c.id for c in s.exec(select(Clip).where(Clip.generation_id == gen.id)).all()]

        windows = merge_windows([(i["start_ms"], i["end_ms"]) for i in items], duration_ms)
        res = transcribe_windows(ctx, self.transcriber, vod_id=vod_id, audio_rel=audio_rel, audio_sha=audio_sha,
                                 windows=windows, duration_ms=duration_ms)

        def apply(s: Session) -> None:
            for new in res.new_assets:
                s.add(new.row())
            s.flush()
            g = s.get(Generation, gen_id, populate_existing=True)
            sel = generations.selection(g)
            sel["words_asset_ids"] = res.asset_ids
            g.selection_json = json.dumps(sel, sort_keys=True)
            s.add(g)

        next_jobs = [NewJob(stage="package", run_key=generations.package_run_key(i["clip_id"]),
                            generation_id=gen_id, vod_id=vod_id, clip_id=i["clip_id"])
                     for i in items if i["clip_id"] in clip_ids]
        return Outcome(apply=apply, next_jobs=next_jobs)

    def on_end(self, session: Session, job: Job, status: str) -> None:
        if status != "retrying":
            generations.fail_unstarted_clips(session, job.generation_id, status)


# --- video fetch ----------------------------------------------------------

class VideoFetcher(Protocol):
    def fetch(self, ctx: JobContext, vod: Vod, start_ms: int, end_ms: int, out_dir: Path) -> Path:
        """Download VOD ``[start_ms, end_ms)`` (whole seconds) into ``out_dir``; file pts are relative to ``start_ms``."""
        ...


def choose_video_format(info: media.VodInfo, max_height: int = 1080) -> dict[str, Any]:
    """The best rendition up to 1080p (Twitch's source is usually 1080p60)."""
    video = [f for f in info.formats if f.get("format_id") and f.get("vcodec") not in (None, "none")]

    def num(f: dict[str, Any], key: str) -> float:
        v = f.get(key)
        return float(v) if isinstance(v, (int, float)) else 0.0

    fits = [f for f in video if 0 < num(f, "height") <= max_height] or video
    if not fits:
        raise media.MediaError("no_video", "the VOD offers no video rendition")
    return max(fits, key=lambda f: (num(f, "height"), num(f, "fps"), num(f, "tbr")))


class YtDlpSections:
    """Section download (docs/SPEC.md "Section download experiment": the ingest default)."""

    def __init__(self, *, run: media.Runner | None = None, disk_reserve_bytes: int = media.DISK_RESERVE_BYTES) -> None:
        self._run = run
        self.disk_reserve_bytes = disk_reserve_bytes

    def fetch(self, ctx: JobContext, vod: Vod, start_ms: int, end_ms: int, out_dir: Path) -> Path:
        run = self._run or ctx.run
        vod_url = media.parse_twitch_vod_url(vod.source_url)
        info_path = out_dir / "info.json"
        info = media.fetch_vod_info(run, vod_url, info_path)
        fmt = choose_video_format(info)
        seconds = (end_ms - start_ms) / 1000
        tbr = fmt.get("tbr") if isinstance(fmt.get("tbr"), (int, float)) else DEFAULT_SECTION_KBPS
        media.check_disk(ctx.data_dir, int(2 * tbr * 1000 / 8 * seconds), self.disk_reserve_bytes)
        res = run([*media.YTDLP, "--load-info-json", str(info_path), "-f", str(fmt["format_id"]),
                   "--download-sections", f"*{start_ms // 1000}-{end_ms // 1000}",
                   "--no-simulate", "--print", "after_move:filepath",
                   "-o", str(out_dir / "section.%(ext)s")], timeout_s=300 + 4 * seconds)
        if res.returncode != 0 and proc.says_disk_full(res.stderr):
            raise media._ytdlp_error("section download", res)  # disk_full, not retried
        if res.returncode != 0:
            raise media.MediaError("download_failed", f"yt-dlp section download failed (exit {res.returncode}): "
                                                      f"{res.stderr.strip()[-800:]}", transient=True)
        lines = res.stdout.strip().splitlines()
        path = Path(lines[-1]).resolve() if lines else None
        if path is None or not path.is_relative_to(out_dir.resolve()) or not path.is_file():
            raise media.MediaError("download_failed", "yt-dlp did not report a section file", transient=True)
        return path


# --- packaging ------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Video:
    asset_id: str
    sha256: str
    offset_ms: int
    meta: dict[str, Any]
    relative_path: str = ""

    def covers(self, start_ms: int, end_ms: int) -> bool:
        lo = self.offset_ms + self.meta["video_start_ms"]
        hi = self.offset_ms + self.meta["video_end_ms"]
        return lo <= start_ms + HALF_FRAME_MS and end_ms <= hi + HALF_FRAME_MS

    def clamped_end(self, start_ms: int, end_ms: int, vod_duration: int | None) -> int | None:
        """Where the clip can end in this video when the VOD's video stops short of its end, else None.

        The VOD length is the probed audio's; Twitch video can stop a few
        hundred ms earlier (387 ms on 2949545691). A clip that ends within
        ``VOD_END_SLACK_MS`` of the VOD end may end where the video does, if
        the video covers its start and it stays at least ``MIN_LEN_MS`` long.
        """
        hi = self.offset_ms + self.meta["video_end_ms"]
        if (not vod_duration or end_ms < vod_duration - VOD_END_SLACK_MS or not hi < end_ms <= vod_duration
                or not self.covers(start_ms, hi) or hi - start_ms < MIN_LEN_MS):
            return None
        return hi


def video_meta(path: Path) -> dict[str, Any]:
    """Probe a fetched video: coded size and the file-time range of its video frames."""
    info = media.probe(path)
    if info.rotation or info.sar != 1:
        raise JobError("source_unsupported", f"video is rotated or has non-square pixels ({path.name})")
    return {"width": info.width, "height": info.height,
            "video_start_ms": math.ceil(info.video_start_s * 1000),
            "video_end_ms": math.floor(info.video_end_s * 1000),
            "duration_ms": math.ceil(max(info.video_end_s, info.duration_s) * 1000)}


def section_range(start_ms: int, end_ms: int, duration_ms: int | None) -> tuple[int, int]:
    """Padded by 5 s, in whole seconds (``--download-sections`` takes seconds), inside the VOD."""
    a = max(0, start_ms - SECTION_PAD_MS) // 1000 * 1000
    b = -(-(end_ms + SECTION_PAD_MS) // 1000) * 1000
    if duration_ms:
        b = min(b, -(-duration_ms // 1000) * 1000)
    return a, b


_DEFAULT_DETECTOR: Any = object()


class PackageStage:
    def __init__(self, *, fetcher: VideoFetcher | None = None, font_path: Path = SYSTEM_FONT,
                 face_detector: FaceDetector | None | Any = _DEFAULT_DETECTOR) -> None:
        """``face_detector``: None means no detector; by default the configured one is loaded on first use."""
        self.fetcher = fetcher or YtDlpSections()
        self.font_path = font_path
        self._detector = face_detector
        self._no_detector_reason = "No face detector."

    def _get_detector(self) -> FaceDetector | None:
        if self._detector is _DEFAULT_DETECTOR:
            try:
                self._detector = facecheck.default_detector()
            except facecheck.DetectorUnavailable as e:
                self._detector, self._no_detector_reason = None, str(e)
            except Exception as e:  # noqa: BLE001 - a broken detector install means safe fit, not a failed clip
                self._detector = None
                self._no_detector_reason = f"The face detector could not start: {type(e).__name__}: {e}"
        return self._detector

    def _face_check(self, ctx: JobContext, video_path: Path, source: PinnedSource, start_ms: int,
                    end_ms: int) -> facecheck.FaceCheck:
        """Face check on frames sampled from the clip (no profile only). Never fails the clip."""
        detector = self._get_detector()
        format_start_s = 0.0
        if detector is not None:
            try:
                format_start_s = media.probe(video_path).format_start_s
            except media.ProbeError as e:  # includes ProbeTimeout
                return facecheck.unavailable("face_check_failed", f"Could not probe the video for frames: {e}",
                                             facecheck.sample_times(start_ms, end_ms))
        return facecheck.run_face_check(
            detector, video_path, start_ms=start_ms, end_ms=end_ms, offset_ms=source.offset_ms,
            format_start_s=format_start_s, src_w=source.width, src_h=source.height,
            work_dir=ctx.tmp_dir / "faces", cancel=ctx.cancel, no_detector_reason=self._no_detector_reason)

    def run(self, ctx: JobContext) -> Outcome:
        try:
            return self._run(ctx)
        except media.UrlRejected as e:
            raise JobError("url_rejected", f"{e.code}: {e.message}") from e
        except media.MediaError as e:
            raise JobError(e.code, e.message, transient=e.transient) from e
        except media.ProbeTimeout as e:
            raise JobError("probe_timeout", str(e), transient=True) from e
        except media.ProbeError as e:
            raise JobError("video_invalid", str(e)) from e
        except proc.Timeout as e:
            raise JobError("timeout", str(e), transient=True) from e

    def _run(self, ctx: JobContext) -> Outcome:
        clip_id = ctx.job.clip_id
        with ctx.session() as s:
            clip = s.get(Clip, clip_id) if clip_id else None
            if clip is None:
                raise JobError("clip_missing", f"job {ctx.job.id} has no clip")
            gen = s.get(Generation, clip.generation_id)
            vod = s.get(Vod, gen.vod_id)
            item = generations.selection_item(gen, clip.id)
            if item is None:
                raise JobError("selection_missing", f"clip {clip.id} is not in its generation's selection")
            if clip.current_revision is not None:
                return Outcome()  # already packaged (spec revision exists)
            clip.status = "packaging"
            s.add(clip)
            generations.refresh_state(s, gen.id)
            s.commit()
            profile_id = generations.settings(gen).get("profile_id") or vod.profile_id
            profile = s.get(StreamerProfile, profile_id) if profile_id else None
            words_assets = []
            for words_id in generations.words_asset_ids(generations.selection(gen)):
                a = s.get(Asset, words_id)
                if a is None:
                    raise JobError("words_missing", f"transcript asset {words_id} has no row")
                words_assets.append(a)
            videos = [_Video(a.id, a.sha256, a.offset_ms or 0, json.loads(a.metadata_json or "{}"), a.relative_path)
                      for a in s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind.in_(VIDEO_KINDS),
                                                          Asset.state == "ready")
                                      .order_by(Asset.offset_ms, Asset.id)).all()]
            font_asset = s.exec(select(Asset).where(Asset.kind == "font", Asset.state == "ready")
                                .order_by(Asset.id)).first()
            if font_asset is None:
                try:
                    font_asset = install_font(s, ctx.data_dir, self.font_path)
                except (FontError, OSError) as e:
                    if is_disk_full(e):
                        raise disk_full_error("package", f"installing the caption font: {e}") from e
                    raise JobError("font_missing", f"no caption font installed and {self.font_path} failed: {e}") from e
            font = PinnedFont(font_asset.id, font_asset.sha256)
            credit = profile.credit if profile is not None else ""
            vod_id, vod_duration = vod.id, vod.duration_ms
            gen_id = gen.id

        start_ms, end_ms = int(item["start_ms"]), int(item["end_ms"])
        if vod_duration and end_ms > vod_duration:
            raise JobError("interval_out_of_range",
                           f"interval ends at {end_ms} ms, past the VOD's end ({vod_duration} ms)")

        usable = [v for v in videos if {"video_start_ms", "video_end_ms", "width", "height", "duration_ms"}
                  <= v.meta.keys()]
        video = next((v for v in usable if v.covers(start_ms, end_ms)), None)
        requested_end = end_ms
        if video is None:  # a section fetched before may already reach where the VOD's video stops
            video = next((v for v in usable if v.clamped_end(start_ms, end_ms, vod_duration) is not None), None)
            if video is not None:
                end_ms = video.clamped_end(start_ms, end_ms, vod_duration)  # type: ignore[assignment]
        publish: tuple[Path, PurePosixPath, Asset] | None = None
        if video is None:
            sec_start, sec_end = section_range(start_ms, end_ms, vod_duration)
            fetch_dir = ctx.tmp_dir / "fetch"
            fetch_dir.mkdir()
            with ctx.session() as s:
                vod_row = s.get(Vod, vod_id)
            path = self.fetcher.fetch(ctx, vod_row, sec_start, sec_end, fetch_dir)
            meta = video_meta(path) | {"requested_start_ms": sec_start, "requested_end_ms": sec_end}
            asset_id = new_id("ast")
            video = _Video(asset_id, sha256_file(path), sec_start, meta)
            if not video.covers(start_ms, end_ms) and (clamped := video.clamped_end(start_ms, end_ms,
                                                                                    vod_duration)) is not None:
                end_ms = clamped
            if not video.covers(start_ms, end_ms):
                raise JobError("section_short",
                               f"fetched section has video from {sec_start + meta['video_start_ms']} to "
                               f"{sec_start + meta['video_end_ms']} ms; the clip needs {start_ms}-{end_ms} ms")
            rel = PurePosixPath("media", vod_id, "source", f"{asset_id}{path.suffix.lower() or '.mp4'}")
            fsync_file(path)
            publish = (path, rel, Asset(id=asset_id, vod_id=vod_id, kind="section", relative_path=str(rel),
                                        sha256=video.sha256, size_bytes=path.stat().st_size, offset_ms=sec_start,
                                        metadata_json=json.dumps(meta, sort_keys=True)))

        source = PinnedSource(vod_id=vod_id, asset_id=video.asset_id, sha256=video.sha256, offset_ms=video.offset_ms,
                              duration_ms=video.meta["duration_ms"], width=video.meta["width"],
                              height=video.meta["height"])
        video_path = publish[0] if publish is not None else resolve_data_path(ctx.data_dir, video.relative_path)
        transcript = merge_transcripts([load_transcript(ctx.data_dir, a) for a in words_assets])
        trim = edgetrim.trim_clip(video_path, start_ms=start_ms, end_ms=end_ms, offset_ms=source.offset_ms,
                                  words=transcript.words,
                                  transcribed=[(w.start_ms, w.end_ms) for w in transcript.windows], work=ctx.tmp_dir / "edges", cancel=ctx.cancel)
        clip_start, clip_end = trim.start_ms, trim.end_ms
        face_check = None
        if profile is None:
            face_check = self._face_check(ctx, video_path, source, clip_start, clip_end)
        decision = decide_layout(profile, source.width, source.height, face_check=face_check)
        try:
            packaged = package(clip_id=clip_id, source=source, start_ms=clip_start, end_ms=clip_end, decision=decision,
                               transcript=transcript, font=font, hook_text=item.get("hook_text"), credit=credit,
                               highlight_words=highlight_setting())
        except ValidationError as e:
            raise JobError("spec_invalid", f"packaged spec is invalid: {e.errors()[0]['msg'] if e.errors() else e}") from e

        if ctx.cancel.is_set():
            raise proc.Cancelled("cancelled before publish")
        if publish is not None:
            src, rel, _ = publish
            dst = ctx.data_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
            fsync_dir(dst.parent)

        spec_data = packaged.spec.model_dump(mode="json")
        warnings = list(packaged.warnings)
        if end_ms < requested_end:
            warnings.append({"code": END_CLAMPED, "message": (
                f"The VOD's video stops {requested_end - end_ms} ms before its audio does, so this clip ends "
                f"{requested_end - end_ms} ms early, where the video ends.")})

        def apply(s: Session) -> None:
            if publish is not None:
                s.add(publish[2])
                s.flush()
            c = s.get(Clip, clip_id, populate_existing=True)
            c.warnings_json = json.dumps(warnings, sort_keys=True)
            c.layout_json = json.dumps(decision.as_json() | {"edge_trim": trim.as_json()}, sort_keys=True)
            s.add(c)
            s.flush()
            jobs.add_spec_revision(s, clip_id, spec_data, commit=False)
            generations.refresh_state(s, gen_id)

        return Outcome(apply=apply)

    def on_end(self, session: Session, job: Job, status: str) -> None:
        if status == "retrying" or job.clip_id is None:
            return
        clip = session.get(Clip, job.clip_id)
        if clip is not None and clip.current_revision is None and clip.status in ("queued", "packaging"):
            clip.status = "cancelled" if status == "cancelled" else "failed"
            session.add(clip)
            session.flush()
        generations.refresh_state(session, job.generation_id)
