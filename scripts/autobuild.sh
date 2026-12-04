#!/usr/bin/env bash
# Run Claude Code unattended, one task per run, until tasks run out or it gets stuck.
# Usage (macOS, keeps the laptop awake):  caffeinate -i bash scripts/autobuild.sh 12
# Argument: maximum number of task runs (default 10).
# If Claude hits a usage limit, the loop waits and retries instead of stopping:
#   LIMIT_WAIT_MIN (default 30) minutes per wait, LIMIT_MAX_HOURS (default 10) in total.

set -u
MAX_RUNS="${1:-10}"
LIMIT_WAIT_MIN="${LIMIT_WAIT_MIN:-30}"
LIMIT_MAX_HOURS="${LIMIT_MAX_HOURS:-10}"
BRANCH="auto/mvp"
LOG_DIR="logs"

command -v claude >/dev/null || { echo "The claude command is not installed in this terminal."; exit 1; }

if [ -n "$(git status --porcelain)" ]; then
  echo "Working tree has uncommitted changes. Commit or stash them first."; exit 1
fi

git switch "$BRANCH" 2>/dev/null || git switch -c "$BRANCH" || exit 1
echo "Working on branch $BRANCH. Logs in $LOG_DIR/."

# One-time setup on the branch: keep logs out of git, make sure the progress file exists.
mkdir -p "$LOG_DIR" docs
grep -qxF "$LOG_DIR/" .gitignore 2>/dev/null || echo "$LOG_DIR/" >> .gitignore
[ -f docs/PROGRESS.md ] || printf '# Progress log\n' > docs/PROGRESS.md
if [ -n "$(git status --porcelain)" ]; then
  git add .gitignore docs/PROGRESS.md && git commit -q -m "autobuild: setup"
fi

no_progress=0
failing=0
stop_reason=""
waited_min=0
run=0
while [ "$run" -lt "$MAX_RUNS" ]; do
  run=$((run + 1))
  if ! grep -q '^- \[ \]' docs/TASKS.md; then
    echo "All tasks are ticked."; break
  fi
  if grep -q '^ALL_BLOCKED' docs/PROGRESS.md; then
    echo "Claude reported that every remaining task needs you. See docs/PROGRESS.md."; break
  fi

  before=$(git rev-parse HEAD)
  stamp=$(date +%Y%m%d-%H%M%S)
  echo "Run $run/$MAX_RUNS started $(date '+%H:%M')"

  claude -p "$(cat scripts/autobuild-prompt.md)" \
    --permission-mode acceptEdits \
    --max-turns 120 \
    > "$LOG_DIR/run-$stamp.log" 2>&1
  after_run=$(git rev-parse HEAD)   # commits made by Claude itself

  # Usage limit: keep any partial work, wait, and retry without using up a run.
  if [ "$before" = "$after_run" ] && grep -qE "hit your .*limit" "$LOG_DIR/run-$stamp.log"; then
    if [ -n "$(git status --porcelain)" ]; then
      git add -A && git commit -q -m "autobuild: partial work before usage limit"
    fi
    if [ $((waited_min + LIMIT_WAIT_MIN)) -gt $((LIMIT_MAX_HOURS * 60)) ]; then
      echo "  usage limit; already waited ${waited_min} min. Stopping."; break
    fi
    echo "  usage limit: $(grep -oE "hit your .*" "$LOG_DIR/run-$stamp.log" | head -1)"
    echo "  waiting ${LIMIT_WAIT_MIN} min (waited ${waited_min} min so far)"
    sleep $((LIMIT_WAIT_MIN * 60))
    waited_min=$((waited_min + LIMIT_WAIT_MIN))
    run=$((run - 1))
    continue
  fi

  # Independent check: the loop does not trust the run's own report.
  if (cd backend && uv run pytest -q > "../$LOG_DIR/tests-$stamp.log" 2>&1); then
    echo "  tests pass"
    failing=0
  else
    failing=$((failing + 1))
    echo "  tests FAIL (next run will fix them)"
    printf '\n## %s loop check\nTests failing after run %s. See %s/tests-%s.log\n' \
      "$(date '+%Y-%m-%d %H:%M')" "$run" "$LOG_DIR" "$stamp" >> docs/PROGRESS.md
  fi
  [ "$failing" -ge 3 ] && stop_reason="tests failed after three runs in a row"

  # Commit anything the run left behind so the next run starts clean.
  if [ -n "$(git status --porcelain)" ]; then
    git add -A && git commit -q -m "autobuild: uncommitted changes after run $run"
  fi

  after=$(git rev-parse HEAD)
  if [ "$before" = "$after_run" ]; then
    no_progress=$((no_progress + 1))
    echo "  no new commits ($no_progress in a row)"
    [ "$no_progress" -ge 2 ] && stop_reason="two runs in a row made no commits"
  else
    no_progress=0
    git log --oneline "$before..$after" | sed 's/^/  /'
  fi

  if git remote get-url origin >/dev/null 2>&1; then
    git push -q -u origin "$BRANCH" || echo "  push failed (continuing)"
  fi
  if [ -n "$stop_reason" ]; then echo "Stopping: $stop_reason."; break; fi
done

echo
echo "Done. Next: read docs/PROGRESS.md, then 'git log --oneline main..$BRANCH'."
