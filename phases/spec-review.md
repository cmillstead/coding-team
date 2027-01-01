# Phase 3: Spec Review

You write the approved design up as a spec and have it reviewed. The user approved the design in Phase 2, so this phase does not ask for approval again: a third question about the same design brings out nothing new and stops the work.

## 1. Write the spec

Save it to `docs/plans/YYYY-MM-DD-<feature>-design.md` in the **main repo root**, not in a worktree.

**Name the owner of every seam.** Where two agents will build two sides of something, the spec says which one owns what lies between them: the shared file, the data contract or the API boundary. Without an owner each half can be right and the whole still fails. Add a missing owner before you go on.

## 2. One review, one fix

There is no diff yet, so the planned tier decides (`phases/task-weight.md`).

| Planned tier | What to do |
|---|---|
| Medium, Large | Review the spec as below |
| Trivial, Small | No spec review. Small has a design note in the plan instead of a spec |

1. Dispatch one reviewer, `subagent_type: "Coding Team Spec Doc Reviewer"` (`agents/ct-spec-doc-reviewer.md`), with the path of the spec and the working directory. If it reports BLOCKED, give it what is missing and send it again; that is not a second review.
2. Check each finding against the spec and fix the ones that hold. One that is false gets its reason in writing. So does one you would defer, and it counts as still open.
3. There is no second review. What is still open after your fix goes to the user, with your recommendation.

## 3. Codex, when the architecture is new

This is the case if the spec brings in a new service, a new data flow, a new external integration or a new database schema. Codex is then asked before the plan exists, because a flaw in the architecture is cheaper to fix now. That is decided, so do not ask.

1. Check that Codex is there: `command -v codex >/dev/null 2>&1`. If it is not, or nothing in the architecture is new, go on with step 4 without comment.
2. Print what led to it:

> This spec introduces new [services / data flows / integrations / schemas]. Running `/second-opinion consult` before planning.

3. Run `/second-opinion consult "Review this design spec for architectural risks, missing edge cases, and unstated assumptions: <spec path>"`, and work the findings that hold into the spec.

## 4. Hand over to Phase 4

Print this:

> **Spec written and reviewed: `docs/plans/<actual path>`.** Continuing with Phase 4, the implementation plan.

Then go straight on. Do not summarise the spec and do not wait for a word to proceed. If the user asks for a change to the spec on their own, stay in this phase and make it, but do not invite it.

Read `phases/planning.md` now and start with its first step.
