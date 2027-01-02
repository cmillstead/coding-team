# Handoff: local route, and Codex on every release (TRK-326, TRK-359 a)

Written 2027-01-01, when the branch was ready and the user had not been asked about the push yet. `<repo>` = `/Users/cevin/.claude/skills/coding-team`. Verify state claims before acting on them.

## Task

Plan: `<repo>/docs/plans/2027-01-01-local-route-and-codex-on-every-release.md` (gitignored, `status: in-progress`, checklist ticked). What was built and found: `<repo>/docs/retros/2027-01-01-local-route-and-codex-on-every-release-completion.md`.

**User's words, 2027-01-01:** "yes to local for simple jobs, and always run codex initially. if it goes smoothly, we can try using my local code reviewing model." The last part is TRK-363, later.

## State

- Branch `feat/local-route-and-codex-on-release`, off `ce65c57`. Code ends at `c25b502`; after it only records. Built, reviewed, QA, live checks, Codex review and challenge: all done.
- **Pushing and merging need the user's word, each on its own.**

## Next steps

1. **After the user's yes: push and open the pull request.** A push needs the latest test run and lint run to have passed as plain foreground commands: `python3 -m pytest -q <repo>/hooks/tests/test_posttooluse_dispatcher.py` (51 tests), then `ruff check <repo>`. The body has a test plan and this line:
   `Second-opinion review: c25b5029eb60e5047195bf2a0889502e46de8c24, with challenge`
2. **CI:** `gh pr checks <n> --watch --fail-fast`.
3. **Steps 6 and 7 of `phases/completion.md`:** the run record with `scripts/log-run.py`, then plan `status: complete`. An edit of the frontmatter has to replace the whole `---` block in one Edit.
4. **After the user says merge:** "To merge" in `skills/release/SKILL.md`. Then CI on `main`, close TRK-326, note on TRK-359 that (a) is done.

## Looks broken but is not

- "gave no verdict for Bash: another call in this response was changed": issue that call again alone.
- `~/.claude/CLAUDE.md` is changed and not committed: line 17 is ours, with the user's yes (TRK-369). The other changes in it are not.

## Queued

TRK-270 (Workflow script), the trial of the one-check pipeline by 2027-01-15, TRK-280, 322, 346, 359 (rest), 360 and 369 (`~/.claude`), 361, 362, 363, 365 (claude-local), 366, 367, 368, 370, 371. Two memory notes still need an update after PR #165: `project_compound-allow-no-autoallow-surface` and `feedback_tee-masks-exit-codes`.
