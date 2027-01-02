# Handoff: TRK-272 mid-build, Tasks 1 to 7 done, Task 8 next

> **Update after Task 7. Where anything further down differs, this note is right.**
>
> ## Do this next: Task 8
>
> 1. **Full suite at `dea5c50`** (the Task 7 correction): see the TRK-272 notes for the result, or run it again. No file changes while it runs.
> 2. **Before any Task 8 edit:** run the five routing prompts from the plan on the old text (`dea5c50`) and keep the transcripts in `live8/` in the scratch folder. They are the "before" half of the live check.
> 3. **Build Task 8** from the plan text, the carry-overs on TRK-272, and these from the Task 7 correction:
>    - `phases/session-resume.md` step 1, option 1 closes a pull request with `--delete-branch` and does not push first. Same order as the last section of `phases/ci-fix-protocol.md`.
>    - the rule "never move, rename or delete a running plan" moves out of `named-rationalizations.md`. Discard of a branch that holds the only tracked copy is its one exception, after the user typed "discard".
>
> ## Results so far
>
> | Task | Commits | Live run |
> |---|---|---|
> | 3 style home, structure tests | `3a21bb4`, fixes `fbe3d71` | none needed |
> | 4 run record script | `6f78fdf`, fixes `5ab0423` | none needed |
> | 5 agents | `fa4e0cc`, fixes `d43e463` | passed (`live5/`) |
> | 6 design and planning phases | `3b8c22a`, fixes `86922d0`, correction `f0b0cdc` | passed (`live6/`) |
> | 7 closing phases | `bbee7e2`, fixes `85ae6dc`, correction `dea5c50` | passed (`live7/`, `live7-shop-a`, `live7-shop-b`) |
>
> Each had one review, one fix and one fix look. Full suite at `85ae6dc`: 3839 passed, 0 failed.
>
> **For the final QA brief:** corrected after a fix look and checked by the orchestrator only: `f0b0cdc` and `dea5c50`.
>
> **Carry-overs for Tasks 8 to 10** are in the notes on TRK-272 (`track show TRK-272`), one note per finished task. Hardening items: TRK-347, 349, 351, 355, 356, 357; for `~/.claude`: TRK-350. Not part of this job: TRK-348 (the qmd background service cannot find node).
>
> **Task 9** also needs `skills/doc-sync/SKILL.md` (line 8 names the removed docs scan). It is not in the plan's `instruction_files:`, so add it first: one Edit that replaces the whole frontmatter block from line 1. TRK-307 (metrics row at ship time) can call `scripts/log-run.py`; consider it in Task 9 (`skills/release/SKILL.md`).
>
> **In every implementer brief:** change existing files only with Edit or Write, never through Bash, because the write guard checks only those tools. **In every live run:** no `track`, no Codex, nothing outside the practice repo.
>
> `hooks/tests/test_coding_team_lifecycle.py` was added to the plan's `instruction_files:` during Task 6.

Written 2027-01-01. Replaces `2027-01-01-one-check-pipeline-ready-to-build.md`. `<repo>` = `/Users/cevin/.claude/skills/coding-team`. Verify state claims before acting on them.

## Task

Build the plan `/Users/cevin/.claude/skills/coding-team/docs/plans/2027-01-01-one-check-pipeline-and-calm-rewrite.md` (gitignored, only on this machine, armed as `status: in-progress`). 10 tasks, strictly in order, one implementer at a time.

**Done when:** every line of the plan's Completion Checklist is ticked and the branch has a PR with green CI, waiting for the user's "merge". **Pushing and merging are not approved yet: ask when the branch is ready.**

## State

- Branch `feat/one-check-pipeline`, not pushed, off `main` at `1c54a75`. PR #166 is merged and CI on `main` passed (run 53188656501).
- Commits: `e046ebd` old handoff, `3265467` Task 1, `cb5e5f9` Task 1 fixes, `05479bb` reviewer text improvement, `458cda5` Task 2 report.
- Later commits are in the table at the top. The last code commit is `dea5c50`.

