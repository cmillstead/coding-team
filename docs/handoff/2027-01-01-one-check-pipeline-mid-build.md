# Handoff: TRK-272, built and checked, waiting for the user's word on push

> **Update after the Codex review. Where anything further down differs, this note is right.**
>
> ## Do this next
>
> **All 10 tasks are built and every gate has passed at `400a7fa`. Not pushed. No approval yet to push or merge.**
>
> 1. **Codex is done, one round, no fixes.** The review had 1 finding, which was false. The challenge had 7, none accepted: 4 are the agreed design, 1 is harmless, 2 are small hardening items on TRK-361. Details are in the last note on TRK-272. The plan's Completion Checklist is ticked.
> 2. **Ask the user: may the branch be pushed and a PR opened?** After a yes: follow `phases/completion.md` from step 4 (completion summary in `docs/retros/`, commit, then `/release`), record the run with `scripts/log-run.py`, set the plan to `complete` last. Merge only on the user's own word.
> 3. **Two questions that can wait until after the PR,** each its own small job:
>    - TRK-326: a routing row in `SKILL.md` for simple code jobs to the local model. The item quotes a user approval; confirm it
>    - TRK-359 a: `/release` without a plan skips Codex and does not say so, while the user's global rules want that review for every real change
> 4. Corrected after a fix look and checked by the orchestrator only: `f0b0cdc`, `dea5c50`, `c47986c`, `60e388a` (all four were then in the whole-diff QA) and `440adfd` (only Codex saw it after that).
> 5. Full suite: 6 parts at once, each its own background Bash call, `python3 -m pytest -q` with files from `hooks/tests/`. Expected 170, 1224, 302, 361, 1057, 758.
>    - 1: `test_probe_live_hooks.py`; 2: `test_git_safety_guard.py`
>    - 3: `test_hook_health_check.py`, `test_hook_contract_probe.py`, `test_deploy_symlinks.py`, `test_session_start_dispatcher.py`, `test_prompt_dispatcher.py`
>    - 4: `test_clean_tree_gate.py`, `test_write_guard.py`, `test_active_plan.py`, `test_graduated_checks.py`, `test_c5_detect.py`
>    - 5: `test_ci_watch.py`, `test_ci_orphan_detector.py`, `test_lib.py`, `test_engram_pretool_inject.py`, `test_engram_session_start.py`, `test_codesight_hooks.py`, `test_lint_warning_enforcer.py`
>    - 6: the repo root with `--ignore=<path>` for every file above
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
> | 8 router, tier ladder | `7ecac4f`, fixes `86513e6`, correction `c47986c` | passed (`live8/`: old text 4 of 5 routed right, new text 5 of 5, and 7 of 7 after the fixes) |
> | 9 skills, line cap | `069f4bb`, `8d4b4de`, fixes `11eb079`, `8aed15c`, `88f5de7`, correction `60e388a` | none needed; live hook probe passed |
> | 10 README, matrix, dead name | `3fd95f5`, `c36f3d4`, `b77fdf9`, fix `1a36870`, report `d7c9c84` | none needed |
> | Final QA of the whole diff | 11 findings, 7 accepted, fix `84e94e0`, one correction after the fix look | n/a |
>
> Each had one review, one fix and one fix look. Full suite at `07f1a02` (after Task 8): 3839 passed, 0 failed.
>
> **For the final QA brief:** corrected after a fix look and checked by the orchestrator only: `f0b0cdc`, `dea5c50`, `c47986c` and `60e388a`.
>
> **Carry-overs for Tasks 8 to 10** are in the notes on TRK-272 (`track show TRK-272`), one note per finished task. Hardening items: TRK-347, 349, 351, 355, 356, 357, 358, 359, 361, 362; for `~/.claude`: TRK-350, TRK-360. Not part of this job: TRK-348 (the qmd background service cannot find node).
>
> TRK-307 (metrics row at ship time) is left as its own item, not part of Task 9.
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
- Later commits are in the table at the top. The last one before Task 10 is `60e388a`.

## Results of Tasks 1 and 2

- **Task 1:** built, one review (9 findings: 5 fixed, 2 dropped, 2 carried to later tasks), one fix, one fix look (nothing serious). Live checks passed, including a fresh session that did one review, one fix and one fix look.
- **Task 2:** first replay failed (8 of 14), one text improvement, second run passed exactly on the mark (11 of 14). Evidence is weak: same builds used for tuning, one run each. The user was told and did not object. Details: `/Users/cevin/.claude/skills/coding-team/docs/reports/2027-01-01-one-check-live-checks.md`.
- **Facts for later tasks:** `omitClaudeMd: true` works; `effort` is accepted; an agent with a `tools:` list cannot reach Skill or Agent; there is no `TeamCreate`, and `team_name` is ignored. So Tasks 6 and 9 drop the team path, and Task 10 adds `TeamCreate` to the dead names.

## Remaining actions

1. See "Do this next" at the top; the tasks are all built.
2. **After any merge,** watch the CI run on `main` and tell the user the result.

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

- TRK-270 (Workflow script) after TRK-272. TRK-280, TRK-322 and TRK-346 open. TRK-308 is closed. TRK-236 closes with the merge. TRK-326 is the routing row: its text quotes the user's decision card of 2026-12-31 ("Yes, simple jobs go local"); confirm with the user. TRK-344: close, or keep for "make hook edits atomic".
- Another session asked for a SKILL.md routing row: needs the user's own word first (see the top).
- Two memory notes need an update after PR #165: `project_compound-allow-no-autoallow-surface` and `feedback_tee-masks-exit-codes`.
- The plan's follow-ups in `~/.claude`, and TRK-293 (engram security audit), belong to other sessions.
