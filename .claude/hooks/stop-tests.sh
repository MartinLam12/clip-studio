#!/usr/bin/env bash
# Stop hook: Claude may not end a turn while backend tests fail.
# Exit 2 sends stderr back to Claude and makes it keep working.
# If this hook already forced one continuation (stop_hook_active), let it stop;
# the loop script re-checks tests and the next run starts by fixing them.

input=$(cat)
if printf '%s' "$input" | grep -q '"stop_hook_active"[[:space:]]*:[[:space:]]*true'; then
  exit 0
fi

project="${CLAUDE_PROJECT_DIR:-$(pwd)}"
cd "$project/backend" 2>/dev/null || exit 0

if ! out=$(uv run pytest -q 2>&1); then
  {
    echo "Backend tests are failing. Fix them before you stop."
    echo "Last lines of pytest output:"
    printf '%s\n' "$out" | tail -n 40
  } >&2
  exit 2
fi
exit 0
