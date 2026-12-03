#!/usr/bin/env bash
# Run Claude Code unattended, one task per run, until tasks run out or it gets stuck.
# Usage (macOS, keeps the laptop awake):  caffeinate -i bash scripts/autobuild.sh 12
# Argument: maximum number of runs (default 10).

set -u
MAX_RUNS="${1:-10}"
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
for run in $(seq 1 "$MAX_RUNS"); do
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
