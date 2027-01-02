# Planning: Codex Review and Hand-Over

> Loaded from `phases/planning.md`, when the plan has been saved and, above Trivial, reviewed.

## 1. Codex review of the plan

| Planned tier (`phases/task-weight.md`) | What to do |
|---|---|
| Medium, Large | Run `/second-opinion review` on the plan file. It is required, so do not ask |
| Trivial, Small | Skip it |

The review of the plan before this one looked for gaps and contradictions, with the same model that wrote the plan. Codex is a different model and sees what this one overlooks, so neither review replaces the other. Only the tier, a missing Codex or the user skips it. That a plan looks small, or that there is a hurry, is not a reason.

**Is Codex there?** Check with `command -v codex >/dev/null 2>&1`. If it is not, print "Codex unavailable — plan Codex gate skipped" and go on with step 2. If it is installed but cannot run (not logged in, a usage limit, a crash), show the user the exact error and wait for their choice: 1. they solve it and you run the review, or 2. they skip it. Do not skip it on your own, because the review is required. Their skip is not written on the plan's checklist line, which stands for the finished diff.

**User override.** If the user has said in this session "never ask about second opinion" or "skip second-opinion gates", skip the review of plans for the rest of the session, and do not argue. This covers plans only. The review of the finished diff is skipped on the plan's checklist line, as `phases/post-execution-review.md` describes.

**Say what you are doing.** Look for risk signals in the plan, so that the user sees why this review matters. They do not decide whether it runs.

| Signal | How to see it |
|---|---|
| 5 or more files | Count the files in the tasks |
| New security surface | Tasks touch files for auth, payment, encryption, session, token, CORS or CSP |
| Instruction files | Tasks touch `phases/*.md`, `agents/*.md`, `skills/*/SKILL.md`, `CLAUDE.md` or `SKILL.md` |
| Database changes | Tasks create or alter a schema, a migration or an index |
| The user wants it | They said "codex", "second opinion" or "cross-model" in this session |

> **Plan saved to `docs/plans/<actual path>`.** [This plan touches N files / changes security code / ...]
>
> Running `/second-opinion review` on it, as tier <tier> requires.

**Afterwards,** every finding is fixed in the plan, or gets a reason why it is false. Deferring one is the user's decision. `/second-opinion` sets the number of rounds; what is still open then goes to the user with your recommendation. The plan is still `planned`, so leave its Completion Checklist alone: that box stands for the review of the finished diff.

## 2. Hand over to Phase 5

**On the autoplan path only** (`SKILL.md`, Step 3), this is the one approval gate: put the decisions you collected to the user and wait for the answer before you go on. If the user decides something differently, put it into the plan first. If you collected none, say so and ask for a go, because this is the only approval on this path.

Print this:

> **Plan ready: `docs/plans/<actual path>`.** Continuing with Phase 5, execution.

Then go straight on. What needed the user's approval was approved in Phases 1 and 2 or at the autoplan gate above, or came fully specified in the request; the plan needs no approval of its own. Do not summarise it and do not wait for a word to proceed.

Read `phases/execution.md` now and start with its first step.
