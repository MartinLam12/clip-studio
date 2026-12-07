"""Media probing and ingest (ffprobe, ffmpeg and yt-dlp via argv, never a shell).

Ingest (docs/SPEC.md "Architecture > Pipeline order" step 1, "Security and
rights"): the URL must pass the Twitch allowlist before anything touches the
network; yt-dlp resolves it with cookies and config disabled and only the
Twitch VOD extractor enabled; the resolved URL must pass the allowlist again
(a redirect off the list is rejected) before the disk check and the download.
The download reuses the validated info JSON, so what was checked is what is
fetched. Chat comes from a pluggable source and may fail.

Section download lands here with "Fetch video" (Week 2 manual pipeline).
"""

from __future__ import annotations

import ipaddress
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from app import proc

PROBE_TIMEOUT_S = 120


class ProbeError(RuntimeError):
    """ffprobe failed or the file has no usable video stream."""


class ProbeTimeout(ProbeError):
    """ffprobe did not finish in time (worth retrying; the file may be fine)."""


@dataclass(frozen=True, slots=True)
class MediaInfo:
    width: int  # coded size of the first video stream
    height: int
    sar: Fraction  # sample aspect ratio; 1 means square pixels
    rotation: int  # degrees from the display matrix, 0 if none
    frame_rate: Fraction | None
    format_start_s: float  # container start (min over streams); ffmpeg -ss is relative to this
    video_start_s: float
    video_end_s: float  # last video timestamp + frame; container end if the stream has no duration
    duration_s: float
    video_codec: str
    audio_codec: str | None  # None means no audio stream
    video_frames: int | None  # decoded frame count, only with count_frames=True

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None


