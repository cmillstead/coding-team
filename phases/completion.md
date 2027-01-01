# Phase 6: Completion

## Pre-check: Second-Opinion Gate

The lifecycle hook enforces this gate by reading the active plan file's Completion Checklist. Before proceeding with Phase 6, ensure `phases/post-execution-review.md` has been followed and the plan's `- [ ] Second-opinion review` line is now `- [x]` (or contains `skip: <reason>`). If it isn't, the hook will block at pipeline completion regardless — load post-execution-review.md and complete it first.

Known rationalization: "We already reviewed everything in the audit loop" — audit loop review is internal (same model reviewing its own work). Second-opinion is cross-model validation and serves a fundamentally different purpose. They are not substitutes for each other.

---

After all tasks are executed and verified:

Read ~/.claude/reference/user-facing-translation.md before writing this report to the user.

**Effective-tier check:** All Phase-6 gates evaluate the **EFFECTIVE tier** — the single end-of-execution recompute established before the QA reviewer (= max(planned, actual-diff), promote-only, per `phases/task-weight.md`). Phase 6 CONSUMES that tier; it does NOT recompute independently. Exception: if Phase 6 is entered standalone with no effective tier available, compute it the same way — SIZE = diff counts, RISK = re-apply the `phases/task-weight.md` semantic risk-signal checklist to what the diff DOES (NOT a grep).

1. **Run full test suite:**
   - **Effective Trivial:** 1 run total — if Phase 5 ran the full suite seconds earlier and no commits have landed since, skip the re-run. The matrix specifies "1 run total" for Trivial, not a mandatory re-run at every phase boundary.
   - **Effective Small/Medium/Large:** Run now — independent verification required because context may have been cleared between phases and additional commits may have landed (fresh output required).
2. **Run linter** — verify clean output
3. **Determine base branch:**
   ```bash
   git merge-base HEAD main 2>/dev/null || git merge-base HEAD master 2>/dev/null
   ```

4. **Pre-gate deliverable check:** Before presenting completion options, verify these deliverables exist:

| Deliverable | Check | If missing |
|-------------|-------|------------|
| All tests pass | Fresh test run output in this message | Run tests now |
| Linter clean | Fresh lint output in this message | Run linter now |
| Plan tasks complete | All tasks in plan have commits or explicit skip rationale | List gaps |
| All worktrees clean | For EVERY worktree (`git worktree list --porcelain`, not just the current checkout — a big feature may have built in a linked worktree while the plan lives in the main one), `git -C <worktree> status --porcelain --untracked-files=all` shows nothing new since the plan was armed, by the rules in `phases/execution.md` step 4 "Check the report": paths that were already dirty then do not count, and the active plan file is excluded only in the worktree that physically holds it | Commit or discard the new work in the named worktree before marking the plan complete |
| Feature branch exists | Not on main/master | Cannot proceed — create branch first |

Produce any missing deliverables before opening the gate. Max 2 attempts per missing item, then warn the user and proceed anyway.

5. **Present options:**

```
Implementation complete. All tests pass. What would you like to do?

1. Merge back to <base-branch> locally
2. Push and create a Pull Request
3. Keep the branch as-is (I'll handle it later)
4. Discard this work

Which option?
```

6. **Execute choice:**
   - **Merge locally** (only when the base branch is not main/master; on main/master the guard blocks local merges and plain pulls, so use the PR option): checkout base -> `git pull --ff-only` -> merge -> verify tests on merged result -> delete feature branch -> cleanup worktree if applicable
   - **Push and create PR:** push -> create PR with summary and test plan -> follow the **CI Fix Protocol** below.
     Do NOT leave a failing-CI PR open without explicit user choice. If the user does not respond (session ending, context above 80%), close the PR and delete the branch: `gh pr close --delete-branch`. An orphan PR with failing CI generates email noise indefinitely.
   - **Keep as-is:** report branch name and worktree path, done
   - **Discard:** require user to type "discard" to confirm -> delete branch -> cleanup worktree

**Never** proceed with failing tests, merge without verifying, or delete work without confirmation. A failing test is fixed or taken to the user, however old it is. Every review finding has an outcome from the triage table in `phases/audit-loop.md`; an old one is tracked, not left out.

7. **Final: mark plan complete.** After the user has selected and executed a completion option (merge/PR/keep/discard), edit the active plan file's frontmatter using the Edit tool: change `status: in-progress` to `status: complete`. This deactivates the write-guard and lifecycle gates for any future Phase 5 work in this repo.

   If the user chose `discard` and the plan file was removed as part of cleanup, this step is moot. If the plan file persists (any of merge/PR/keep, or discard that left the plan file in place), it MUST be marked `status: complete` before the session ends — leaving a plan with `status: in-progress` will block the next pipeline run with an ambiguous-active-plan error.

   Verify: re-read the plan, confirm `status: complete` is present in the frontmatter block.

## Pre-Push Verification

- **Effective Trivial:** Skip the pre-push re-run — the matrix specifies "1 run total" for Trivial, and the Phase 6 entry run (above) already satisfies it. Proceed directly to `git push`.
- **Effective Small/Medium/Large:** Before running `git push`, verify locally:
  1. Run the project's full test command — all tests must pass
  2. Run the project's lint command — must be clean
  3. Run type checking if the project uses it — must pass
  If ANY fail: dispatch an implementer via Agent tool to fix before pushing. Do NOT push hoping CI will be different from local results.

## CI Fix Protocol

