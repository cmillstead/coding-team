# Phase 6: Completion

The work is built and reviewed. You confirm that, let the user choose what happens to it, save what was learned, and close the plan. Do the steps in this order.

Every step uses the final tier from "Final tier" in `phases/execution.md`. If you have none, for example because you came straight here, work it out now as that section says.

**For a job without a plan,** three things fall away: the row "Every task in the plan is done" in step 1, the table "The plan" in step 4, and "Mark the plan complete" in step 7 with its commit. Everything else applies. A running plan that only lacks the `Second-opinion review` line is not such a job: it is recorded and closed like any other.

Read `~/.claude/reference/user-facing-translation.md` before you write to the user.

## 1. Check that the work is ready

**The Codex gate.** Look at the `Second-opinion review` line in the plan's Completion Checklist. The gate is settled by one of these:

- a tick from the review itself, without a `skip:`
- the user's own skip, with a reason
- `skip: Trivial tier`, and the final tier is Trivial
- `skip: Codex not installed`, and it is not installed now

Otherwise go back to `phases/post-execution-review.md` and do that step first. That is also the way if Codex is installed but cannot run (not logged in, usage limit, crash): the user decides there, and only their own skip settles the gate. Check this yourself: the lifecycle hook accepts any `skip:`, also one that no longer holds.

Without a plan, or with one that has no such line, "Without a plan" in `phases/post-execution-review.md` says when the gate is settled.

**The rest:**

| What | How to check |
|---|---|
| Tests pass and the linter is clean | Small, Medium, Large: run both now, because commits may have landed since the last run. Trivial: the run in Phase 5, or on the local route the one before the commit, counts if nothing was committed since |
| Every task in the plan is done | Each has a commit, or a skip the user approved |
| Every finding has an outcome | From the triage table in `phases/audit-loop.md`. One that was there before is tracked, not left out |
| Nothing is left uncommitted | In every worktree, as "Check the report" in `phases/execution.md` describes |
| The work is on a feature branch | If it is on main or master, create the branch before you go on |

Settle what is missing. A failing test is fixed by an implementer or taken to the user, however old it is, and there are no completion options while tests fail. If code is committed here, go through "Without a plan" in `phases/post-execution-review.md` again before you go on, whatever the plan's line says: Codex has not seen that code. If something else is still missing after 2 attempts, take that to the user too.

## 2. Completion summary

Write it at Small, Medium and Large. It covers the findings of every review: per task, fix looks, QA and Codex. Leave out a section that has nothing in it.

```
## Completion Summary

**Tasks reviewed:** N of N
**Real defects fixed:** N

### Recurring patterns
- [pattern]: appeared N times across tasks, resolution

### Real defects left open, as the user agreed
- [finding]: [the user's reason]

### Tracker items opened (hardening, and problems that were there before)
- [tracker id]: [finding]

### Corrected without a review (checked by the orchestrator only)
- [finding]: [correction]

### Gates not run
- [gate]: [reason, and how to run it]
```

A pattern that appears in several tasks points to a cause that lies deeper than one task, so it is worth naming.

**Gates not run** has every gate that did not run, whatever the reason: the tier, the user's skip, or Codex not being installed. Codex `challenge` is listed when the tier skipped it: `/second-opinion challenge` runs it on this diff. This is information and not a question.

At Trivial there is no summary. Tell the user in one line, with the options below, which gates did not run.

## 3. Let the user choose

Show the summary, then exactly these options:

```
Implementation complete. All tests pass. What would you like to do?

1. Merge back to <base-branch> locally
2. Push and create a Pull Request
3. Keep the branch as-is (I'll handle it later)
4. Discard this work

Which option?
```

The base branch is the one this branch came from. If that is main or master, add "(not possible on <base-branch>, choose 2)" to option 1: local merges there are blocked. For option 2 you can mention `/release`, which does it with more checks.

At Small, Medium and Large, add this question to the same message, below the options:

> Were any architectural or design decisions made during this feature? (e.g., "chose X over Y because Z", "this API uses polling not webhooks because...", "we keep the old table for backward compat until...")
>
> If yes, I'll write a decision record to `memory/decisions/`.

Wait for the choice. Nothing is merged, pushed or deleted before it. If the user chooses and says nothing about decisions, none are recorded. Do not ask again: the user may have left, and the choice would then wait for an answer.

## 4. Save what was learned

Do this before you carry out the choice. The files in the repo then travel with the branch, and the worktree is clean at the end.

Save them in the worktree that has the feature branch checked out, also when your session sits in the main checkout. On main they cannot be committed, and they would then block the last edit of the plan in step 7. Only a file that git ignores (`git check-ignore <path>`) goes into the main checkout, because it would be deleted together with the worktree.

| Record | When | How |
|---|---|---|
| Completion summary | Small, Medium, Large | Save it to `docs/retros/YYYY-MM-DD-<feature-slug>-completion.md`. Later planning and `/retrospective` use it |
| Decision log and memory | Small, Medium, Large | Read `phases/completion-reference.md` and follow it |
| Wiki article | Medium, Large. At Small only if the summary has a recurring pattern. Never from an empty summary. The user can ask for one at any tier ("write wiki article") | Read `phases/wiki-generation.md` and follow it |

