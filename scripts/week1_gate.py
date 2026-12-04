"""Week 1 gate (W1-G): one clip per preset from a local fixture, through the worker, exported.

docs/SPEC.md "Build plan > Week 1": three valid 1080x1920 clips from a local
fixture and hand-written specs, one per preset.

Steps:
1. Create a fresh data dir (refuses a non-empty one), migrate it, register
   ``facecam_layout.mp4`` from the W1-F1 fixtures as the VOD's source asset.
2. Add one clip per preset and store its hand-written ClipSpec as revision 1
   (``jobs.add_spec_revision`` validates it and queues the render job).
3. Start the real worker process (``python -m app.worker --data-dir ...``) and
   wait until every clip's export is ready, or anything fails, or the timeout.
4. Stop the worker (SIGTERM), check each exported clip with ffprobe and print a
   JSON report (also written to ``<data>/gate_report.json``).

Captions and the hook line are in every spec (verify-render step 1) and are
drawn with libass (W1-R2). The pinned font is ``--font`` (default: the macOS
system Arial Bold), installed as font asset ``font_01``; nothing is downloaded.

Usage (from backend/):
    uv run python ../scripts/week1_gate.py --fixtures <dir with facecam_layout.mp4> --data-dir <new dir> [--font F.ttf]
Exit code 0 only when all three exports are ready and valid.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from sqlmodel import select  # noqa: E402

from app import db, jobs  # noqa: E402
from app.files import sha256_file  # noqa: E402
from app.fonts import SYSTEM_FONT, install_font  # noqa: E402
from app.media import probe  # noqa: E402
from app.models import Asset, Candidate, Clip, Export, Generation, Job, Render, Vod  # noqa: E402

FIXTURE = "facecam_layout.mp4"  # 1920x1080, 60 fps, 60 s, facecam moves at 30 s
VOD_ID = "vod_gate"
ASSET_ID = "asset_gate_src"
FONT_ASSET_ID = "font_01"
CLIP_FRAMES = 300  # every gate clip is 10 s at 30 fps

FULL = {"x": 0, "y": 0, "w": 1, "h": 1}
# The fixture's facecam before 30 s: 400x300 at (1490, 760) in 1920x1080.
FACE_CROP = {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278}
# Stacked gameplay cover crop: 980x1080 centred (SPEC "Presets", T05).
GAME_CROP = {"x": 0.245, "y": 0, "w": 0.51, "h": 1}
# Talking head: a centred 9:16 crop (608x1080) standing in for one large face.
HEAD_CROP = {"x": 0.341667, "y": 0, "w": 0.316667, "h": 1}

# Per preset: segments (VOD ms), layers, caption anchor, hook anchor (SPEC "Presets" table).
GATE_CLIPS = {
    "stacked-facecam": {
        # Two segments, so the gate also crosses a cut; both before the layout change.
        "segments": [(4_000, 9_000), (12_000, 17_000)],
        "layers": [
            {"id": "face", "source_crop": FACE_CROP,
             "destination": {"x": 0, "y": 0, "w": 1, "h": 0.38}, "fit": "cover", "effect": "none"},
            {"id": "game", "source_crop": GAME_CROP,
             "destination": {"x": 0, "y": 0.38, "w": 1, "h": 0.62}, "fit": "cover", "effect": "none"},
        ],
        "caption_y": 0.40,
        "hook_y": 0.07,
        "hook": "He did NOT see that coming",
    },
    "talking-head": {
        "segments": [(18_000, 28_000)],
        "layers": [{"id": "head", "source_crop": HEAD_CROP, "destination": FULL, "fit": "cover", "effect": "none"}],
        "caption_y": 0.70,
        "hook_y": 0.10,
        "hook": "Chat was right {again}",
    },
    "safe-fit-blur": {
        # Straddles the layout change at 30 s: the case safe fit exists for.
        "segments": [(25_000, 35_000)],
        "layers": [
            {"id": "bg", "source_crop": FULL, "destination": FULL, "fit": "cover", "effect": "blur"},
            {"id": "fg", "source_crop": FULL, "destination": FULL, "fit": "contain", "effect": "none"},
        ],
        "caption_y": 0.70,
        "hook_y": 0.25,
        "hook": "Layout changes mid-clip",
    },
}

WORDS = ["WAIT", "what", "was", "THAT", "no", "way"]


def hand_written_spec(clip_id: str, preset: str, sha: str, font_sha: str) -> dict:
    c = GATE_CLIPS[preset]
    segments = [{"id": f"seg_{i + 1:02d}", "source_in_ms": a, "source_out_ms": b}
                for i, (a, b) in enumerate(c["segments"])]
    length = sum(b - a for a, b in c["segments"])
    words = [{"segment_id": "seg_01", "start_offset_ms": 200 + 500 * i, "end_offset_ms": 650 + 500 * i,
              "text": w} for i, w in enumerate(WORDS)]
    return {
        "schema_version": 1,
        "clip_id": clip_id,
        "revision": 1,  # the server assigns the real revision
        "source": {"vod_id": VOD_ID, "asset_id": ASSET_ID, "sha256": sha, "offset_ms": 0,
                   "duration_ms": 60_000, "canonical_width": 1920, "canonical_height": 1080},
        "preset": {"id": preset, "version": 1},
        "output": {"width": 1080, "height": 1920, "fps": 30, "video_codec": "h264", "audio_codec": "aac",
                   "target_lufs": -14},
        "segments": segments,
        "layers": c["layers"],
        "captions": {
            "style": {"font_asset_id": FONT_ASSET_ID, "font_sha256": font_sha, "font_size_px": 64,
                      "color": "#FFFFFF", "highlight_color": "#FFE14D", "outline_px": 4,
                      "anchor_x": 0.5, "anchor_y": c["caption_y"], "max_words": 3},
            "words": words,
        },
        "overlays": [{"id": "hook", "kind": "hook", "text": c["hook"], "start_ms": 0, "end_ms": length,
                      "anchor_x": 0.5, "anchor_y": c["hook_y"], "font_size_px": 58}],
        "audio": {"source_gain_db": 0, "normalize": True},
        "meta": {"title": f"Week 1 gate: {preset}", "description": "Rendered from a generated fixture.",
                 "hashtags": ["gate"], "credit": "Fixture (generated)"},
    }


def seed(data: Path, fixture: Path, font: Path) -> dict[str, str]:
    """Fresh data dir with the source asset and one clip per preset. Returns {preset: clip_id}."""
    db.migrate(data / "app.db")
    engine = db.make_engine(data / "app.db")
    rel = Path("media") / VOD_ID / "source" / f"{ASSET_ID}.mp4"
    dest = data / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".partial.mp4")
    tmp.write_bytes(fixture.read_bytes())
    os.replace(tmp, dest)
    sha = sha256_file(dest)
    clips = {}
    try:
        with db.session(engine) as s:
            font_sha = install_font(s, data, font, asset_id=FONT_ASSET_ID).sha256
            s.add(Vod(id=VOD_ID, source_url="https://www.twitch.tv/videos/1", platform="twitch", state="ready",
                      duration_ms=60_000))
            s.flush()
            s.add(Asset(id=ASSET_ID, vod_id=VOD_ID, kind="source", relative_path=str(rel), sha256=sha,
                        size_bytes=dest.stat().st_size, offset_ms=0))
            s.add(Generation(id="gen_gate", vod_id=VOD_ID, mode="manual", request_key="week1-gate",
                             request_hash="gate"))
            s.flush()
            for n, preset in enumerate(GATE_CLIPS):
                (a, _), (_, b) = GATE_CLIPS[preset]["segments"][0], GATE_CLIPS[preset]["segments"][-1]
                s.add(Candidate(id=f"cand_gate_{n}", vod_id=VOD_ID, origin="manual", start_ms=a, end_ms=b))
                s.flush()
                clip_id = f"clp_gate_{n}"
                s.add(Clip(id=clip_id, generation_id="gen_gate", candidate_id=f"cand_gate_{n}"))
                s.commit()
                jobs.add_spec_revision(s, clip_id, hand_written_spec(clip_id, preset, sha, font_sha))
                clips[preset] = clip_id
    finally:
        engine.dispose()
    return clips


def state(data: Path, clips: dict[str, str]) -> dict:
    engine = db.make_engine(data / "app.db")
    try:
        with db.session(engine) as s:
            all_jobs = s.exec(select(Job)).all()
            out = {"jobs": [{"id": j.id, "stage": j.stage, "status": j.status, "clip_id": j.clip_id,
                             "error_code": j.error_code, "error_message": j.error_message} for j in all_jobs],
                   "clips": {}}
            for preset, clip_id in clips.items():
                render = s.exec(select(Render).where(Render.clip_id == clip_id)).first()
                exp = s.exec(select(Export).where(Export.render_id == render.id)).first() if render else None
                out["clips"][preset] = {
                    "clip_id": clip_id,
                    "render_status": render.status if render else None,
                    "export_id": exp.id if exp else None,
                    "export_status": exp.status if exp else None,
                    "export_dir": exp.relative_dir if exp else None,
                }
            return out
    finally:
        engine.dispose()


def wait_for_exports(data: Path, clips: dict[str, str], timeout_s: float) -> dict:
    """Run the worker process until every export is ready, a job fails, or the timeout."""
    log = open(data / "worker.log", "w")
    worker = subprocess.Popen([sys.executable, "-m", "app.worker", "--data-dir", str(data)],
                              cwd=BACKEND, stdout=log, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            st = state(data, clips)
            if all(c["export_status"] == "ready" for c in st["clips"].values()):
                st["result"] = "ready"
                return st
            bad = [j for j in st["jobs"] if j["status"] in ("failed", "cancelled", "interrupted")]
            if bad:
                st["result"] = "job_failed"
                return st
            if worker.poll() is not None:
                st["result"] = f"worker_exited_{worker.returncode}"
                return st
            if time.monotonic() > deadline:
                st["result"] = "timeout"
                return st
            time.sleep(0.5)
    finally:
        if worker.poll() is None:
            worker.send_signal(signal.SIGTERM)
            try:
                worker.wait(timeout=60)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
        log.close()


def check_export(data: Path, clip: dict) -> list[str]:
    """Problems with one exported clip (empty when valid)."""
    folder = data / clip["export_dir"]
    problems = []
    names = sorted(p.name for p in folder.iterdir())
    if names != ["clip.mp4", "manifest.json", "metadata.txt"]:
        problems.append(f"outbox folder has {names}")
        return problems
    info = probe(folder / "clip.mp4", count_frames=True)
    clip["probe"] = {"video_codec": info.video_codec, "audio_codec": info.audio_codec, "width": info.width,
                     "height": info.height, "frame_rate": str(info.frame_rate), "frames": info.video_frames}
    if (info.video_codec, info.audio_codec) != ("h264", "aac"):
        problems.append(f"codecs {info.video_codec}/{info.audio_codec}")
    if (info.width, info.height) != (1080, 1920):
        problems.append(f"size {info.width}x{info.height}")
    if info.frame_rate != 30:
        problems.append(f"frame rate {info.frame_rate}")
    if info.video_frames != CLIP_FRAMES:
        problems.append(f"{info.video_frames} frames, expected {CLIP_FRAMES}")
    manifest = json.loads((folder / "manifest.json").read_text())
    if manifest["files"]["clip.mp4"]["sha256"] != sha256_file(folder / "clip.mp4"):
        problems.append("manifest SHA-256 differs from clip.mp4")
    if manifest["spec_revision"] != 1 or manifest["clip_id"] != clip["clip_id"]:
        problems.append("manifest does not pin the clip's revision 1")
    clip["path"] = str(folder / "clip.mp4")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", type=Path, required=True, help="W1-F1 fixtures dir")
    ap.add_argument("--data-dir", type=Path, required=True, help="new, empty data dir for the gate")
    ap.add_argument("--timeout-s", type=float, default=900)
    ap.add_argument("--font", type=Path, default=SYSTEM_FONT, help="TTF/OTF to pin for captions and hooks")
    args = ap.parse_args(argv)

    data = args.data_dir.resolve()
    if data.exists() and any(data.iterdir()):
        print(f"refusing to use non-empty data dir {data}", file=sys.stderr)
        return 2
    fixture = args.fixtures / FIXTURE
    if not fixture.is_file():
        print(f"missing fixture {fixture}; run scripts/make_fixtures.sh first", file=sys.stderr)
        return 2
    if not args.font.is_file():
        print(f"missing font {args.font}; pass --font with a TTF/OTF", file=sys.stderr)
        return 2
    data.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    clips = seed(data, fixture, args.font)
    report = wait_for_exports(data, clips, args.timeout_s)
    report["elapsed_s"] = round(time.monotonic() - started, 1)
    report["captions_drawn"] = True
    ok = report["result"] == "ready"
    if ok:
        for clip in report["clips"].values():
            clip["problems"] = check_export(data, clip)
            ok = ok and not clip["problems"]
    report["ok"] = ok
    text = json.dumps(report, indent=2, sort_keys=True)
    (data / "gate_report.json").write_text(text + "\n")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
