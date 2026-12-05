"""Manual-mode pipeline stages after ingest (docs/SPEC.md "Architecture > Pipeline order").

``transcribe`` (one job per generation, pipeline step 4)
    Merges ±60 s windows around the clips' intervals and hands them to a
    :class:`Transcriber`. The windowed ASR implementation belongs to W2-A2
    (backend not chosen yet), so the default transcriber reports every window
    as failed with a clear message: clips still render, without captions and
    with the ``asr_failed`` warning (ASR failure is a warning, not a crash).
    The transcript is written as a ``words`` asset under
    ``media/{vod}/derived/{input_hash}/``; a complete transcript with the same
    input hash is reused. Then one ``package`` job per clip is queued.

``package`` (one job per clip, pipeline steps 6-8)
    Finds a fetched video asset that covers the interval, or fetches a
    section padded by 5 s through a :class:`VideoFetcher` (default: yt-dlp
    ``--download-sections``). Decides the layout from the generation's
    profile, builds ClipSpec revision 1 (:mod:`app.packager`) and commits
    the section asset, the spec, the render job and the clip's warnings
    together with the job's success. A failure fails only this clip.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from pydantic import ValidationError
from sqlmodel import Session, select

from app import generations, jobs, media, proc
from app.caption_words import FailedWindow, Transcript, Window
from app.files import fsync_dir, fsync_file, resolve_data_path, sha256_file, write_synced
from app.fonts import SYSTEM_FONT, FontError, install_font
from app.jobs import NewJob, Outcome
from app.layout import decide_layout
from app.models import Asset, Clip, Generation, Job, StreamerProfile, Vod, new_id
from app.packager import PinnedFont, PinnedSource, package
from app.worker import JobContext, JobError

ASR_PAD_MS = 60_000
SECTION_PAD_MS = 5_000
WORDS_SCHEMA_VERSION = 1
VIDEO_KINDS = ("source", "section")
HALF_FRAME_MS = 17
DEFAULT_SECTION_KBPS = 8000  # 1080p60 measured ~6 Mbps in W1-X1; estimate high
NO_ASR_MESSAGE = "No ASR backend is set up yet (W2-A2), so there is no transcript."


# --- transcription --------------------------------------------------------

def merge_windows(intervals: list[tuple[int, int]], duration_ms: int | None, pad_ms: int = ASR_PAD_MS) -> list[tuple[int, int]]:
    """±pad around each interval, clamped to the VOD, overlapping windows merged."""
    hi = duration_ms if duration_ms else None
    padded = sorted((max(0, a - pad_ms), min(hi, b + pad_ms) if hi else b + pad_ms) for a, b in intervals)
    out: list[list[int]] = []
    for a, b in padded:
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


class Transcriber(Protocol):
    def identity(self) -> dict[str, Any]:
        """What the cached transcript depends on (backend, model, version, language)."""
        ...

    def transcribe(self, ctx: JobContext, audio_path: Path, windows: list[tuple[int, int]]) -> Transcript:
        """Words in VOD time for each window; a window that fails goes in ``Transcript.failed``."""
        ...


class NoAsr:
    """Until W2-A2 picks a backend: every window fails, honestly labelled."""

    def identity(self) -> dict[str, Any]:
        return {"backend": "none"}

    def transcribe(self, ctx: JobContext, audio_path: Path, windows: list[tuple[int, int]]) -> Transcript:
        return Transcript(windows=(), words=(),
                          failed=tuple(FailedWindow(start_ms=a, end_ms=b, error=NO_ASR_MESSAGE) for a, b in windows))


def _canonical_hash(data: dict[str, Any]) -> str:
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def load_transcript(data_dir: Path, asset: Asset | None) -> Transcript:
    if asset is None:
        return Transcript(windows=(), words=())
    path = resolve_data_path(data_dir, asset.relative_path)
    if not path.is_file() or sha256_file(path) != asset.sha256:
        raise JobError("words_missing", f"transcript asset {asset.id} is missing or changed")
    raw = json.loads(path.read_text())
    return Transcript.model_validate(raw["transcript"])


class TranscribeStage:
    def __init__(self, transcriber: Transcriber | None = None) -> None:
        self.transcriber = transcriber or NoAsr()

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
        input_hash = _canonical_hash({"stage": "asr", "schema_version": WORDS_SCHEMA_VERSION, "audio_sha256": audio_sha,
                                      "windows": windows, "transcriber": self.transcriber.identity()})
        cached = self._cached(ctx, input_hash)
        new_asset: tuple[str, str, str, int, dict] | None = None
        if cached is not None:
            words_asset_id = cached
        else:
            audio_path = resolve_data_path(ctx.data_dir, audio_rel)
            if not audio_path.is_file():
                raise JobError("audio_missing", f"audio file is missing: {audio_rel}")
            try:
                transcript = self.transcriber.transcribe(ctx, audio_path, windows)
            except proc.Cancelled:
                raise
            except Exception as e:  # ASR failure is a warning, not a crash: clips render without captions
                error = f"ASR failed: {type(e).__name__}: {e}"[:2_000]
                transcript = Transcript(windows=(), words=(), failed=tuple(
                    FailedWindow(start_ms=a, end_ms=b, error=error) for a, b in windows))
            words_asset_id = new_id("ast")
            rel = PurePosixPath("media", vod_id, "derived", input_hash, f"words_{words_asset_id}.json")
            tmp = ctx.tmp_dir / "words.json"
            write_synced(tmp, json.dumps({"schema_version": WORDS_SCHEMA_VERSION, "input_hash": input_hash,
                                          "transcript": transcript.model_dump(mode="json")}, ensure_ascii=False))
            meta = {"input_hash": input_hash, "complete": not transcript.failed,
                    "windows": len(windows), "failed": len(transcript.failed), "words": len(transcript.words),
                    "transcriber": self.transcriber.identity()}
            sha, size = sha256_file(tmp), tmp.stat().st_size
            if ctx.cancel.is_set():
                raise proc.Cancelled("cancelled before publish")
            dst = ctx.data_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, dst)
            fsync_dir(dst.parent)
            new_asset = (words_asset_id, str(rel), sha, size, meta)

        def apply(s: Session) -> None:
            if new_asset is not None:
                aid, rel_path, sha, size, meta = new_asset
                s.add(Asset(id=aid, vod_id=vod_id, kind="words", relative_path=rel_path, sha256=sha,
                            size_bytes=size, metadata_json=json.dumps(meta, sort_keys=True)))
                s.flush()
            g = s.get(Generation, gen_id, populate_existing=True)
            sel = generations.selection(g)
            sel["words_asset_id"] = words_asset_id
            g.selection_json = json.dumps(sel, sort_keys=True)
            s.add(g)

        next_jobs = [NewJob(stage="package", run_key=generations.package_run_key(i["clip_id"]),
                            generation_id=gen_id, vod_id=vod_id, clip_id=i["clip_id"])
                     for i in items if i["clip_id"] in clip_ids]
        return Outcome(apply=apply, next_jobs=next_jobs)

    @staticmethod
    def _cached(ctx: JobContext, input_hash: str) -> str | None:
        """A complete transcript with this input hash whose row and file agree."""
        with ctx.session() as s:
            rows = s.exec(select(Asset).where(Asset.kind == "words", Asset.state == "ready",
                                              Asset.relative_path.contains(f"/derived/{input_hash}/"))).all()
            for a in rows:
                meta = json.loads(a.metadata_json or "{}")
                if meta.get("input_hash") != input_hash or not meta.get("complete"):
                    continue
                path = resolve_data_path(ctx.data_dir, a.relative_path)
                if path.is_file() and path.stat().st_size == a.size_bytes and sha256_file(path) == a.sha256:
                    return a.id
        return None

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

    def covers(self, start_ms: int, end_ms: int) -> bool:
        lo = self.offset_ms + self.meta["video_start_ms"]
        hi = self.offset_ms + self.meta["video_end_ms"]
        return lo <= start_ms + HALF_FRAME_MS and end_ms <= hi + HALF_FRAME_MS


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


class PackageStage:
    def __init__(self, *, fetcher: VideoFetcher | None = None, font_path: Path = SYSTEM_FONT) -> None:
        self.fetcher = fetcher or YtDlpSections()
        self.font_path = font_path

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
            words_id = generations.selection(gen).get("words_asset_id")
            words_asset = s.get(Asset, words_id) if words_id else None
            videos = [_Video(a.id, a.sha256, a.offset_ms or 0, json.loads(a.metadata_json or "{}"))
                      for a in s.exec(select(Asset).where(Asset.vod_id == vod.id, Asset.kind.in_(VIDEO_KINDS),
                                                          Asset.state == "ready")
                                      .order_by(Asset.offset_ms, Asset.id)).all()]
            font_asset = s.exec(select(Asset).where(Asset.kind == "font", Asset.state == "ready")
                                .order_by(Asset.id)).first()
            if font_asset is None:
                try:
                    font_asset = install_font(s, ctx.data_dir, self.font_path)
                except (FontError, OSError) as e:
                    raise JobError("font_missing", f"no caption font installed and {self.font_path} failed: {e}") from e
            font = PinnedFont(font_asset.id, font_asset.sha256)
            credit = profile.credit if profile is not None else ""
            vod_id, vod_duration = vod.id, vod.duration_ms
            gen_id = gen.id

        start_ms, end_ms = int(item["start_ms"]), int(item["end_ms"])
        if vod_duration and end_ms > vod_duration:
            raise JobError("interval_out_of_range",
                           f"interval ends at {end_ms} ms, past the VOD's end ({vod_duration} ms)")

        video = next((v for v in videos if {"video_start_ms", "video_end_ms", "width", "height", "duration_ms"}
                      <= v.meta.keys() and v.covers(start_ms, end_ms)), None)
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
        decision = decide_layout(profile, source.width, source.height)
        transcript = load_transcript(ctx.data_dir, words_asset)
        try:
            packaged = package(clip_id=clip_id, source=source, start_ms=start_ms, end_ms=end_ms, decision=decision,
                               transcript=transcript, font=font, hook_text=item.get("hook_text"), credit=credit)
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

        def apply(s: Session) -> None:
            if publish is not None:
                s.add(publish[2])
                s.flush()
            c = s.get(Clip, clip_id, populate_existing=True)
            c.warnings_json = json.dumps(warnings, sort_keys=True)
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
