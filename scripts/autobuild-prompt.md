You are running unattended. Nobody will answer questions. Do exactly one task this run.

1. Read CLAUDE.md, the last 40 lines of docs/PROGRESS.md, and docs/TASKS.md.
2. Run `cd backend && uv run pytest -q`. If anything fails, fixing it is this run's task.
3. Otherwise take the first unchecked task in docs/TASKS.md that is not tagged `[needs-human]`.
   - If a task depends on an unfinished `[needs-human]` task, build against a fake or interface where you can; otherwise skip to the next task.
   - If no task is left that you can do, append a line `ALL_BLOCKED: <reason>` to docs/PROGRESS.md and stop.
4. Read the docs/SPEC.md sections the task names. Write the listed tests first, then the code.
5. Verify before you call it done:
   - All backend tests pass (and web tests, if you touched web/).
   - Render changes: run the verify-render skill and look at the frames yourself.
   - UI changes: take Playwright screenshots into tmp/screens/, open them with Read, and check the page looks right at desktop and phone widths.
   - If something looks wrong, fix it and look again.
6. Review: start a subagent with only the task text, the relevant spec sections, and `git diff`. Ask it to list concrete defects against the spec and the tests. Fix real defects; note disagreements in PROGRESS.md.
7. Finish: commit with the task ID first in the message (for example "W1-R1: renderer presets"), tick the task's box in docs/TASKS.md, commit that, and append to docs/PROGRESS.md:
   `## <date> <task ID>` then what changed, what you checked (with screenshot paths), and anything uncertain.

Never: push or switch branches, touch main, download anything a task doesn't name, add paid APIs or API keys, delete anything under data/, or change decisions in docs/SPEC.md. If you think the spec is wrong, write the proposal in PROGRESS.md under "Spec proposals" and follow the spec.

If the same problem defeats you three times, tag the task `[needs-human]` with a one-line reason, write what you tried in PROGRESS.md, commit, and stop.
