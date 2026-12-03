# clip-studio

Local single-user app: Twitch VOD -> captioned 9:16 clips. Design: [docs/SPEC.md](docs/SPEC.md).

## Backend

Requires [uv](https://docs.astral.sh/uv/). Python is pinned to 3.13 (`backend/.python-version`); torch and whisperx both support 3.13.

```sh
cd backend
uv sync            # creates .venv with pydantic, pytest, hypothesis
uv run pytest      # or activate .venv and run pytest
```

Dependencies: pydantic 2 (runtime); pytest and hypothesis (dev).
