# Phase 5: Execution

Present to user:

> "Design and plan complete. Beginning execution."
>
> If the plan meets the `/worktree` threshold (5+ files across 3+ directories), print: "Setting up an isolated worktree — this plan touches N files across M directories."

## Before the first task

### The plan carries its gates

A build that arrives with a plan skips Phase 4, so nobody re-derives what the plan asserts. Check that the plan carries each of these that applies:

- (a) a site inventory for any claim about scope
- (b) a computability spike for any frozen rule of the form "test/guard shall verify X"
- (c) a design sheet and a cross-model paper review for any structural component
- (d) a construction-over-policing consideration for any enforcement design
- (e) a stop-line, set in advance, for the review loop it will enter

If one that applies is missing, return to planning and add it. Only a Trivial change is exempt: one file, 20 lines or fewer, and no risk signal (`phases/task-weight.md`). The reason is in `reference/process-rules-enforcement-design.md`.

### Codex has reviewed the plan

At planned tier Medium and above, check that `/second-opinion review` ran on the plan. If Codex is available and it did not run, run it now against the plan file. An approved plan is not yet a reviewed one: the two gates are independent. The user override in `phases/planning-next-steps.md` applies here too, and so does its rule for a Codex that is installed but cannot run. If the user chose there to skip, do not ask again.

### Worktree

Apply the `/worktree` threshold to the plan's task list: 5+ files across 3+ directories -> set one up by following the `/worktree` skill (`skills/worktree/SKILL.md`). Below the threshold -> work in place. The threshold decides; do not ask.

### Feature branch

Execution never starts on main or master. If that is the current branch, create a feature branch first: `git checkout -b <feature-name>`.

### Record the starting dirt, then arm the plan

1. For every worktree in `git -C <repo-root> worktree list --porcelain`, record the output of `git -C <worktree> status --porcelain --untracked-files=all`. Paths that are dirty now are not an implementer's work, and the clean-tree check below subtracts them.
2. With the Edit tool, change the plan's frontmatter from `status: planned` to `status: in-progress`. At that moment `hooks/clean-tree-gate.py` takes the same snapshot for its own check at the end.
3. Re-read the plan and confirm that `status: in-progress` stands between the leading `---` lines. Exactly one plan may be armed: if another also says `in-progress`, the lifecycle hook fails closed, so mark the stale one `complete` before you dispatch.

From here until the plan is `complete`, `hooks/write-guard.py` blocks every Edit and Write to an instruction file that the plan does not list, by its exact path, under `instruction_files:`. What counts as one is under "Instruction files" in `phases/plan-format.md`. The guard does not know who is editing, so it blocks a subagent just the same: sending the edit to an agent settles who makes it, not whether it is allowed.

When it blocks an edit that belongs to the job, and the reviewed plan covers that edit, the path is added to the list. An implementer does that, as with everything in the plan that is not listed for you under "Who does what". The other ways out are letting the plan reach `status: complete` in the normal way, and repairing the frontmatter of a stale plan. The override `WRITE_GUARD_ALLOW_INSTRUCTION_EDIT=1` is for an emergency, when the guard itself is stuck: it opens every instruction file for the whole session.

### Known limits of the plan-file gate

The gates work only while the hooks can find the armed plan in `docs/plans/` of the main checkout. Little stops you from breaking that by accident, so these rules do:

- **Leave a running plan where it is.** Never move, rename, delete or cut it short while it is `in-progress`, and change its frontmatter only as this file and `phases/completion.md` say. Without it the write guard and the Codex gate are off, and nobody notices. To abandon a plan, ask the user; it is then closed with `status: complete`. There is one exception: "Discard" in `phases/completion.md` deletes a branch that may hold the only tracked copy of the plan, after the user typed "discard".
- **Never change the working directory to get past a gate.** `hooks/coding-team-lifecycle.py` looks for the plan from the working directory, so from elsewhere it finds none and lets everything through. That is a bypass (`rules/hook-bypass.md`).
- **Do not run the pipeline from a bare repo.** It has no working tree and no `docs/plans/`, so the hooks find no plan and no gate is active.
- If one of these limits gets in the way of real work, tell the user and open a tracker item. Do not work around it quietly.

## Who does what

You are the orchestrator. Implementers write the code, a reviewer checks it, and you dispatch, run the full suite, and decide what happens to findings. Each agent works alone on a task the plan has already cut out, so these are plain subagents, one implementer at a time.

