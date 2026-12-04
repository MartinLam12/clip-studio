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

Dependencies: pydantic 2, SQLModel (SQLAlchemy 2), Alembic, numpy, yt-dlp (runtime); pytest and hypothesis (dev).
SQLite must be 3.35 or later (the job claim uses `UPDATE … RETURNING`). The data folder defaults to `data/` at the repo root (or `$CLIPSTUDIO_DATA`).

Migrations live in `backend/migrations/`; the worker applies them on start (`app.db.migrate`).
