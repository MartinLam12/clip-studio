# Clip Studio

Local single-user app: Twitch VOD -> captioned 9:16 clips.
Full design: docs/SPEC.md. Read the relevant section before any task.

## Stack
- backend/: Python, FastAPI, SQLModel, SQLite (WAL), pytest
- web/: Next.js
- Media: ffmpeg/ffprobe via subprocess

## Rules
- Build only the current week's tasks from SPEC.md "Build plan". Don't add features ahead.
- Plan first; wait for approval before writing code.
- Write the listed tests (T01, T02, ...) before or with the code. A task is done only when they pass.
- subprocess: argv lists only, never shell=True. Never build ffmpeg filters from user or LLM text.
- Files are written to tmp/ and renamed into place; never serve partial files.
- If the spec is unclear or seems wrong, ask instead of guessing.

## Commands
- Tests: cd backend && uv run pytest
- API: cd backend && uvicorn app.main:app --host 127.0.0.1 --port 8000