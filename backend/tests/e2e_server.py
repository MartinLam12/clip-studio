"""Backend for the Playwright tests (web/e2e): the real API and a worker with
the network faked.

    uv run python -m tests.e2e_server --data-dir ../tmp/e2e/data --port 8001

* Every Twitch URL resolves to the 60 s facecam fixture (tests/fakes.py), so
  no test touches Twitch; ffmpeg, the renderer and the exporter are real.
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
from tests.fakes import FakeTranscriber, extract_audio, fake_stages

REPO = Path(__file__).resolve().parents[2]
FIXTURE_SCRIPT = REPO / "scripts" / "make_fixtures.sh"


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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tests.e2e_server")
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--fixtures-dir", type=Path, default=REPO / "tmp" / "e2e" / "fixtures")
    p.add_argument("--port", type=int, default=8001)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    data = args.data_dir.resolve()
    if (REPO / "data").resolve() in (data, *data.parents):
        raise SystemExit(f"refusing to wipe {data}: it is inside the app's data folder")
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    media = ensure_fixtures(args.fixtures_dir.resolve())

    app = create_app(data)
    stop = threading.Event()

    def work() -> None:
        _, stages = fake_stages(media, transcriber=FakeTranscriber())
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