**Dispatch by registered type.** Pass the `name:` from the agent's file as `subagent_type`. The agent then starts with its own instructions and tools, and your prompt carries only what is specific to this task.

| Agent | `subagent_type` | File |
|---|---|---|
| Implementer | `Coding Team Implementer` | `agents/ct-implementer.md` |
| Task reviewer, and the fix look | `Coding Team Spec Reviewer` | `agents/ct-spec-reviewer.md` |
| Final QA | `Coding Team QA Reviewer` | `agents/ct-qa-reviewer.md` |

Keep each `agentId`. `phases/completion.md` uses it to stop an agent that is still running at the end.

**What you do yourself** during Phase 5 is limited to:

- **Agent, SendMessage, TaskCreate, TaskList, TaskUpdate, TaskStop** — dispatch and coordinate.
- **Read** — read files for context.
- **Bash** — git, the test suite and linter, and the other commands the phase files give. Not for editing files.
- **Edit and Write**, for these files only:
  - `~/Documents/obsidian-vault/`
  - `memory/`, unless the file is itself a behavioral instruction file
  - in the plan, which was written in Phase 4, only the `status:` line of the frontmatter and the `Second-opinion review` line in the Completion Checklist
  - scratch files outside any armed repo. The guard looks at the repo a file really belongs to, so a path under `/tmp` that is part of an armed repo, also through a linked worktree or a symlink, is guarded like any other file in it.
  - source code of ≤20 lines in 1 file, as a small correction while a task is being worked on, or while a task or the final QA review is being settled. Where a step leaves it only to an implementer or a fix agent, that step holds.

A task of the plan always goes to an implementer, however small it is, and gets its review (`phases/audit-loop.md`). So does everything else: instruction files and hooks whatever the size, because one line there changes how every later run behaves, and source changes over 20 lines or in more than one file. An edit of yours outside these limits has skipped the review, so an agent redoes that task. The full routing table is "Phase 5 Edit Routing" in `SKILL.md`.

## Baseline

Run the full test suite before the first task and record the exit code and output. Do not start until it is green.

- Send a fix agent to each cluster of failures. It does not matter how old a failure is.
- A flaky test counts as failing. The fix makes it deterministic: remove the race, isolate the shared state, control the clock.
- If a fix needs architectural changes beyond the scope, report BLOCKED to the user with the test names and how they fail. Whether to defer is the user's decision.

## For each task

### 1. Green suite, base commit

The suite is green before every task, by the same rules as the baseline. The run that closed the previous task counts if nothing was committed since. Record the base commit: `git rev-parse HEAD`.

### 2. Context

Explore with the `codesight-mcp` CLI before you read files, then read only the sections the implementer's prompt needs:

```
codesight-mcp search-symbols "name" --repo .
codesight-mcp get-file-outline "file" --repo .
codesight-mcp get-callers "symbol" --repo .
codesight-mcp get-call-chain "from" "to" --repo .
codesight-mcp search-text "query" --repo .
codesight-mcp get-repo-outline --repo .
```

### 3. Implementer

The prompt carries what the section "Your brief" in `agents/ct-implementer.md` lists:

- the full task text, where it fits in the plan, and the working directory. Give the text itself; the implementer does not read the plan file.
- the plan's context brief
- the advisory block, if the task has advisory skills
- the state of the test suite: green, or the failing tests with their output
- the relevant entries of `$REPO_ROOT/docs/team-memory.md`, if it exists, above all known landmines and past decisions

Do not paste `~/.claude/code-style.md`, `~/.claude/command-hygiene.md` or `~/.claude/golden-principles.md`: the implementer reads them by path.

Implementers follow the `/tdd` skill. They report one of four statuses:

| Status | What you do |
|---|---|
| DONE | Go on to the report check. |
| DONE_WITH_CONCERNS | Read the concerns. Settle those about correctness or scope before the review; note the others and go on. |
| NEEDS_CONTEXT | Give the missing context and dispatch again. |
| BLOCKED | Find the cause. Missing context: provide it. Too hard: split the task into smaller steps, or add worked examples or exact code. Too large: cut it into pieces. The plan is wrong: go to the user. |

Take every escalation seriously, and change the task text, the context or the scope before you dispatch again: an identical prompt gets an identical result. Leave the agent's model alone; every agent inherits the session's model.

### 4. Check the report

DONE is a claim. Two checks turn it into evidence.