def _fraction(text: str | None) -> Fraction | None:
    if not text or text in ("0:1", "0/0", "N/A"):
        return None
    try:
        return Fraction(text.replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return None


def _float(text: str | None, default: float = 0.0) -> float:
    try:
        return float(text) if text not in (None, "N/A") else default
    except ValueError:
        return default


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list", []) or []:
        if "rotation" in side:
            return int(round(float(side["rotation"]))) % 360
    tag = (stream.get("tags") or {}).get("rotate")
    return int(tag) % 360 if tag else 0


def _ffprobe_json(path: Path, *, count_frames: bool, timeout_s: float) -> dict:
    argv = ["ffprobe", "-v", "error"]
    if count_frames:
        argv += ["-count_frames"]
    argv += ["-show_streams", "-show_format", "-of", "json", f"file:{Path(path).resolve()}"]
    try:
        res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as e:
        raise ProbeTimeout(f"ffprobe timed out after {timeout_s} s on {path}") from e
    if res.returncode != 0:
        raise ProbeError(f"ffprobe failed on {path}: {res.stderr.strip()[-500:]}")
    try:
        return json.loads(res.stdout or "{}")
    except ValueError as e:
        raise ProbeError(f"ffprobe printed invalid JSON for {path}") from e


def probe(path: Path, *, count_frames: bool = False, timeout_s: float = PROBE_TIMEOUT_S) -> MediaInfo:
    data = _ffprobe_json(path, count_frames=count_frames, timeout_s=timeout_s)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise ProbeError(f"{path} has no video stream")
    fmt = data.get("format", {})
    frames = video.get("nb_read_frames") if count_frames else None
    format_start = _float(fmt.get("start_time"))
    video_start = _float(video.get("start_time"), format_start)
    video_duration = _float(video.get("duration"), -1.0)
    video_end = video_start + video_duration if video_duration > 0 else format_start + _float(fmt.get("duration"))
    return MediaInfo(
        width=int(video["width"]),
        height=int(video["height"]),
        sar=_fraction(video.get("sample_aspect_ratio")) or Fraction(1),
        rotation=_rotation(video),
        frame_rate=_fraction(video.get("r_frame_rate")),
        format_start_s=format_start,
        video_start_s=video_start,
        video_end_s=video_end,
        duration_s=_float(fmt.get("duration")),
        video_codec=str(video.get("codec_name", "")),
        audio_codec=str(audio["codec_name"]) if audio is not None else None,
        video_frames=int(frames) if frames not in (None, "N/A") else None,
    )


@dataclass(frozen=True, slots=True)
class AudioInfo:
    codec: str
    sample_rate: int
    channels: int
    start_s: float
    duration_s: float


def probe_audio(path: Path, *, timeout_s: float = PROBE_TIMEOUT_S) -> AudioInfo:
    """The first audio stream of a file (video streams are ignored)."""
    data = _ffprobe_json(path, count_frames=False, timeout_s=timeout_s)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise ProbeError(f"{path} has no audio stream")
    fmt = data.get("format", {})
    duration = _float(audio.get("duration"), -1.0)
    if duration <= 0:
        duration = _float(fmt.get("duration"))
    return AudioInfo(
        codec=str(audio.get("codec_name", "")),
        sample_rate=int(_float(audio.get("sample_rate"))),
        channels=int(audio.get("channels") or 0),
        start_s=_float(audio.get("start_time"), _float(fmt.get("start_time"))),
        duration_s=duration,
    )


# Ingest -------------------------------------------------------------------


class MediaError(Exception):
    """An ingest step failed. ``transient`` errors are worth retrying."""

    def __init__(self, code: str, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.transient = transient


class UrlRejected(ValueError):
    """The source URL is not on the allowlist. Raised before any download."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


TWITCH_HOSTS = frozenset({"www.twitch.tv", "twitch.tv"})
_VOD_PATH = re.compile(r"/videos/([0-9]{1,20})/?")
MAX_URL_LEN = 2048


@dataclass(frozen=True, slots=True)
class TwitchVod:
    video_id: str  # digits only

    @property
    def canonical_url(self) -> str:
        return f"https://www.twitch.tv/videos/{self.video_id}"


def parse_twitch_vod_url(url: object) -> TwitchVod:
    """Allowlist check (docs/SPEC.md "Security and rights > URL ingestion").

    ``https`` only; host ``www.twitch.tv`` or ``twitch.tv``; path
    ``/videos/<digits>``; no credentials, IP literals or other ports. Query
    and fragment (e.g. ``?t=1h2m``) are ignored; callers use the canonical URL.
    """
    if not isinstance(url, str):
        raise UrlRejected("url_type", "source_url must be a string")
    if len(url) > MAX_URL_LEN:
        raise UrlRejected("url_too_long", f"source_url is longer than {MAX_URL_LEN} characters")
    if not url.isascii() or "\\" in url or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        raise UrlRejected("url_characters", "source_url has spaces, control, backslash or non-ASCII characters")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise UrlRejected("url_invalid", f"source_url is not a valid URL: {e}") from None
    if parts.scheme != "https":
        raise UrlRejected("url_scheme", "source_url must use https")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise UrlRejected("url_credentials", "source_url must not contain credentials")
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UrlRejected("url_ip_literal", "source_url must name twitch.tv, not an IP address")
    if host not in TWITCH_HOSTS:
        raise UrlRejected("url_host", f"host {host!r} is not www.twitch.tv or twitch.tv")
    if port not in (None, 443):
        raise UrlRejected("url_port", f"port {port} is not allowed")
    m = _VOD_PATH.fullmatch(parts.path)
    if m is None:
        raise UrlRejected("url_path", "source_url must be a Twitch VOD: /videos/<digits>")
    return TwitchVod(video_id=m.group(1).lstrip("0") or "0")  # /videos/0042 is VOD 42


# yt-dlp: no config files, no plugins, no cookies (file or browser), no cache,
# and only the Twitch VOD extractor, so nothing else can be resolved.
YTDLP = [
    sys.executable, "-m", "yt_dlp",
    "--ignore-config", "--no-plugin-dirs", "--no-cookies", "--no-cookies-from-browser", "--no-cache-dir",
    "--no-playlist", "--use-extractors", "twitch:vod", "--no-progress",
]
INFO_TIMEOUT_S = 180
AUDIO_ONLY_FORMAT = "Audio_Only"
UNFINISHED_LIVE_STATUSES = ("is_live", "is_upcoming", "post_live")
DEFAULT_AUDIO_KBPS = 160  # Twitch Audio_Only measured ~160 kbps in W1-X1
DEFAULT_VIDEO_KBPS = 1500
DISK_RESERVE_BYTES = 5 * 1024**3
PCM16K_BYTES_PER_S = 16_000 * 2  # 16 kHz mono s16, made later for ASR
CHAT_ALLOWANCE_BYTES = 64 * 1024**2

Runner = Callable[..., proc.Completed]  # run(argv, *, timeout_s=None)

_TRANSIENT_MARKERS = ("timed out", "timeout", "temporary failure", "connection reset", "connection refused",
                      "network is unreachable", "http error 429", "too many requests", "http error 5",
                      "remote end closed", "incompleteread")


def _ytdlp_error(step: str, res: proc.Completed) -> MediaError:
    tail = res.stderr.strip()[-800:]
    if proc.says_disk_full(tail):  # never retried by itself: it waits for you
        return MediaError("disk_full", f"the disk is full: yt-dlp {step} could not write (exit "
                                       f"{res.returncode}). Free some space, then retry. {tail}")
    transient = any(m in tail.lower() for m in _TRANSIENT_MARKERS)
    return MediaError("download_failed" if step == "download" else "source_unavailable",
                      f"yt-dlp {step} failed (exit {res.returncode}): {tail}", transient=transient)


@dataclass(frozen=True, slots=True)
class VodInfo:
    video_id: str
    duration_s: float
    live_status: str
    title: str
    formats: list[dict[str, Any]] = field(default_factory=list)


def check_resolved(info: dict[str, Any], vod: TwitchVod) -> None:
    """yt-dlp's resolved URLs must still be on the allowlist and name the same VOD.

    The twitch:vod extractor talks to Twitch's API rather than following the
    page URL, so the main guard is the canonical URL plus
    ``--use-extractors twitch:vod``; this check catches any other resolution
    (another extractor, another VOD, an off-list webpage URL).
    """
    if info.get("extractor_key") != "TwitchVod":
        raise UrlRejected("url_redirect", f"resolved by extractor {info.get('extractor_key')!r}, not TwitchVod")
    for key in ("webpage_url", "original_url"):
        value = info.get(key)
        if value is None:
            continue
        try:
            resolved = parse_twitch_vod_url(value)
        except UrlRejected as e:
            raise UrlRejected("url_redirect", f"resolved {key} is off the allowlist: {e.message}") from None
        if resolved.video_id != vod.video_id:
            raise UrlRejected("url_redirect", f"resolved {key} names VOD {resolved.video_id}, not {vod.video_id}")
    if str(info.get("id", "")).removeprefix("v") != vod.video_id:
        raise UrlRejected("url_redirect", f"resolved id {info.get('id')!r} is not VOD {vod.video_id}")


def fetch_vod_info(run: Runner, vod: TwitchVod, info_path: Path) -> VodInfo:
    """Resolve the VOD without downloading media; save the info JSON for the download."""
    res = run([*YTDLP, "--dump-single-json", "--", vod.canonical_url], timeout_s=INFO_TIMEOUT_S)
    if res.returncode != 0:
        raise _ytdlp_error("metadata", res)
    try:
        info = json.loads(res.stdout)
    except ValueError:
        raise MediaError("source_unavailable", "yt-dlp printed invalid JSON") from None
    if not isinstance(info, dict):
        raise MediaError("source_unavailable", "yt-dlp printed something other than one video")
    check_resolved(info, vod)
    # A still-live VOD would be recorded at 1x real time (W1-X1). yt-dlp leaves
    # live_status unset when a finished VOD has no preview thumbnail, so only
    # an explicit unfinished status (or is_live) is refused.
    live = str(info.get("live_status") or "")
    if live in UNFINISHED_LIVE_STATUSES or info.get("is_live") is True:
        raise MediaError("vod_live", f"VOD is {live or 'live'}; ingest it once the stream has ended")
    duration = info.get("duration")
    if not isinstance(duration, (int, float)) or duration <= 0:
        raise MediaError("source_unavailable", "yt-dlp reported no duration")
    info_path.write_text(res.stdout)
    formats = [f for f in info.get("formats") or [] if isinstance(f, dict)]
    return VodInfo(video_id=vod.video_id, duration_s=float(duration), live_status=live,
                   title=str(info.get("title") or ""), formats=formats)


@dataclass(frozen=True, slots=True)
class AudioChoice:
    format_id: str
    kind: str  # "audio_only", or "lowest_video" (audio extracted afterwards)
    est_bytes: int


def _est_bytes(fmt: dict[str, Any], duration_s: float, default_kbps: int) -> int:
    for key in ("filesize", "filesize_approx"):
        v = fmt.get(key)
        if isinstance(v, (int, float)) and v > 0:
            return int(v)
    tbr = fmt.get("tbr")
    kbps = tbr if isinstance(tbr, (int, float)) and tbr > 0 else default_kbps
    return int(kbps * 1000 / 8 * duration_s)


def choose_audio_format(info: VodInfo) -> AudioChoice:
    """``Audio_Only`` if Twitch offers it, else the lowest video rendition (pipeline step 1)."""
    formats = [f for f in info.formats if f.get("format_id")]
    audio = [f for f in formats if f["format_id"] == AUDIO_ONLY_FORMAT
             or (f.get("vcodec") == "none" and f.get("acodec") not in (None, "none"))]
    if audio:
        fmt = next((f for f in audio if f["format_id"] == AUDIO_ONLY_FORMAT), audio[0])
        return AudioChoice(str(fmt["format_id"]), "audio_only", _est_bytes(fmt, info.duration_s, DEFAULT_AUDIO_KBPS))
    video = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("acodec") != "none"]
    if not video:
        raise MediaError("no_audio", "the VOD offers no audio-only or video rendition")

    def rank(f: dict[str, Any]) -> tuple[float, float]:
        h, tbr = f.get("height"), f.get("tbr")
        return (h if isinstance(h, (int, float)) else float("inf"), tbr if isinstance(tbr, (int, float)) else 0.0)

    fmt = min(video, key=rank)
    return AudioChoice(str(fmt["format_id"]), "lowest_video", _est_bytes(fmt, info.duration_s, DEFAULT_VIDEO_KBPS))


def ingest_bytes_needed(info: VodInfo, choice: AudioChoice) -> int:
    """Download + remuxed copy, the 16 kHz PCM made for ASR later, and chat."""
    return 2 * choice.est_bytes + int(info.duration_s * PCM16K_BYTES_PER_S) + CHAT_ALLOWANCE_BYTES


def check_disk(path: Path, need_bytes: int, reserve_bytes: int = DISK_RESERVE_BYTES) -> None:
    """docs/SPEC.md "Disk": estimated need plus a 5 GB reserve, else a clear error."""
    free = shutil.disk_usage(path).free
    if free < need_bytes + reserve_bytes:
        gb = 1024**3
        raise MediaError("disk_space", f"not enough disk space: need about {need_bytes / gb:.2f} GB plus a "
                                       f"{reserve_bytes / gb:.0f} GB reserve, {free / gb:.2f} GB free")


def download_format(run: Runner, info_path: Path, format_id: str, out_dir: Path, *, timeout_s: float) -> Path:
    """Download one format of the already-validated VOD into ``out_dir``."""
    res = run([*YTDLP, "--load-info-json", str(info_path), "-f", format_id,
               "--downloader", "m3u8:native", "--concurrent-fragments", "8",
               "--no-simulate", "--print", "after_move:filepath",
               "-o", str(out_dir / "download.%(ext)s")], timeout_s=timeout_s)
    if res.returncode != 0:
        raise _ytdlp_error("download", res)
    lines = res.stdout.strip().splitlines()
    path = Path(lines[-1]).resolve() if lines else None
    if path is None or not path.is_relative_to(out_dir.resolve()) or not path.is_file():
        raise MediaError("download_failed", "yt-dlp did not report a downloaded file", transient=True)
    return path


def extract_audio(run: Runner, src: Path, dst: Path, *, timeout_s: float) -> None:
    """Copy the first audio stream into an .m4a (no re-encode)."""
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", f"file:{src}", "-map", "0:a:0",
               "-vn", "-sn", "-dn", "-c:a", "copy", "-movflags", "+faststart", "-f", "mp4", f"file:{dst}"],
              timeout_s=timeout_s)
    if res.returncode != 0 and proc.says_disk_full(res.stderr):
        raise MediaError("disk_full", "the disk is full: ffmpeg could not write the audio. Free some space, "
                                      f"then retry. {res.stderr.strip()[-500:]}")
    if res.returncode != 0 or not dst.is_file():
        raise MediaError("audio_extract_failed", f"ffmpeg could not extract audio: {res.stderr.strip()[-500:]}")


def decode_check_audio(run: Runner, path: Path, *, timeout_s: float) -> None:
    """Decode the whole audio stream (docs/SPEC.md "Atomic files": probe + decode check)."""
    res = run(["ffmpeg", "-nostdin", "-v", "error", "-i", f"file:{path}", "-map", "0:a:0", "-f", "null", "-"],
              timeout_s=timeout_s)
    if res.returncode != 0 or res.stderr.strip():
        raise MediaError("audio_invalid", f"audio does not decode cleanly: {res.stderr.strip()[-500:]}",
                         transient=True)


# Chat ---------------------------------------------------------------------


class ChatUnavailable(Exception):
    """Chat could not be fetched; ingest continues with chat masked."""


@dataclass(frozen=True, slots=True)
class ChatMessage:
    t_ms: int  # VOD time
    text: str
    author: str | None = None  # sender login, lowercased; None if unknown (deleted account)


class ChatSource(Protocol):
    def fetch(self, video_id: str, *, cancel: threading.Event) -> list[ChatMessage]:
        """All messages in VOD-time order. Raises ChatUnavailable, or proc.Cancelled."""


Post = Callable[[bytes, float], bytes]  # (body, timeout_s) -> response body


class TwitchGqlChat:
    """Chat replay from Twitch's public web GraphQL endpoint, paged by cursor.

    No account, cookies or API key: the public endpoint with the client ID
    yt-dlp's Twitch extractor sends by default. Unofficial, so any failure
    (network, integrity check, schema change) makes chat unavailable; it
    never fails ingest.
    """

    ENDPOINT = "https://gql.twitch.tv/gql"
    CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"  # yt-dlp's default Twitch client ID
    OPERATION = "VideoCommentsByOffsetOrCursor"
    QUERY_HASH = "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"
    MAX_TEXT = 500

    def __init__(self, post: Post | None = None, *, page_timeout_s: float = 20.0, max_pages: int = 50_000,
                 max_total_s: float = 1800.0) -> None:
        self._post = post or self._http_post
        self.page_timeout_s = page_timeout_s
        self.max_pages = max_pages
        self.max_total_s = max_total_s

    def _http_post(self, body: bytes, timeout_s: float) -> bytes:
        req = urllib.request.Request(self.ENDPOINT, data=body, method="POST",
                                     headers={"Client-ID": self.CLIENT_ID, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # fixed https endpoint
            return resp.read(16 * 1024**2)

    def _page(self, video_id: str, cursor: str | None) -> tuple[list[ChatMessage], str | None]:
        variables: dict[str, Any] = {"videoID": video_id}
        if cursor is None:
            variables["contentOffsetSeconds"] = 0
        else:
            variables["cursor"] = cursor
        body = json.dumps([{"operationName": self.OPERATION, "variables": variables,
                            "extensions": {"persistedQuery": {"version": 1, "sha256Hash": self.QUERY_HASH}}}])
        data = json.loads(self._post(body.encode(), self.page_timeout_s))
        item = data[0] if isinstance(data, list) else data
        if item.get("errors"):
            raise ChatUnavailable(f"Twitch returned errors: {str(item['errors'])[:300]}")
        video = (item.get("data") or {}).get("video")
        if video is None:
            raise ChatUnavailable("Twitch returned no video for chat")
        comments = video.get("comments") or {}
        edges = comments.get("edges") or []
        out = []
        for edge in edges:
            node = edge["node"]
            frags = (node.get("message") or {}).get("fragments") or []
            text = "".join(str(f.get("text") or "") for f in frags)[: self.MAX_TEXT]
            commenter = node.get("commenter") or {}
            login = commenter.get("login") or commenter.get("displayName")
            author = (str(login).strip().casefold()[:100] if login else "") or None
            out.append(ChatMessage(t_ms=int(round(float(node["contentOffsetSeconds"]) * 1000)), text=text,
                                   author=author))
        has_next = bool((comments.get("pageInfo") or {}).get("hasNextPage"))
        next_cursor = edges[-1].get("cursor") if (has_next and edges) else None
        if has_next and not next_cursor:
            raise ChatUnavailable("Twitch said there is more chat but gave no cursor")
        return out, next_cursor

    def fetch(self, video_id: str, *, cancel: threading.Event) -> list[ChatMessage]:
        messages: list[ChatMessage] = []
        cursor: str | None = None
        deadline = time.monotonic() + self.max_total_s
        try:
            for _ in range(self.max_pages):
                if cancel.is_set():
                    raise proc.Cancelled("chat download cancelled")
                if time.monotonic() > deadline:
                    raise ChatUnavailable(f"chat download took longer than {self.max_total_s:.0f} s")
                page, cursor = self._page(video_id, cursor)
                messages.extend(page)
                if cursor is None:
                    break
            else:
                raise ChatUnavailable(f"chat has more than {self.max_pages} pages")
        except (ChatUnavailable, proc.Cancelled):
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ChatUnavailable(f"network error: {e}") from None
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
            raise ChatUnavailable(f"unexpected chat response: {type(e).__name__}: {e}") from None
        messages.sort(key=lambda m: m.t_ms)
        return messages
