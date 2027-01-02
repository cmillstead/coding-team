# Completion Summary: one check per task, and calm instructions (TRK-272, with TRK-269)

Branch `feat/one-check-pipeline`, plan `docs/plans/2027-01-01-one-check-pipeline-and-calm-rewrite.md` (not in git). Live checks, replay scores and the size table: `docs/reports/2027-01-01-one-check-live-checks.md`.

**Tasks reviewed:** 9 of 9. Task 2 was the replay of the new reviewer, with nothing to review
**What changed:** each task gets one fresh review, one triage, one fix and one look at the fix. At the end there is one QA review of the whole diff, then Codex. Instruction text went from 6009 to 4844 lines, and shouted lines from 367 to 26.
**State at the end:** 3872 tests passed, 0 failed, 19 skipped, 1 xfailed. Ruff, `check-indexes.py`, `check-model-tiers.py` and the live hook probe pass.

## Recurring patterns

- **Rules that say different things in two files** came up in most tasks: a phase and a skill, a router and a phase, README and code. Resolution: one home per rule, and pointers elsewhere. `check-indexes.py` catches paths that are gone, but not two rules that disagree.
- **Fixes add mistakes of their own.** The fix looks of Tasks 6, 7, 8 and 9 and of the QA fixes each found something small to correct. Task 7 had three real defects in new text about closing a plan. Deleting that text in favour of one rule ("the plan stays where it is") solved all three.
- **Steps that a stopped session would skip.** The resume text read progress from commits alone, so a stop between build and review lost the review.

## Codex

One round. The review raised 1 point, which was false: the readers handle `null` totals. The challenge raised 7, none accepted as a defect. Four are the chosen design or planned: triage without asking, the last correction not being reviewed again, no separate security reviewer per task, and 500 lines for SKILL.md. One is harmless, and two are hardening items on TRK-361.

## Tracker items opened (hardening, and problems that were there before)

TRK-347, 349, 351, 355, 356, 357, 358, 359, 361, 362. For `~/.claude`: TRK-350, TRK-360.

## Corrected without a review (checked by the orchestrator only)

- `f0b0cdc`, `dea5c50`, `c47986c`, `60e388a`: corrections after the fix looks of Tasks 6 to 9. The final QA review saw them later as part of the whole diff.
- `440adfd`: the session resumes on its own branch, and autoplan waits for the one approval. Only Codex saw it afterwards.

## Not proven yet

- The replay score of the new reviewer is 11 of 14, exactly the pass mark. It was measured on the builds that were also used to tune it, with one run each.
- Whether the new pipeline is better on real work. The first real Medium task after the merge is the trial, within 14 days.

## Gates not run

None. The plan review, QA, Codex review and Codex challenge all ran.