**Every item is done.** Count the items the task asks for (files, steps, tests) and count what was reported. If anything is missing, skipped or half done without an explanation, dispatch again: "you processed M of N items — complete the remaining: [list]". Work goes to review only when it is complete.

**Nothing is left uncommitted.** Run `git -C <worktree> status --porcelain --untracked-files=all` in every worktree from `git -C <repo-root> worktree list --porcelain`. A large feature is built in a linked worktree that the main checkout cannot see, and without the flag git shows a whole untracked directory as one line. This is the check `hooks/clean-tree-gate.py` makes at the end, done per task:

- A path that was already dirty in that worktree when the plan was armed is not the implementer's. Two kinds still count as new, as they do for the hook: a rename or copy, and anything in a worktree created after arming.
- The active plan file is allowed to be dirty in the one worktree that holds it. A file of the same name in another worktree is real work.
- Anything else means the task is not done. Send the implementer the exact output and the worktree, to commit it or, if it is garbage, discard it.

If your record of the starting dirt is gone, for example in a resumed session, the hook's copy is `coding-team-clean-tree-baseline-*.json` in the temp directory; take the one whose `plan_root` and `plan_rel` match. If there is none either, ask the user about dirt you cannot explain.

### 5. Review, triage, fix

Follow `phases/audit-loop.md`.

### 6. Close the task

Run the full suite yourself. When it is green, mark the task complete and start the next one in the same turn.

When it is red, send a fix agent, check its report as in step 4, and run the suite again. No review has seen that fix, so it gets the task's one fix look if that is still unused. Otherwise check the fix yourself and name it in the QA brief, or tell the user if QA is skipped.

## When a task fails

Follow the `/debug` skill (`skills/debug/SKILL.md`): no fix without finding the root cause. `/scope-lock <directory>` keeps the debugging to the affected module, and `/scope-unlock` ends that. When 2 or more explanations compete, `/debug` sends one agent for each and passes their findings on. When it is solved, go on with the review of that task.

Before you claim that anything is complete, here and at every phase change, follow the `/verify` skill (`skills/verify/SKILL.md`): fresh output, not a report.

## After the last task

These steps come before Phase 6, in this order. They catch what a review of one task cannot see.

### 1. Plan completeness

1. List every task in the plan. Each one has a commit, or a skip the user approved.
2. If the plan has a traceability table (scan findings), every "Fix" row has a commit.
3. If a task was dropped without a word, do it now.

### 2. Final tier

Work out the effective tier once, here, as `phases/task-weight.md` describes: effective tier = max(planned tier, actual-diff tier). Size comes from the diff (`git diff $(git merge-base HEAD main) --name-only | wc -l`, plus the changed lines). Risk comes from applying the semantic risk checklist in that file to what the diff does, not from searching file names. The tier only ever moves up. Every later gate uses this tier: QA, Codex and Phase 6.

A plan written as Trivial carries `(skip: Trivial tier)` on the `Second-opinion review` line of its Completion Checklist. If the effective tier is above Trivial, set that line back to `- [ ] Second-opinion review` now, before the gates below. The lifecycle hook takes any `skip:` as settled, so a skip left there can let the job end without the Codex review it now needs. A skip with the user's own reason stays.

### 3. Full suite and linter

Run both on the finished branch. All tests pass and the linter is clean before you go on.

### 4. QA review of the whole diff

One review, which also checks whether the documentation still matches the code. Skip this only when the effective tier is Trivial (1 file, ≤20 lines, no risk signals).

1. Collect the diff:
   ```bash
   BASE=$(git merge-base HEAD main 2>/dev/null || git merge-base HEAD master)
   git diff --stat $BASE..HEAD
   git diff --name-only $BASE..HEAD
   ```
2. Dispatch `Coding Team QA Reviewer`. The brief carries the feature description and plan summary, the tasks that were done, the repo path and commit range, the changed files, the plan's project-specific criteria, a new scratch path outside the repo, and every item that was corrected after a fix look.
3. Its findings go through the same triage, single fix and single fix look as a task's (`phases/audit-loop.md`, steps 5 to 7).
4. Run the full suite again. If it is red, follow the rule for a red suite in "Close the task" above; the fix look it mentions is the one of this QA review.

No QA brief follows this one. An item that you corrected or checked yourself, after the fix look or after the red suite, is named in the completion summary instead.

### 5. Codex review

Read `phases/post-execution-review.md` and follow its instructions. It runs the Codex review at Small, Medium and Large, and hands over to Phase 6.
