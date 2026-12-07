"""Backend for the Playwright tests (web/e2e): the real API and a worker with
the network faked.

    uv run python -m tests.e2e_server --data-dir ../tmp/e2e/data --port 8001

* Every Twitch URL resolves to the 60 s facecam fixture (tests/fakes.py),
  except AUTO_VIDEO_ID: a synthetic 180 s VOD with one loud audio burst and a
  chat burst, so auto mode finds two moments. No test touches Twitch; ffmpeg,
  signals, scoring, the renderer and the exporter are real.
* ASR is the fake transcriber (a word every 400 ms).
* The data folder is wiped on start: each run begins with an empty database.
  It must not be the app's real data folder.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
import threading
from pathlib import Path

import uvicorn

from app.main import create_app
from app.worker import Worker
from app import proc
from tests.fakes import FakeChat, FakeTranscriber, FakeYtDlp, NoChat, extract_audio, fake_stages, synthetic_vod

REPO = Path(__file__).resolve().parents[2]
FIXTURE_SCRIPT = REPO / "scripts" / "make_fixtures.sh"

# Auto mode (web/e2e/auto-flow.spec.ts): the VOD of
# tests/integration/test_auto_pipeline.py, which gives two moments.
AUTO_VIDEO_ID = "2946439768"
AUTO_VOD_S = 180
AUTO_BURSTS = [(8, 10)]  # loud audio at 8-18 s
AUTO_CHAT = sorted([t * 1000 for t in range(0, AUTO_VOD_S, 7)] + [112_000 + i * 100 for i in range(150)])


class RoutingYtDlp:
    """A FakeYtDlp per Twitch video id; ``default`` for every other id."""

    def __init__(self, default: FakeYtDlp, by_id: dict[str, FakeYtDlp]):
        self.default = default
        self.by_id = by_id

    def __call__(self, argv, *, timeout_s=None):
        if argv[1:3] != ["-m", "yt_dlp"]:
            return proc.run(argv, timeout_s=timeout_s)
        if "--load-info-json" in argv:
            info = json.loads(Path(argv[argv.index("--load-info-json") + 1]).read_text())
            video_id = str(info.get("id", "")).removeprefix("v")
        else:
            url = next((a for a in argv if a.startswith("https://")), "")
            video_id = url.rstrip("/").rsplit("/", 1)[-1]
        return self.by_id.get(video_id, self.default)(argv, timeout_s=timeout_s)


class RoutingChat:
    """Chat per Twitch video id; no chat for every other id."""

    def __init__(self, by_id: dict):
        self.by_id = by_id

    def fetch(self, video_id, *, cancel):
        return self.by_id.get(video_id, NoChat()).fetch(video_id, cancel=cancel)


def e2e_stages(media: dict, auto_media: dict) -> dict:
    yt = RoutingYtDlp(FakeYtDlp(media), {AUTO_VIDEO_ID: FakeYtDlp(auto_media, duration_s=AUTO_VOD_S)})
    chat = RoutingChat({AUTO_VIDEO_ID: FakeChat(AUTO_CHAT)})
    _, stages = fake_stages(media, transcriber=FakeTranscriber(), chat=chat, yt=yt)
    return stages


def ensure_fixtures(out: Path) -> dict:
    """The 60 s facecam fixture and its audio track; generated once, then reused."""
    manifest = out / "fixtures.json"
    if not manifest.is_file():
        out.mkdir(parents=True, exist_ok=True)
        subprocess.run(["bash", str(FIXTURE_SCRIPT), str(out)], check=True, timeout=600)
    video = out / json.loads(manifest.read_text())["facecam_layout"]["file"]
    audio = out / "facecam_audio_only.mp4"
    if not audio.is_file():
        extract_audio(video, audio)
    return {"video": video, "audio": audio}


def ensure_auto_vod(out: Path) -> dict:
    """The synthetic auto-mode VOD; generated once, then reused.

    Built in a scratch folder and renamed into place, so an interrupted build
    is never reused. The folder name carries the settings, so changing them
    builds a new one.
    """
    d = out / f"auto_vod_{AUTO_VOD_S}s_{'_'.join(f'{a}+{n}' for a, n in AUTO_BURSTS)}"
    if not d.is_dir():
        scratch = out / f".{d.name}.tmp"
        shutil.rmtree(scratch, ignore_errors=True)
        synthetic_vod(scratch, AUTO_VOD_S, AUTO_BURSTS)
        scratch.rename(d)
    return {"audio": d / "audio_only.m4a", "video": d / "vod.mp4"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tests.e2e_server")
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--fixtures-dir", type=Path, default=REPO / "tmp" / "e2e" / "fixtures")
    p.add_argument("--port", type=int, default=8001)
    p.add_argument("--web-origin", action="append", default=None,
                   help="a web origin allowed to call the API (repeatable); default the app's default")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    data = args.data_dir.resolve()
    if (REPO / "data").resolve() in (data, *data.parents):
        raise SystemExit(f"refusing to wipe {data}: it is inside the app's data folder")
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    media = ensure_fixtures(args.fixtures_dir.resolve())
    auto_media = ensure_auto_vod(args.fixtures_dir.resolve())

    app = create_app(data, allowed_origins=args.web_origin)
    stop = threading.Event()

    def work() -> None:
        stages = e2e_stages(media, auto_media)
        with Worker(data, stages=stages, heartbeat_s=0.5, idle_sleep_s=0.2) as w:
            w.run_forever(stop)

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning"))
    # The API migrates the database on startup; start the worker after that.
    worker = threading.Thread(target=lambda: (_wait_started(server), work()), daemon=True)
    worker.start()
    try:
        server.run()
    finally:
        stop.set()
        worker.join(timeout=30)
    return 0


def _wait_started(server: uvicorn.Server) -> None:
    while not server.started:
        threading.Event().wait(0.05)


if __name__ == "__main__":
    raise SystemExit(main())
