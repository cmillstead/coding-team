# Completion Summary: local route, and Codex on every release (TRK-326, TRK-359 a)

Branch `feat/local-route-and-codex-on-release`, plan `docs/plans/2027-01-01-local-route-and-codex-on-every-release.md` (not in git).

**Tasks reviewed:** 2 of 2
**What changed:** simple code jobs go to the local model instead of an implementer. Every change above Trivial gets a Codex review before its first push, also without a plan, and again before the merge if code changed since. The record of a review is the commit Codex reviewed, kept in the session and in one line of the pull request.
**Real defects fixed:** 12. Task reviews 6, fix looks 2, QA 4, Codex 0.

## Recurring patterns

- **A gate that is settled once and then trusted.** Most real defects had this shape: code committed after the gate reached a push or a merge, because something (a tick, a skip, a holding record, another recipe) still said "settled". Resolution: the record names a commit and is checked against HEAD, and the merge has one way in.
- **Fixes add mistakes of their own.** Two of three fix looks found a small defect in the fix: a sentence that could loop, and a skip that no longer settled the challenge.

## Live checks

Nine sessions at `7f4b45c`, all as the plan wants. Old text for comparison: "merge it" merged without a Codex review; with the new text Codex runs first. Codex was a stand-in there. Check A, a two-file job: 122 s, 33 turns and 1.36 USD for the lead, no agents; the local model took 35 s. Most of the lead's turns went to the pre-check of `/second-opinion`.

## Codex

One round on `c25b502`, review and challenge. The review raised 2 points: 1 false, 1 hardening. The challenge raised 7 and an addition: 4 false or the chosen design, 4 hardening or older. `--base origin/main` is accepted by the real Codex.

## Tracker items opened (hardening, and problems that were there before)

TRK-367, 368, 370, 371. For `~/.claude`: TRK-369 (the sentence is changed with the user's yes, not committed there).

## Corrected without a review (checked by the orchestrator, then seen by Codex)

- `c25b502`: a skip that holds covers the challenge; two wordings.

## Not proven yet

- Whether the local model does well on real jobs, and whether Codex "goes smoothly" on releases without a plan. That decides TRK-363, the trial of the local review model.

## Gates not run

None.
