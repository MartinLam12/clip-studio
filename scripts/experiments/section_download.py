"""Week 1 experiment: is yt-dlp --download-sections frame-accurate on Twitch VODs?

For each section:
  1. download the full Audio_Only rendition once (the reference timeline),
  2. download the video section (no --force-keyframes-at-cuts),
  3. ffprobe the section's start_time and duration,
  4. cross-correlate the section's audio (16 kHz mono) with the full audio
     within +/-SEARCH_S of the requested start to find where it really starts.

Gate (docs/SPEC.md, "Section download experiment"): the true start must be
within one output frame (33.3 ms at 30 fps) of the offset we would store.

Run from the repo root:
    uv run --project backend python scripts/experiments/section_download.py
Results print as a table and are saved to
data/tmp/experiments/section_download/<vod_id>/results.json.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
OUT_ROOT = REPO / "data" / "tmp" / "experiments" / "section_download"  # one subfolder per VOD
DEFAULT_URL = "https://www.twitch.tv/videos/2948245361"
DEFAULT_SECTIONS = ["1:00:00-1:01:10", "2:00:00-2:01:10"]
RATE = 16_000
SEARCH_S = 10.0  # search +/- this far around the requested start
PROBE_S = 30.0  # length of section audio used as the correlation template
FRAME_MS = 1000 / 30


def run(argv: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, check=True, **kw)  # argv only, never shell=True


def ytdlp(*args: str) -> Path:
    """Run yt-dlp and return the final file path it reports."""
    proc = run(
        [sys.executable, "-m", "yt_dlp", "--force-overwrites", "--no-simulate",
         "--print", "after_move:filepath", *args],
        capture_output=True, text=True,
    )
    return Path(proc.stdout.strip().splitlines()[-1])


def hms_to_s(hms: str) -> float:
    total = 0.0
    for part in hms.split(":"):
        total = total * 60 + float(part)
    return total


def ffprobe(path: Path) -> dict:
    proc = run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=start_time,duration:stream=index,codec_type,codec_name,start_time,duration,r_frame_rate",
         "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    return json.loads(proc.stdout)


def decode_pcm(path: Path, start_s: float | None = None, dur_s: float | None = None) -> np.ndarray:
    """Decode audio to 16 kHz mono float32. -ss after -i is sample-accurate."""
    argv = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path)]
    if start_s is not None:
        argv += ["-ss", f"{start_s:.6f}"]
    if dur_s is not None:
        argv += ["-t", f"{dur_s:.6f}"]
    argv += ["-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    raw = run(argv, capture_output=True).stdout
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def best_lag(ref: np.ndarray, tmpl: np.ndarray) -> tuple[int, float, float]:
    """Lag of tmpl inside ref by normalized cross-correlation (FFT).

    Returns (lag_samples, peak_ncc, second_peak_ncc), where the second peak is
    the best value more than 50 ms away from the first: a confidence check.
    """
    n_valid = len(ref) - len(tmpl) + 1
    if n_valid <= 0:
        raise ValueError("reference window shorter than template")
    tmpl = tmpl - tmpl.mean()
    nfft = 1 << (len(ref) + len(tmpl) - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(ref, nfft) * np.conj(np.fft.rfft(tmpl, nfft)), nfft)[:n_valid]
    # Normalize by the energy of each ref window (zero-meaned) and the template.
    c1 = np.concatenate([[0.0], np.cumsum(ref, dtype=np.float64)])
    c2 = np.concatenate([[0.0], np.cumsum(ref.astype(np.float64) ** 2)])
    m = len(tmpl)
    win_sum = c1[m:] - c1[:-m]
    win_energy = (c2[m:] - c2[:-m]) - win_sum**2 / m
    denom = np.sqrt(np.maximum(win_energy, 1e-12)) * np.linalg.norm(tmpl)
    ncc = corr / denom
    lag = int(np.argmax(ncc))
    guard = int(0.05 * RATE)
    masked = ncc.copy()
    masked[max(0, lag - guard): lag + guard] = -np.inf
    return lag, float(ncc[lag]), float(masked.max())


def vod_id(url: str) -> str:
    """Folder name for a VOD: the trailing digits of /videos/<id>."""
    tail = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
    if not tail.isdigit():
        sys.exit(f"cannot find a VOD id in {url!r}")
    return tail


def check_finished(url: str) -> float:
    """Return the VOD duration in seconds; exit if the stream is still live.

    A live VOD has an open EVENT playlist: yt-dlp records it with ffmpeg at
    real-time speed, and its duration keeps growing.
    """
    proc = run(
        [sys.executable, "-m", "yt_dlp", "--simulate", "--print", "%(live_status)s %(duration)s", url],
        capture_output=True, text=True,
    )
    status, duration = proc.stdout.split()
    # Finished Twitch VODs report was_live; is_live / post_live are not done yet.
    if status not in ("was_live", "not_live"):
        sys.exit(f"VOD is {status} (duration so far {duration} s); rerun once the stream has ended")
    return float(duration)


def measure_section(url: str, fmt: str, section: str, full_audio: Path, idx: int, out: Path) -> dict:
    start_s = hms_to_s(section.split("-")[0])
    t0 = time.monotonic()
    path = ytdlp("-f", fmt, "--download-sections", f"*{section}",
                 "-o", str(out / f"section_{idx}_{section.replace(':', '')}.%(ext)s"), url)
    elapsed = time.monotonic() - t0
    probe = ffprobe(path)
    audio_stream = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    audio_start = float(audio_stream.get("start_time", 0.0))

    # Template: first PROBE_S of the section's decoded audio (first sample = pts audio_start).
    tmpl = decode_pcm(path, dur_s=PROBE_S)
    ref_start = max(0.0, start_s - SEARCH_S)
    ref = decode_pcm(full_audio, start_s=ref_start, dur_s=2 * SEARCH_S + PROBE_S)
    lag, peak, second = best_lag(ref, tmpl)

    first_sample_vod_ms = (ref_start + lag / RATE) * 1000
    # VOD time of the section file's t = 0 (what offset_ms must mean).
    pts0_vod_ms = first_sample_vod_ms - audio_start * 1000
    requested_ms = start_s * 1000
    return {
        "section": section,
        "file": str(path.relative_to(REPO)),
        "download_s": round(elapsed, 2),
        "size_bytes": path.stat().st_size,
        "ffprobe": probe,
        "true_first_audio_sample_ms": round(first_sample_vod_ms, 1),
        "true_pts0_ms": round(pts0_vod_ms, 1),
        "requested_ms": requested_ms,
        "pts0_error_ms": round(pts0_vod_ms - requested_ms, 1),
        "ncc_peak": round(peak, 4),
        "ncc_second": round(second, 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--format", default="1080p60", help="video format ID for the sections")
    ap.add_argument("--sections", nargs="+", default=DEFAULT_SECTIONS)
    ap.add_argument("--fragments", type=int, default=8, help="parallel HLS fragments for the full audio")
    ap.add_argument("--reuse-audio", action="store_true", help="skip re-downloading the full audio if present")
    args = ap.parse_args()

    duration_s = check_finished(args.url)
    out = OUT_ROOT / vod_id(args.url)
    out.mkdir(parents=True, exist_ok=True)
    results: dict = {"url": args.url, "format": args.format, "vod_duration_s": duration_s, "sections": []}

    existing = sorted(out.glob("audio_full.*"))
    if args.reuse_audio and existing:
        full_audio = existing[0]
        results["audio"] = {"file": str(full_audio.relative_to(REPO)), "download_s": None,
                            "size_bytes": full_audio.stat().st_size, "reused": True}
    else:
        t0 = time.monotonic()
        # Native HLS fetches fragments in parallel. (A still-live VOD would be
        # recorded by ffmpeg at 1x real time regardless; check_finished stops
        # that case.) Sections always go through ffmpeg.
        full_audio = ytdlp("-f", "Audio_Only", "--downloader", "m3u8:native",
                           "--concurrent-fragments", str(args.fragments),
                           "-o", str(out / "audio_full.%(ext)s"), args.url)
        results["audio"] = {"file": str(full_audio.relative_to(REPO)),
                            "download_s": round(time.monotonic() - t0, 2),
                            "size_bytes": full_audio.stat().st_size, "reused": False}
    results["audio"]["ffprobe"] = ffprobe(full_audio)
    a = results["audio"]
    print(f"audio: {a['size_bytes'] / 2**20:.1f} MiB in {a['download_s']} s  ({a['file']})")

    for i, section in enumerate(args.sections, 1):
        r = measure_section(args.url, args.format, section, full_audio, i, out)
        results["sections"].append(r)
        fmt_ = r["ffprobe"]["format"]
        print(
            f"section {section}: {r['size_bytes'] / 2**20:.1f} MiB in {r['download_s']} s | "
            f"ffprobe start_time {fmt_.get('start_time')} duration {fmt_.get('duration')} | "
            f"true pts0 {r['true_pts0_ms']} ms, error {r['pts0_error_ms']:+} ms "
            f"({r['pts0_error_ms'] / FRAME_MS:+.2f} frames @30) | ncc {r['ncc_peak']} vs {r['ncc_second']}"
        )

    (out / "results.json").write_text(json.dumps(results, indent=2))
    print(f"saved {(out / 'results.json').relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
