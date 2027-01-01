# Handoff: TRK-272 mid-build, Tasks 1 to 6 done, Task 7 next

> **Update after Task 6. Where the text below differs, this note is right.**
>
> | Task | Commits | Live run |
> |---|---|---|
> | 3 style home, structure tests | `3a21bb4`, fixes `fbe3d71` | none needed |
> | 4 run record script | `6f78fdf`, fixes `5ab0423` | none needed |
> | 5 agents | `fa4e0cc`, fixes `d43e463` | passed (`live5/`) |
> | 6 design and planning phases | `3b8c22a`, fixes `86922d0`, correction `f0b0cdc` | passed (`live6/`) |
>
> Each had one review, one fix and one fix look. Full suite at `86922d0`: 3839 passed, 0 failed; `f0b0cdc` changes only wording.
>
> **For the final QA brief:** `f0b0cdc` was corrected after a fix look and checked by the orchestrator only.
>
> **Carry-overs for Tasks 7 to 10** are in the notes on TRK-272 (`track show TRK-272`). Hardening items: TRK-347, 349, 351, 355, 356; for `~/.claude`: TRK-350. TRK-307 (metrics row at ship time) can call `scripts/log-run.py`; consider it in Task 9 (`skills/release/SKILL.md`).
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
- Full suite at `cb5e5f9`: 3652 passed, 19 skipped, 1 xfailed. Not rerun in full since; only agent text and a report changed.
- **Task 3 was being built when this was written**, by agent `a2bd2385b82d1cb87`, base `458cda55be5c486170ad4320591d660d235209ae`. Its report also lands in `/private/tmp/claude-501/s/565825594765/scratchpad/task3/implementer-report.md`.
- This handoff file is uncommitted. Commit it after Task 3's commit, not during.

## Results so far

- **Task 1:** built, one review (9 findings: 5 fixed, 2 dropped, 2 carried to later tasks), one fix, one fix look (nothing serious). Live checks passed, including a fresh session that did one review, one fix and one fix look.
- **Task 2:** first replay failed (8 of 14), one text improvement, second run passed exactly on the mark (11 of 14). Evidence is weak: same builds used for tuning, one run each. The user was told and did not object. Details: `/Users/cevin/.claude/skills/coding-team/docs/reports/2027-01-01-one-check-live-checks.md`.
- **Facts for later tasks:** `omitClaudeMd: true` works; `effort` is accepted; an agent with a `tools:` list cannot reach Skill or Agent; there is no `TeamCreate`, and `team_name` is ignored. So Tasks 6 and 9 drop the team path, and Task 10 adds `TeamCreate` to the dead names.

## Remaining actions

1. **Finish Task 3.** If the agent has reported, or its commit is there (`git -C <repo> log --oneline -5`), go on. If it stopped halfway, do not discard its edits: resume it with SendMessage, or hand the dirty tree to a new implementer. Then, per `phases/audit-loop.md`:
   - check every item and that the tree is clean (this file excepted)
   - send one fresh `Coding Team Spec Reviewer` with a new scratch path and the implementer's report verbatim. Task 3 changes hook tests, so the section on this repo's own hooks applies
   - triage, one fix, one fix look
   - run the full suite: `python3 -m pytest -q <repo>`, `timeout: 600000`. It takes a little over 10 minutes and moves to the background; expect 0 failed
2. **Tasks 4 to 10,** the same way, from the plan text. Use a fresh implementer per task, and give it the full task text, the standing rules and the facts above. The Task 3 prompt is a good model (in the transcript).
3. **Carry-overs, not in the plan text:**
   - Task 7: `phases/session-resume.md` recovery table resumes at task N+1, or at Phase 6, from commits alone. A session that stops between build and review then skips that review, or QA.
   - Task 7: `phases/execution.md`, the full-suite re-run after QA fixes (about line 179) has no rule for a fix made because that run is red. Point it at the rule in "Close the task".
   - Task 4: until it lands, the metrics template in `phases/completion.md` has no value for "fixed".
   - Task 10: compare `agents/ct-spec-reviewer.md` with `05479bb`, the version that scored 11. If more than wording changed, rerun the replay.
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
