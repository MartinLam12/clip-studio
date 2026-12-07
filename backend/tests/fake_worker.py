"""The worker as its own process, with the network faked (tests/fakes.py):

    uv run python -m tests.fake_worker --data-dir DIR --fixtures-dir DIR

The same loop as ``python -m app.worker`` (lock file, startup recovery,
heartbeat, SIGTERM stops after the current job), but with the stages of
tests/e2e_server.py. A separate process so tests can SIGKILL it mid-render
and start a new one (W6-R1, restart recovery).

The fixtures folder must already hold the facecam fixture (and, unless
``--manual-only``, the auto-mode VOD); see ``e2e_server.ensure_fixtures``.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
from pathlib import Path

from app.worker import Worker, WorkerLocked
from tests.e2e_server import e2e_stages, ensure_auto_vod, ensure_fixtures


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tests.fake_worker")
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--fixtures-dir", type=Path, required=True)
    p.add_argument("--heartbeat-s", type=float, default=0.5)
    p.add_argument("--idle-sleep-s", type=float, default=0.2)
    p.add_argument("--manual-only", action="store_true",
                   help="every URL maps to the facecam fixture; skips building the auto-mode VOD")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    fixtures = args.fixtures_dir.resolve()
    media = ensure_fixtures(fixtures)
    auto_media = media if args.manual_only else ensure_auto_vod(fixtures)

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        with Worker(args.data_dir, stages=e2e_stages(media, auto_media), heartbeat_s=args.heartbeat_s,
                    idle_sleep_s=args.idle_sleep_s) as w:
            logging.getLogger("clipstudio.worker").info("fake worker started (pid %d)", os.getpid())
            w.run_forever(stop)
    except WorkerLocked as e:
        logging.error("%s", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