Then commit the new and changed files in that worktree: `docs: completion records for <feature>`. Stage and commit in two separate calls, so that the guard can see that only documentation is staged.

**The plan stays where it is,** because the hooks read it there: do not copy, move or delete it. Git tracks it if `git -C <checkout with the plan> ls-files --error-unmatch <plan>` exits 0. At every tier and for every choice:

| The plan | In this step | In step 7 |
|---|---|---|
| Not tracked: ignored, or never committed | Do not commit it | Mark it `complete` |
| Tracked, in the same checkout as the feature branch | Commit it with the records, still `in-progress`. Uncommitted, it can stop the checkout in step 5 | Mark it `complete` and commit that |
| Tracked, and the work is in a linked worktree | Do not commit it | Mark it `complete`. Tell the user that this one changed file is left in the main checkout to commit |

**If the user chose "Discard",** the branch goes and its files with it. Write no records into the repo and no wiki article. Commit only the plan, if the table says so. Write the episode, step 3 in `phases/memory-nudge.md`, and put the summary and the decisions worth keeping in it. At Trivial, skip the episode too.

## 5. Carry out the choice

**Merge locally,** only if the base branch is not main or master:

1. Check out the base branch in the main checkout and run `git pull --ff-only`. A plain pull can create a merge nobody asked for. If git refuses because of a changed plan there, stop and tell the user.
2. Merge, and run the tests on the result. If they fail, stop and tell the user. The feature branch is still there.
3. Remove the worktree if there is one (`skills/worktree/SKILL.md`), then delete the feature branch.

**Push and create a pull request.** With `/release`, its steps 1 to 7 take the place of items 1 to 3; go on here with item 4.

1. At Small, Medium and Large, first run the full tests, the linter, and type checking if the project has it. If one fails, an implementer fixes it before the push: CI will not see it differently. The fix then goes through the Codex gate, as in step 1, before the push too. At Trivial the earlier run is enough.
2. Push, and create the pull request with a summary, a test plan and the record line, as in step 6 of `/release`.
3. Follow "CI Fix Protocol" below.
4. When CI is green, there is no CI, or the user has decided what happens to a red pull request, go on with step 6. Do not wait for the merge: it may come days later, and until then the metrics would be missing and the plan would stay open.
5. Merge only when the user says so, also when CI is green. If they say so before step 7 is done, finish steps 6 and 7 first, so that a plan on the branch is closed. Merge as "To merge" in `/release` says: there the record decides the Codex gate, not the plan's line.

**Keep as-is:** tell the user the name of the branch and the path of the worktree.

**Discard:** tell the user which branch and commits will be gone. The plan goes too if you committed it in step 4 and the base branch does not have it (`git -C <checkout with the plan> cat-file -e <base-branch>:<plan, from the repo root>` fails); say so. Ask them to type "discard". Only that word confirms it. Then remove the worktree, or check out the base branch if there is none, and delete the branch.

### CI Fix Protocol

After a push, read `phases/ci-fix-protocol.md` and follow it. It covers watching CI, sorting out a failure, the limit of 3 fix attempts, and what happens to a red pull request when the session ends.

## 6. Harness Metrics Capture

Add one record of this run to `~/.claude/harness-metrics.jsonl`, at every tier. `/harness-pulse` reads that file, so that changes to the pipeline rest on what happened in real runs and not on impressions. `findings_by_source` shows which reviewer earns its time.

1. With the Write tool, save the record as a JSON file outside the repo, where it does not make the worktree dirty:

   ```json
   {
     "date": "2027-01-31",
     "project": "my-repo",
     "task": "my-feature",
     "phases_used": ["design", "plan", "execute", "audit", "complete"],
     "agents_dispatched": {"builder": 5, "reviewer": 5, "qa": 1},
     "findings_by_source": {
       "reviewer": {"real_defect": 2, "real_defect_open": 1, "hardening_or_older": 3, "nit": 4, "false": 1},
       "fix_look": {"real_defect": 0, "real_defect_open": 0, "hardening_or_older": 0, "nit": 1, "false": 0},
       "qa": {"real_defect": 1, "real_defect_open": 0, "hardening_or_older": 0, "nit": 0, "false": 0},
       "codex": "not_run"
     },
     "rework_iterations": 2,
     "build_minutes": 24,
     "review_loop_minutes": null,
     "lines_added_build": 614,
     "lines_added_fixes": 80,
     "test_pass_first_try": true,
     "ci_pass_first_push": null,
     "second_opinion": "unavailable",
     "second_opinion_outcome": "n/a",
     "elapsed_phases": {"design": "20m", "plan": "30m", "execute": "64m", "audit": null}
   }
   ```

2. Run `python3 ~/.claude/skills/coding-team/scripts/log-run.py <file>`. It checks the record, works out the totals, adds the line and prints it.
3. If it exits 1, nothing was written. Correct the fields it names and run it again. Completion is finished when the record is in the log.

