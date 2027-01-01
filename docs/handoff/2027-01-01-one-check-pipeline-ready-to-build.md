# Handoff: ship PR #166, then build TRK-272 (one check per task)

Written 2027-01-01. Repo: `/Users/cevin/.claude/skills/coding-team`. Verify every state claim below before acting on it.

> **Update, later on 2027-01-01:** PR #166 is merged (`1c54a75`), and this checkout is on an up-to-date `main`. Remaining actions 1 and 2 are done. Start at action 3: CI run 53188656501 on `main` was still going. Then action 4.

## Task

1. Merge PR #166 (fixes red CI on `main`) once its CI passes, then watch the CI run on `main`.
2. Build TRK-272 (TRK-269 folded in) from the reviewed plan: `/Users/cevin/.claude/skills/coding-team/docs/plans/2027-01-01-one-check-pipeline-and-calm-rewrite.md`. It is gitignored, so it exists only on this machine. 10 tasks, `status: planned`.

**Done when:** CI is green on `main` after #166; every line of the plan's Completion Checklist is ticked; the TRK-272 branch has a PR with green CI, waiting for the user's "merge".

## State when written

- Branch checked out: `fix/push-tests-pass-on-main`, commit `7032fad`, pushed. PR: https://github.com/cmillstead/coding-team/pull/166. CI was running.
- `main` is at `056ec58` (PR #165). Its CI run 53174401895 failed on two tests in `hooks/tests/test_lib.py`; #166 fixes exactly those. The guard itself is correct and unchanged.
- This handoff file is uncommitted. Commit it on the TRK-272 branch, not on #166.
- TRK-271 and TRK-268 are done. TRK-272 is in progress.

## What the user has approved

- "yes, push it and merge once CI passes": covers pushing #166 and merging it into `main` after CI passes.
- TRK-272 design, option 1: one fresh reviewer per task for both correctness and safety, one round; triage into fix, tracker, or drop; one look at the fix diff; whole-diff QA and Codex at the end.
- Not approved yet: pushing or merging the TRK-272 branch. Ask.

## Remaining actions

1. **Check CI on #166:** `gh pr checks 166 -R cmillstead/coding-team`. Expect `test (3.11)` and `test (3.12)` to pass, about 6 minutes. If one fails, read the full log before acting.
2. **Merge:** `gh pr merge 166 -R cmillstead/coding-team --merge --delete-branch`. Then, in this order: `git -C <repo> fetch origin main:main`, `git -C <repo> checkout main`, `git -C <repo> branch -d fix/push-tests-pass-on-main`.
3. **Watch the run on `main`:** `gh run list -R cmillstead/coding-team --branch main --limit 3`, then wait for the new run to succeed. This was skipped after #165 and the user found out by email. Tell the user the result.
4. **Start TRK-272:** `git -C <repo> checkout -b feat/one-check-pipeline`, flip the plan to `status: in-progress` with ONE Edit that replaces the whole `---` block (a partial frontmatter edit is refused), then run the plan's tasks in order through `/coding-team` Phase 5. Task 1 first. Task 2 is run by the orchestrator and can stop the job.

## Looks broken but is not

- `gh pr checks` straight after opening a PR says "no checks reported". They have not registered yet.
- A commit or push is blocked unless the latest test run and the latest lint run both passed as plain foreground commands. Before each one, run `python3 -m pytest -q <repo>/hooks/tests/test_posttooluse_dispatcher.py` (51 tests), then `ruff check <repo>`.
- The full suite takes about 10 minutes and is moved to the background by default; then it does not count for that gate.
- The engram "Security Audit" emails are a separate, older problem: TRK-293, for an engram session. Updating its packages needs the user's OK.

## Decisions and where they live

- Design ruling and plan status: notes on TRK-272 (`track show TRK-272`).
- Plan review record: end of the plan file. One plan review and two Codex rounds; the last edits were not reviewed again, by the 2-round cap. Codex output: `/private/tmp/claude-501/s/565825594765/scratchpad/codex-plan-272-r1.txt` and `codex-plan-272-r2.txt` in the same folder (scratch, may be cleaned).
- The plan's three open questions run on their defaults, set by me and not ruled by the user: hardening goes to the tracker; replay pass mark 11 of 14; no per-agent effort setting.
- The user was asked not to run `/coding-team` in other sessions while 272 is built, because edits here are live at once everywhere.

## Queued, not started

- TRK-270 (Workflow script) after TRK-272. TRK-280, TRK-322 and TRK-346 are open leftovers. TRK-308 is out of date and can be closed (the plan says why).
- TRK-344: the crashing name is in no `.py` file under `hooks/` any more; it came from a half-finished live edit. Close it, or keep it for "make hook edits atomic".
- Another session asked for a SKILL.md routing row. It goes through `/coding-team`; fit it into plan Task 8 or after.
- Two memory notes still need updating after #165: `project_compound-allow-no-autoallow-surface` and `feedback_tee-masks-exit-codes`.
- Scratch clone to remove when #166 is merged: `/private/tmp/claude-501/s/565825594765/scratchpad/push-tests/clone`.
