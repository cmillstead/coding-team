# Review Loop

> Loaded from `phases/execution.md` once per task. When the task has ended here, go back to the "Close the task" step there.

Every task gets one fresh review, whatever its tier: one round, then triage, one fix, and one look at the fix diff. More rounds cost more than they find. In the job that led to this design, later rounds mostly raised hardening and nits, and the fix rounds created almost as many defects as the first builds had.

## The loop

1. **Build.** Record the base commit (`git rev-parse HEAD`) and dispatch the implementer (`phases/execution.md`).
2. **Check the report.** Every listed item is done, the work is committed, and no worktree has new dirt. `phases/execution.md` says how to check each of these.
3. **Dispatch one fresh reviewer**, `subagent_type: "Coding Team Spec Reviewer"`. First run `mcp__codesight__query` with operation `invalidate-cache` for the repo, so that the reviewer sees the new symbols. The brief carries:
   - the full task text
   - the implementer's report, verbatim, including its `Pre-fix RED evidence`. Without it the reviewer cannot tell missing evidence from a missing attachment.
   - the repo path and the commit range, `BASE..HEAD`
   - the plan's context brief and its project-specific criteria
   - a scratch path: a new, empty directory outside the repo, given as an absolute path
4. **The reviewer works** in the scratch path: it checks the spec, whether the tests can fail, and safety, and it runs the code to see what it writes. When it is done, HEAD and `git status` in the repo are what they were before. If they are not, stop and find out what changed.
5. **Triage** every finding with the table below.
6. **Fix.** If anything was accepted, dispatch one implementer with only those items. Check its report as in step 2: an uncommitted fix would be missing from the range the fix look sees. Afterwards re-run the tests, because a fix can break something else. If nothing was accepted, the task ends here.
7. **Look at the fix diff once.** Dispatch a fresh reviewer of the same type. Its brief holds the accepted items, the fixer's report, the commit range of the fix alone, and a new scratch path, and says that this is a fix look. Triage what it raises with the same table. The task then ends. A real defect seen in this look is corrected (by an implementer, or by you within the edit limits in `phases/execution.md`), you check the correction yourself and re-run the tests, and the item is named in the final QA brief. When QA is skipped (effective tier Trivial), tell the user about it instead. No further review round opens.

## Triage

Check a finding against the code before you accept it. One that turns out to be wrong is recorded as false, with what you checked, and goes no further.

| Outcome | Meaning | Action |
|---|---|---|
| Real defect | Wrong behaviour on a realistic input in what this task built or changed; a missed requirement; or a test that cannot fail for a behaviour this task changed | Fix now |
| Hardening, or a problem that was there before and is outside the task | Needs an input that does not occur in normal use, or is not this task's work | Tracker item. If it can lose data or open a security hole, also tell the user now |
| Nit | Wording or tidiness, no behaviour change | Drop |

The reviewer suggests an outcome; you decide it. A failing test is not a matter for this table: it is fixed or taken to the user, however old it is.

**Same shape twice.** When a second finding has the same shape as an earlier one, name the class before fixing either, then look for its siblings with `mcp__codesight__query` (`search-references` or `search-text`). Do the same after a single security fix; if that fix added a shared validator or sanitizer, check that every place that needs it calls it. Siblings go through the same table.

**Prefer removing the possibility over detecting it.** Before a finding is patched, ask whether a change of structure makes the mistake impossible. A check that catches it is the second choice.

**A rule that cannot be built** is met by its purpose, through other mechanical means, and the change is logged. It is not waived, and its wording is not quietly altered.

The reasoning behind these three is in `reference/process-rules-enforcement-design.md`.

## When to go to the user

Read `~/.claude/reference/user-facing-translation.md` before writing to the user. Ask for a ruling as a decision memo: the options, a recommendation, evidence checked against the code, and what was already ruled (format in `reference/process-rules-enforcement-design.md`).

- **The fixes grow.** If they add 30% or more to the original diff, ask the user whether to go on or to move some items to the tracker.
- **The reviewer reports `Status: BLOCKED`.** Give it the missing context and send it again. That is not a second round. If it is still blocked after 2 retries, take its reason to the user.

## Review runs on this repo's own hooks

This section applies to every run by the reviewer, the fix look or QA when the code under review is the hooks of the coding-team repo itself, or when the run executes those hooks, as their tests do. Those hooks write to fixed places outside the scratch directory, and a test run has written to real logs before. On top of the scratch `HOME` and `TMPDIR` that every review run uses:

1. The scratch `HOME` holds a copy of the hooks at `.claude/hooks`, made with `git archive`. Some tests load a hook from there and others from the scratch repo, so apply a mutation to both copies.
2. Each run has a new session id that no live session uses, set in `CLAUDE_CODE_SESSION_ID`, `CLAUDE_SESSION_ID` and `SESSION_ID`. `hooks/_lib/state.py` reads all three; check there that the list is still complete. This protects what you run outside pytest; the test suite sets ids of its own.
3. Set `CT_CI_WATCH_DISABLE=1`.
4. Leave out `hooks/tests/test_prompt_dispatcher.py`. It has fixed real paths.
5. Before and after the run, record the names, sizes and change times in `~/.claude/ci-watch/`, `~/.claude/security/`, `~/.claude/logs/`, `~/.config/codesight-mcp/`, `~/.claude/harness-metrics.jsonl` and `/tmp`, including `/tmp/ci-watch-failures-*`. These are the real paths, not the ones under the scratch `HOME`.

Other open sessions write to the same places, so a change alone proves nothing. Look for the run's session id or its scratch paths in the added lines. State files in `/tmp` carry the first 12 hex digits of the SHA-256 of the session id in their name, not the id itself.

After a pytest run, look for the suite's own markers as well, because your session id is not in what it writes: `hooks/tests/conftest.py` replaces it with a new `pytest-<32 hex>` id, and some tests set others. `tripwire_markers`, `TEST_SESSION_ID_LOG_MARKERS` and `CODESIGHT_TEST_REPO` in that file say what to look for and in which log. Read them in the build you are running, since an older one may differ or have none. They cover three logs and not every line there (the docstring of `real_log_tripwire` lists the gaps), and no names in `/tmp`, so finding none does not prove that the suite wrote nothing.

Stop and tell the user if the run made a change, if a file under `ci-watch` is gone, or if a change cannot be explained. A reviewer does this by ending its runs and putting it at the top of its report; the orchestrator then tells the user. Delete nothing in `/tmp` that the run did not create.
