"""Network-free stand-ins for yt-dlp, chat and ASR, shared by the manual
pipeline tests and the Playwright backend (tests/e2e_server.py).

The "VOD" is a local video file (normally the 60 s facecam fixture). A
section download cuts it with ffmpeg so file pts start at the section start,
as Twitch section files do (VOD time = offset_ms + file pts).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from app import proc
from app.analysis.asr import AsrResult, AsrWord
from app.analyze_stage import AnalyzeStage
from app.caption_words import Transcript
from app.export import ExportStage
from app.facecheck import Face
from app.ingest_stage import IngestStage
from app.media import ChatMessage, ChatUnavailable
from app.pipeline import NoAsr, PackageStage, TranscribeStage, YtDlpSections
from app.render_stage import RenderStage

URL = "https://www.twitch.tv/videos/2947333708"
VOD_S = 60


def extract_audio(video: Path, out: Path) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(video), "-map", "0:a:0", "-c:a", "copy",
                    str(out)], check=True, timeout=60)
    return out


def synthetic_vod(out_dir: Path, duration_s: int, bursts: list[tuple[int, int]], *, video: bool = True) -> dict:
    """A VOD for auto mode: quiet pink noise with loud bursts ``(start_s, length_s)``.

    Returns ``{"audio": m4a}`` plus ``{"video": mp4}`` (small 640x360
    testsrc2 with the same audio) when ``video`` is set. Deterministic (seeded).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    loud = "+".join(f"between(t,{a},{a + n})*0.9" for a, n in bursts) or "0"
    audio = out_dir / "audio_only.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi",
                    "-i", f"anoisesrc=d={duration_s}:c=pink:r=48000:a=0.5:seed=7",
                    "-af", f"volume='0.02+{loud}':eval=frame", "-c:a", "aac", "-b:a", "64k", str(audio)],
                   check=True, timeout=120)
    out = {"audio": audio}
    if video:
        out["video"] = out_dir / "vod.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi",
                        "-i", f"testsrc2=size=640x360:rate=30:duration={duration_s}", "-i", str(audio),
                        "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30",
                        "-c:a", "copy", "-shortest", str(out["video"])], check=True, timeout=300)
    return out


def twitch_info(url: str = URL, duration_s: int = VOD_S) -> dict:
    video_id = url.rstrip("/").rsplit("/", 1)[-1]
    return {
        "extractor_key": "TwitchVod", "id": f"v{video_id}", "title": "stream", "webpage_url": url,
        "original_url": url, "live_status": "was_live", "duration": duration_s,
        "formats": [
            {"format_id": "Audio_Only", "vcodec": "none", "acodec": "mp4a.40.2", "tbr": 160, "ext": "mp4"},
            {"format_id": "360p30", "vcodec": "avc1", "acodec": "mp4a.40.2", "height": 360, "fps": 30, "tbr": 700},
            {"format_id": "1080p60", "vcodec": "avc1", "acodec": "mp4a.40.2", "height": 1080, "fps": 60,
             "tbr": 6000},
        ],
    }


class FakeYtDlp:
    """yt-dlp without the network: metadata, the audio download and section downloads.

    Every URL maps to the same local media (``{"video": path, "audio": path}``).
    """

    def __init__(self, media: dict, duration_s: int = VOD_S):
        self.media = media
        self.duration_s = duration_s
        self.sections: list[tuple[str, str]] = []

    def __call__(self, argv, *, timeout_s=None):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        if argv[1:3] != ["-m", "yt_dlp"]:
            return proc.run(argv, timeout_s=timeout_s)
        for flag in ("--ignore-config", "--no-cookies", "--no-cookies-from-browser"):
            assert flag in argv
        if "--dump-single-json" in argv:
            url = next((a for a in argv if a.startswith("https://")), URL)
            return proc.Completed(0, json.dumps(twitch_info(url, self.duration_s)), "")
        assert "--load-info-json" in argv
        fmt = argv[argv.index("-f") + 1]
        out = Path(argv[argv.index("-o") + 1].replace("%(ext)s", "mp4"))
        if "--download-sections" not in argv:
            assert fmt == "Audio_Only"
            shutil.copyfile(self.media["audio"], out)
            return proc.Completed(0, f"{out}\n", "")
        section = argv[argv.index("--download-sections") + 1]
        self.sections.append((fmt, section))
        a, b = (int(x) for x in section.lstrip("*").split("-"))
        res = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", str(a), "-t", str(b - a),
                              "-i", str(self.media["video"]), "-c:v", "libx264", "-preset", "ultrafast",
                              "-c:a", "aac", str(out)], capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, res.stderr
        return proc.Completed(0, f"{out}\n", "")


class NoChat:
    def fetch(self, video_id, *, cancel):
        raise ChatUnavailable("chat replay is off")


class FakeChat:
    """Chat replay with messages at the given VOD times (ms)."""

    def __init__(self, times_ms: list[int]):
        self.times_ms = sorted(times_ms)

    def fetch(self, video_id, *, cancel):
        return [ChatMessage(t_ms=t, text="PogChamp") for t in self.times_ms]


class FakeTranscriber:
    """A word every 400 ms in each window, in VOD time."""

    def __init__(self):
        self.calls: list[list[tuple[int, int]]] = []

    def identity(self):
        return {"backend": "fake", "model": "every-400ms"}

    def transcribe(self, ctx, audio_path, windows, *, duration_ms):
        assert audio_path.is_file()
        self.calls.append(list(windows))
        results = []
        for a, b in windows:
            words = tuple(AsrWord(text=f"w{t // 100}", start_ms=t - a, end_ms=t - a + 300)
                          for t in range(a - a % 400 + 400, b - 300, 400))
            results.append((a, b, AsrResult(words=words, backend="fake", model="every-400ms")))
        return Transcript.from_windows(results)


class ScriptedFaces:
    """A face detector that returns ``script[i % len(script)]`` for the i-th frame it sees."""

    def __init__(self, script: list[list[Face]]):
        self.script = script
        self.frames: list[bytes] = []

    def identity(self):
        return {"backend": "scripted"}

    def detect(self, png: bytes) -> list[Face]:
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        self.frames.append(png)
        return list(self.script[(len(self.frames) - 1) % len(self.script)])


def no_faces() -> ScriptedFaces:
    return ScriptedFaces([[]])


def fake_stages(media: dict, *, transcriber=None, render=None, chat=None,
                duration_s: int = VOD_S, yt=None, face_detector=None) -> tuple[FakeYtDlp, dict]:
    """The pipeline stages without the network. ``yt`` replaces the default FakeYtDlp.

    ``face_detector`` defaults to one that never finds a face, so tests never
    depend on the machine's real detector.
    """
    yt = yt or FakeYtDlp(media, duration_s=duration_s)
    transcriber = transcriber or NoAsr()  # never load a real ASR model in tests
    return yt, {
        "ingest": IngestStage(chat=chat or NoChat(), run=yt, disk_reserve_bytes=0),
        "analyze": AnalyzeStage(transcriber),
        "transcribe": TranscribeStage(transcriber),
        "package": PackageStage(fetcher=YtDlpSections(run=yt, disk_reserve_bytes=0),
                                face_detector=face_detector or no_faces()),
        "render": render or RenderStage(),
        "export": ExportStage(),
    }