When CI fails, read `phases/ci-fix-protocol.md` and follow its instructions. Key rules: read full logs, classify before acting, NEVER fix infra/billing issues with code changes, paste verbatim errors to implementers. Max 3 code-fix attempts.

## Learning Loop (Completion Summary)

- **Effective Trivial:** SKIP the completion summary. The matrix specifies "SKIP at Trivial" — do not produce a summary file.
- **Effective Small/Medium/Large:** Produce the summary below.

After all tasks, produce a summary that covers the findings of every review (per task, fix looks, QA):

```
## Completion Summary

**Tasks reviewed:** N of N
**Real defects fixed:** N

### Recurring patterns
- [pattern]: appeared N times across tasks, resolution
- [pattern]: ...

### Tracker items opened (hardening, and problems that were there before)
- [tracker id]: [finding]

### Corrected after the QA fix look (checked by the orchestrator only)
- [finding]: [correction]

### Gates not run
- [At Trivial/Small:] Codex `challenge` skipped per the matrix — `/second-opinion challenge` runs it on this diff. Report only, never ask (`phases/task-weight.md`).
```

Recurring patterns are the signal — if the same finding type appears across multiple tasks, it indicates a systemic issue worth noting for future work.

**Persistence:** The completion summary is incorporated into the retrospective document when the user runs `/retrospective`. If the user skips the retrospective, save the completion summary as a standalone file: determine `$REPO_ROOT` via `git rev-parse --show-toplevel`, create `$REPO_ROOT/docs/retros/` if needed using Bash tool (`mkdir -p`), and write the summary to `$REPO_ROOT/docs/retros/YYYY-MM-DD-<feature-slug>-completion.md` using the Write tool. Do NOT skip saving — completion summaries contain audit patterns that inform future planning.

## Harness Metrics Capture

After the completion summary, add one record of this run to `~/.claude/harness-metrics.jsonl`. `/harness-pulse` reads that file, so that changes to the pipeline rest on what happened in real runs and not on impressions. `findings_by_source` shows which reviewer earns its time.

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

`phases_used` as a number, `elapsed_phases` as a string, or a phase name that is not in the table shows up as no phase activity on the harness-map dashboard (TRK-016), so the script refuses all three.

A source in `findings_by_source` has one of three forms:

- **It ran:** the five counts. All zeros means that it raised nothing.
- **It did not run:** `"not_run"`. It adds nothing to the totals.
- **Unknown:** `null`, for the whole source or for one count. Each total that needs the unknown part becomes `null`.

Leave out `findings_total`, `findings_fixed`, `findings_deferred`, `audit_rounds` and `audit_exit`. The script works them out from `findings_by_source`, so that they always agree with it, and refuses a record that brings its own. `findings_deferred` is `real_defect_open` plus `hardening_or_older`. `audit_exit` is `open` when a real defect was left open, whatever else was fixed; otherwise it is `fixed`, `low-only` or `clean`, or `null` if an unknown count could change it.

## Wiki Article Generation

**Tier gate (evaluate BEFORE prompting the user):**
- **Effective Trivial:** SKIP wiki generation entirely. Proceed to Decision Log.
- **Effective Small:** SKIP wiki generation UNLESS the completion summary contains at least one recurring pattern. If the summary is empty or has no patterns, skip and proceed to Decision Log. The user may still opt in by saying "write wiki article."
- **Effective Medium/Large:** Offer wiki generation below.
- **Empty summary:** SKIP wiki generation regardless of tier — the wiki populates from the summary; an empty summary produces a meaningless article. The user may opt in explicitly.
- **Skip if user chose "Discard this work."**

If the gate is not skipped, read `phases/wiki-generation.md` and follow its instructions.

## Decision Log

Read `phases/completion-reference.md` and follow its Decision Log instructions — the tier gate, the decision-record template, and the memory-nudge hand-off.

---

## Session Complete

**Before printing the block below, reap any Phase-5 agents still alive** so finished agents don't block session exit (this runs for every tier and every completion option — merge / PR / keep / discard):
- **Subagent mode (Agent tool):** `TaskStop` each Phase-5 subagent still running or idle — implementers, reviewers, QA reviewer — by the `agentId` returned in each agent's dispatch result.
- **Agent-team mode:** `TaskStop` each remaining teammate by ID, then lead-only team cleanup, mirroring the shutdown steps in `phases/design-team-lifecycle.md`, `skills/parallel-fix/SKILL.md`, and `skills/debug/SKILL.md`.

`TaskStop` on an already-finished agent is a safe no-op.

After the user chooses a completion option and it's been executed, print this block VERBATIM (substitute actual branch name and chosen option):

> ---
>
> **Feature complete.** Branch: `<branch>` | Option: `<chosen option>`
>
> **Recommended next steps:**
>
> 1. `/retrospective` — engineering retrospective (commit patterns, test health, shipping velocity, what to improve). Saves to `docs/retros/` with eval feed-forward to `docs/project-evals.md`.
> 2. `/doc-sync` — update README, ARCHITECTURE, CLAUDE.md to match the shipped code
> 3. `/prompt-craft audit` — if this feature changed any skills, prompts, or CLAUDE.md, verify they still trigger correctly
>
> **If you chose "Push and create PR" and want a more automated release:** Run `/release` — it syncs main, runs tests, audits coverage, pushes, and creates the PR with coverage stats.
>
> **Starting something new?** `/clear` then `/coding-team` with your next task.
>
> ---

**Final step — this is the terminal phase.** Phase 6 is the end of the pipeline; there is no next phase to enter. Stopping here, after the user has chosen a completion option, is the one legitimate stop in the whole sequence.
