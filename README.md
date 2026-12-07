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

Dependencies: pydantic 2, SQLModel (SQLAlchemy 2), Alembic, numpy, yt-dlp, pywhispercpp, pyobjc-framework-Vision on macOS (runtime); pytest and hypothesis (dev).

ASR is whisper.cpp `large-v3-turbo` on Metal (pywhispercpp; Apple Silicon). The first transcription downloads the ~1.6 GB model to `~/Library/Application Support/pywhispercpp/models/`, and the worker keeps it loaded (~1 GB RAM). Tests never load it. Settings (environment, read by the worker):

- `CLIPSTUDIO_ASR_DTW=0` turns off DTW word timestamps (on by default; changing it re-transcribes, since it is part of the ASR cache key).
- `CLIPSTUDIO_CAPTION_HIGHLIGHT=0` turns off the spoken-word highlight in captions of newly packaged clips (on by default, see docs/SPEC.md Decisions, ASR).
- `CLIPSTUDIO_SIGNOFF_PHRASES` replaces the auto-mode outro phrase list (comma-separated; empty turns the outro penalty off; see docs/SPEC.md "Moment scoring > Select"). The list a run used is stored in the generation's `selection.analysis.settings`.
- `CLIPSTUDIO_MAX_OVERLAP_S` sets the auto-mode near-duplicate limit in seconds (default 5): after refinement, a clip that overlaps a higher-ranked selected clip by more than this is rejected, on top of the IoU rule. Empty turns the rule off; a negative or non-numeric value fails the analysis. The value a run used is stored in `selection.analysis.settings.max_overlap_ms`.
- `CLIPSTUDIO_FACE_CHECK=0` turns off the face check for clips without a streamer profile (on by default). The check samples 1 frame per 2 s of a clip (3–30 frames) and uses Apple Vision face rectangles (`pyobjc-framework-Vision`, macOS only, on-device, no model download). Talking-head is used only when one large face (≥ 15 % of the frame height) is in ≥ 80 % of the frames and a fixed 9:16 crop keeps every detection inside a 5 % margin; anything else, or no detector, is safe fit. The decision, reason, frame times and faces are stored on the clip (`clips.layout_json`, shown as `layout` in the clips API).
- `CLIPSTUDIO_CHAT_BOTS` replaces the list of bot accounts whose messages the auto-mode chat signal ignores (comma-separated logins, case-insensitive; empty turns the bot filter off; default Nightbot, StreamElements, Streamlabs, Fossabot, Moobot). Messages starting with "!" are always ignored. The filter is part of the signals cache key and is stored in `selection.analysis.settings.chat_filter`. Chat downloaded before this filter has no sender names, so only the "!" rule applies to it.
- `CLIPSTUDIO_ALLOWED_ORIGINS` lists the web origins allowed to call the API (comma-separated, exact `scheme://host[:port]`, no wildcards; default `http://127.0.0.1:3000,http://localhost:3000`). Change it if you run the web app on another port or open it by another address (e.g. `http://[::1]:3000`): from an origin not on the list, pages load but every save fails with "requests from this origin are not allowed".

Local security (docs/SPEC.md "Security and rights", `app/security.py`): the API answers only requests whose `Host` (and `X-Forwarded-Host`) is `127.0.0.1`, `localhost` or `[::1]`; a request carrying an `Origin` must come from an allowed origin; it sends no CORS headers. Every POST/PUT/PATCH/DELETE needs the `X-CSRF-Token` header from `GET /session`, which also sets the `clipstudio_session` cookie the token is bound to, and a body must be `application/json`. Tokens last until the API restarts. With curl: `curl -c jar http://127.0.0.1:8000/session`, then send `-b jar -H "X-CSRF-Token: <token>" -H "Content-Type: application/json"`.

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