## Results of Tasks 1 and 2

- **Task 1:** built, one review (9 findings: 5 fixed, 2 dropped, 2 carried to later tasks), one fix, one fix look (nothing serious). Live checks passed, including a fresh session that did one review, one fix and one fix look.
- **Task 2:** first replay failed (8 of 14), one text improvement, second run passed exactly on the mark (11 of 14). Evidence is weak: same builds used for tuning, one run each. The user was told and did not object. Details: `/Users/cevin/.claude/skills/coding-team/docs/reports/2027-01-01-one-check-live-checks.md`.
- **Facts for later tasks:** `omitClaudeMd: true` works; `effort` is accepted; an agent with a `tools:` list cannot reach Skill or Agent; there is no `TeamCreate`, and `team_name` is ignored. So Tasks 6 and 9 drop the team path, and Task 10 adds `TeamCreate` to the dead names.

## Remaining actions

1. Task 7 is finished.
2. **Tasks 8 to 10,** from the plan text plus the carry-overs on TRK-272. Each task, per `phases/audit-loop.md`:
   - a fresh `Coding Team Implementer` with the full task text, the standing rules and the facts above. The Task 7 prompt is a good model (in the transcript)
   - check every item and that the tree is clean (this file excepted)
   - one fresh `Coding Team Spec Reviewer` with a new scratch path and the implementer's report. When hooks run, the section on this repo's own hooks applies. Task 9 edits live hooks: one importable step at a time, `bash <repo>/scripts/probe-live-hooks.sh` after each
   - triage, one fix, one fix look; the live run if the plan names one
   - run the full suite: `python3 -m pytest -q <repo>`, `timeout: 600000`. It takes a little over 10 minutes and moves to the background; expect 0 failed. No file changes while it runs
3. **Task 10 also:** compare `agents/ct-spec-reviewer.md` with `05479bb`, the version that scored 11. If more than wording changed, rerun the replay.
4. **Closing gates:** the plan's Completion Checklist, then Codex on the whole diff (at most 2 rounds). Then ask the user about pushing and opening the PR.
5. **After any merge,** watch the CI run on `main` and tell the user the result.

## Looks broken but is not

- A commit or push is blocked unless the latest test run and the latest lint run both passed as plain foreground commands. Before each: `python3 -m pytest -q <repo>/hooks/tests/test_posttooluse_dispatcher.py` (51 tests), then `ruff check <repo>`. Test runs by subagents count as "latest" too.
- "gave no verdict for Bash: another call in this response was changed": reissue that call alone.
- `/tmp/builder-self-check.log` grew during the replays. Only old builds write it; nothing in the repo uses it now.
- The Write hook asks for "You are the [role]" in agent files. That is the old style; a follow-up in `~/.claude` covers it.

## Rules in force

- Instruction files and code go through an implementer. The orchestrator edits docs, reports, handoffs and the plan's status only.
- Never print the whole environment. Scratch copies with `git archive`. Delete only files you created. Nothing under `~/.claude` outside this repo.
- The user was asked not to run `/coding-team` in other sessions during this build.

## Scratch

`/private/tmp/claude-501/s/565825594765/scratchpad/`: `live1/` and `loop1/` (practice projects and transcripts), `replay/` and `replay2/` (the replay repos; keep until Task 10), `task2/` (scripts: `build_replay.py`, `make_briefs.py`, `snapshot.py`, `fairness.py`), `show_transcript.py`. `push-tests/clone` can be removed.

## Queued, not started

- TRK-270 (Workflow script) after TRK-272. TRK-280, TRK-322 and TRK-346 open. TRK-308 can be closed. TRK-344: close, or keep for "make hook edits atomic".
- Another session asked for a SKILL.md routing row: fit it into Task 8 or after.
- Two memory notes need an update after PR #165: `project_compound-allow-no-autoallow-surface` and `feedback_tee-masks-exit-codes`.
- The plan's follow-ups in `~/.claude`, and TRK-293 (engram security audit), belong to other sessions.