Every field is needed. Fill them from this session. An unknown value is `null`, not an estimate: a guess cannot be told from a measurement later.

| Field | Where it comes from |
|---|---|
| `phases_used` | An array with the names of the phases that ran, out of `dialogue`, `design`, `spec`, `plan`, `execute`, `audit`, `post-exec-review` and `complete` |
| `elapsed_phases` | An object keyed by the same phase names, with the time each took as text, or `null` |
| `agents_dispatched` | `builder`: every time an implementer was sent, to build or to fix. `reviewer`: task reviews plus fix looks. `qa`: QA reviews. The script adds `harden`, `simplify` and `prompt` as 0, because those agents no longer run |
| `findings_by_source` | The triage decisions of this run, by the table in `phases/audit-loop.md`. `real_defect` counts the real defects that were fixed, and `real_defect_open` those that were not, such as one the user agreed to put off. Each real defect is in one of the two. `false` counts the findings that turned out to be wrong. `fix_look` covers every fix look, also the one after QA. Count a finding once, under the source that raised it first |
| `rework_iterations` | The number of times an implementer was sent to fix |
| `build_minutes` | From sending the implementer to its first report, added up over the tasks |
| `review_loop_minutes` | From that report to the end of the task, added up over the tasks |
| `lines_added_build`, `lines_added_fixes` | Insertions in `git diff --shortstat <range>`, added up over the build ranges and over the fix ranges |
| `test_pass_first_try`, `ci_pass_first_push` | `true` or `false`. `null` if it is not known, such as CI before a push |
| `second_opinion` | `ran`, `skipped` or `unavailable` |
| `second_opinion_outcome` | After `ran`: `completed-with-changes` (fixes applied), `completed-no-changes` (none needed) or `declined` (the user stopped it). After `skipped` or `unavailable`: `n/a`. It is always present, because a missing value reads as "unknown" later |

The harness-map dashboard takes its phase activity from `phases_used` alone (TRK-016). A number there, or a name that is not in the table, would show up as no activity, so the script refuses both. `dialogue` is accepted but the dashboard does not show it. `elapsed_phases` has no effect on the dashboard; the script refuses it as a string or with a name that is not in the table.

A source in `findings_by_source` has one of three forms:

- **It ran:** the five counts. All zeros means that it raised nothing.
- **It did not run:** `"not_run"`. It adds nothing to the totals.
- **Unknown:** `null`, for the whole source or for one count. Each total that needs the unknown part becomes `null`.

Leave out `findings_total`, `findings_fixed`, `findings_deferred`, `audit_rounds` and `audit_exit`. The script works them out from `findings_by_source`, so that they always agree with it, and refuses a record that brings its own. `findings_deferred` is `real_defect_open` plus `hardening_or_older`. `audit_exit` is `open` when a real defect was left open, whatever else was fixed; otherwise it is `fixed`, `low-only` or `clean`, or `null` if an unknown count could change it.

## 7. Close the job

### Agent Teardown

Stop any agent that is still running before the session ends, with `TaskStop({ task_id: "<agent id>" })`; a plain subagent that has finished needs nothing.

### Mark the plan complete

You do this yourself, after everything above. With the Edit tool, change `status: in-progress` to `status: complete` in the plan's frontmatter, and read it back. It is the last change because it switches off the write guard and the review gate. If it is forgotten, the next job in this repo finds two active plans and is blocked.

`hooks/clean-tree-gate.py` refuses the edit while a worktree has uncommitted work that is new since the plan was armed. "Check the report" in `phases/execution.md` says what counts as new. Commit that work, or discard it if it is garbage, and try again.

If the table in step 4 says to commit this edit, do it with `git -C <checkout with the plan>`, as `docs: close plan <feature>`:

| Choice | Where the edit is committed |
|---|---|
| Merge locally | On the base branch. The merge brought the plan there |
| Pull request | On the feature branch. Then push, and watch CI once more. The push needs a test and a lint run that passed in the last 30 minutes |
| Keep as-is, or a closed pull request whose branch is kept | On the feature branch, without a push |
| Discard, or a red pull request closed with its branch | On the base branch. If the plan there is not `in-progress`, or went with the branch, there is nothing to mark |

The guard refuses this commit on main or master, where it would land after "Discard" or a pull request that is already merged. Commit on a new branch, `docs/close-<feature>`, and tell the user that it needs a pull request.

### Tell the user

Print this, with the real values:

> **Feature complete.** Branch: `<branch>` | Option: `<chosen option>`
>
> **Recommended next steps:**
>
> 1. `/retrospective` — engineering retrospective (commit patterns, test health, shipping velocity, what to improve). Saves to `docs/retros/` with eval feed-forward to `docs/project-evals.md`.
> 2. `/doc-sync` — update README, ARCHITECTURE, CLAUDE.md to match the shipped code
> 3. `/prompt-craft audit` — if this feature changed any skills, prompts, or CLAUDE.md, verify they still trigger correctly
>
> **Starting something new?** `/clear` then `/coding-team` with your next task.

This is the end of the pipeline. No phase follows.
