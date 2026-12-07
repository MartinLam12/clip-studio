# clip-studio

Local single-user app: Twitch VOD -> captioned 9:16 clips. Design: [docs/SPEC.md](docs/SPEC.md).

## Backend

Requires [uv](https://docs.astral.sh/uv/). Python is pinned to 3.13 (`backend/.python-version`); torch and whisperx both support 3.13.

```sh
cd backend
uv sync            # creates .venv
uv run pytest      # or activate .venv and run pytest
uv run python -m app.worker [--data-dir ../data]   # the one worker; migrates data/app.db on start
```

Dependencies: pydantic 2, SQLModel (SQLAlchemy 2), Alembic, numpy, yt-dlp, pywhispercpp (runtime); pytest and hypothesis (dev).

ASR is whisper.cpp `large-v3-turbo` on Metal (pywhispercpp; Apple Silicon). The first transcription downloads the ~1.6 GB model to `~/Library/Application Support/pywhispercpp/models/`, and the worker keeps it loaded (~1 GB RAM). Tests never load it. Settings (environment, read by the worker):

- `CLIPSTUDIO_ASR_DTW=0` turns off DTW word timestamps (on by default; changing it re-transcribes, since it is part of the ASR cache key).
- `CLIPSTUDIO_CAPTION_HIGHLIGHT=0` turns off the spoken-word highlight in captions of newly packaged clips (on by default, see docs/SPEC.md Decisions, ASR).
- `CLIPSTUDIO_SIGNOFF_PHRASES` replaces the auto-mode outro phrase list (comma-separated; empty turns the outro penalty off; see docs/SPEC.md "Moment scoring > Select"). The list a run used is stored in the generation's `selection.analysis.settings`.
- `CLIPSTUDIO_MAX_OVERLAP_S` sets the auto-mode near-duplicate limit in seconds (default 5): after refinement, a clip that overlaps a higher-ranked selected clip by more than this is rejected, on top of the IoU rule. Empty turns the rule off; a negative or non-numeric value fails the analysis. The value a run used is stored in `selection.analysis.settings.max_overlap_ms`.
- `CLIPSTUDIO_CHAT_BOTS` replaces the list of bot accounts whose messages the auto-mode chat signal ignores (comma-separated logins, case-insensitive; empty turns the bot filter off; default Nightbot, StreamElements, Streamlabs, Fossabot, Moobot). Messages starting with "!" are always ignored. The filter is part of the signals cache key and is stored in `selection.analysis.settings.chat_filter`. Chat downloaded before this filter has no sender names, so only the "!" rule applies to it.
SQLite must be 3.35 or later (the job claim uses `UPDATE … RETURNING`). The data folder defaults to `data/` at the repo root (or `$CLIPSTUDIO_DATA`).

Migrations live in `backend/migrations/`; the worker applies them on start (`app.db.migrate`).

## Web

Requires Node 20.9 or later. Next.js 16 (App Router, TypeScript), React 19; Playwright for tests.
The browser only talks to Next; `/api/*` is proxied to the API (`$CLIPSTUDIO_API_URL`, default `http://127.0.0.1:8000`).

```sh
cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000   # API (uv run: a bare `uvicorn` may be another Python's)
cd web
npm install
npm run dev                         # http://127.0.0.1:3000
npm run typecheck
npx playwright install chromium     # once
npm run test:e2e                    # starts its own API + worker (fake network) on :8001 and Next on :3100
npm run test:unit                   # pure helper tests only (timestamps, layout boxes, return paths); no servers
```

Pages: `/` (manual timestamps), `/generations/[id]` (gallery), `/profiles/[id]` (streamer layout setup; `/profiles/new?vod=<id>` creates one), `/posts` (post tracker).

The Playwright backend (`backend/tests/e2e_server.py`) wipes `tmp/e2e/data` on start, maps every Twitch URL to the 60 s fixture and fakes ASR; ffmpeg rendering and export are real. Screenshots go to `tmp/screens/`.
