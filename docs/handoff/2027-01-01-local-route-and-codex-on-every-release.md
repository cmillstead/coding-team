# Handoff: local route, and Codex on every release (TRK-326, TRK-359 a)

Written 2027-01-01, after the build commit of Task 1, before its review. `<repo>` = `/Users/cevin/.claude/skills/coding-team`, `<scratch>` = `/private/tmp/claude-501/s/565825594765/scratchpad`. Verify state claims before acting on them.

## Task

Build the plan `<repo>/docs/plans/2027-01-01-local-route-and-codex-on-every-release.md` (gitignored, armed as `status: in-progress`). Tier Medium.

1. **Codex on every release:** `/release` runs the Codex review for every change above Trivial, also without a plan, and on "merge it".
2. **The local route:** simple code jobs go to the user's local model by `~/.claude/skills/local/coding-team-route.md`.

**User's words, 2027-01-01:** "yes to local for simple jobs, and always run codex initially. if it goes smoothly, we can try using my local code reviewing model." The last part is TRK-363, later.

**Done when:** both tasks are built and reviewed, live checks A to F pass, QA and Codex on the whole diff are settled, the Completion Checklist is ticked, and a PR has green CI. **Pushing and merging are not approved: ask the user when the branch is ready.**

## State

- TRK-272 is finished: PR #167 merged as `ce65c57`, CI on `main` green, tracker items closed.
- Branch `feat/local-route-and-codex-on-release`, off `ce65c57`, not pushed. Baseline at `ce65c57`: 3872 passed, 0 failed, 19 skipped, 1 xfailed.
- **Task 1 is built and committed as `ddb707e`, status DONE, not reviewed yet.** Report: `<scratch>/trk326/build1/report.md`. Nothing is running.
- Plan reviews are done: one plan review (7 findings, settled) and two Codex rounds (8 and 6 findings, settled or rejected with reasons in the plan). No third round.

## Next steps

1. **Start with the review of Task 1,** range `ce65c57..ddb707e`. Points from the builder's report to settle in the triage:
   - The challenge prompt says `git diff <base>`, which compares the two tips. If the base has moved on, it shows other people's changes reversed. `git diff --merge-base <base>` or `<base>...HEAD` avoids it. Not run. Likely a real defect, because "To merge" fetches the base without merging it.
   - `phases/execution.md:174` and `:188` still use `main` for the final tier and the QA diff. Older than this job: tracker.
   - Two additions beyond the brief, both sensible: `phases/completion.md` merges only by "To merge" in `/release`, and only a full hex id from a PR body counts.
2. **Task 1, the loop in `phases/audit-loop.md`:** one fresh `Coding Team Spec Reviewer` (brief: task text from the brief file, the implementer's report, commit range, a new scratch folder), triage, one fix, one fix look.
3. **Full suite:** `python3 <scratch>/suite.py` as a background Bash call. It runs 6 parts at once in under 4 minutes and prints one line per part. Start it directly and not from a shell script with `&`: bash then ignores SIGINT in the children and one probe test fails.
4. **Task 2:** brief `<scratch>/trk326/brief-task2.md`, then the same loop. The dispatch prompt of Task 1 had these extras, reuse them: work on the branch, change existing files only with Edit or Write, `git grep` in place of a recursive grep, no background command left running, no Codex, no `track`, never print the environment, commit with the TRK id and the Co-Authored-By line, do not push.
5. **Live checks:** `python3 <scratch>/live326/live.py new <commit> A B C D E F-vague F-plan F-failing F-bug` as a background call. Each check is a fresh session in its own practice repo, all at once; results are printed and in `<scratch>/live326/new/<check>/summary.txt`. What has to come out is in the plan, "Live checks". Compare the plan tokens of A for TRK-326.
   - **Old text, already done** (`<scratch>/live326/old`, `old2`): A goes to Phase 4 and does not use the local model. **D merges without any Codex review: this is the real gap.** C runs Codex with the old text too, because the user's global CLAUDE.md asks for it, so C shows no before and after; D does. Say so when you tick the checklist line.
   - The two endings of C and D were made neutral after the first run. `CT_CI_WATCH_DISABLE=1` is set since the old D run started a real CI watcher; that one was stopped and its lock file removed.
   - `claude-local ask "Reply with ok."` answered "ok" on 2027-01-01.
6. **QA on the whole diff, then Codex** review and, because the gate is about permission to ship, decide about the challenge by `phases/task-weight.md`. Codex read-only: `codex review -c 'sandbox_mode="read-only"' -c 'shell_environment_policy.inherit="core"' --base origin/main`. This also shows whether a remote base name is accepted, which the new text relies on.
7. **Then** the Completion Checklist, the summary, and ask the user about push and PR.

## Looks broken but is not

- A commit or push needs the latest test run and the latest lint run to have passed as plain foreground commands: `python3 -m pytest -q <repo>/hooks/tests/test_posttooluse_dispatcher.py` (51 tests), then `ruff check <repo>`.
- "gave no verdict for Bash: another call in this response was changed": issue that call again alone.
- An edit of the plan's frontmatter has to replace the whole `---` block in one Edit.
- `<scratch>/suite.bpwLfl` holds a run with 1 failure. The cause was the old shell runner, see step 3.

## Decisions and side finds, with their home

- A running plan without a `Second-opinion review` line no longer counts as settled. In the plan, Task 1.
- The record of a review is the commit Codex reviewed, kept in the session and in one line of the PR body. In the plan.
- `coding-team-route.md` is out of date in five places: TRK-365, repo claude-local. Not touched here.
- Hung searches: a test makes a FIFO inside the repo, and a recursive grep that runs at the same moment hangs for good. TRK-366. Four such searches of finished agents were stopped on 2027-01-01.

## Queued

TRK-270 (Workflow script), the trial of the one-check pipeline by 2027-01-15, TRK-280, 322, 346, 359 (rest), 360 (`~/.claude`), 361, 362, 363, 365, 366. Two memory notes still need an update after PR #165: `project_compound-allow-no-autoallow-surface` and `feedback_tee-masks-exit-codes`. This job is not that trial: it is work on coding-team itself.
