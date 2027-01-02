# One check per task: live checks and replay

TRK-272, plan Task 2. Measured 2027-01-01. Scratch files named here live under `/private/tmp/claude-501/s/565825594765/scratchpad/` and may be cleaned up.

## Result

- **The replay passed on the second run, exactly on the mark: 11 of 14.** The first run failed with 8 of 14. The plan allowed one improvement to the reviewer's text and a second run.
- **Treat this as weak evidence.** The improvement was written after seeing what the first run missed, and the second run used the same builds. Each score is one run, so a swing of one finding would change the verdict.
- **The new loop runs as written.** Fresh headless sessions followed it, including the single fix and the single fix look.

## Live checks of Claude Code features

Run headless in a scratch project (`task2/live-run.sh`), with one agent that has the fields and one that does not.

| Question | Answer | Evidence |
|---|---|---|
| Does `omitClaudeMd: true` drop CLAUDE.md, and rules too? | Yes, both, at user level | The agent without the field saw `~/.claude/CLAUDE.md` ("# Your Role") and two user rule files. The agent with it saw none of them |
| Is `effort` accepted? | Yes | The debug log flags an invented field in the same file ("does not recognize or apply: bogusProbeField") and says nothing about `effort` or `omitClaudeMd` |
| Can an agent with a `tools:` list reach Skill or Agent? | No | Both calls: `Error: No such tool available` |
| Do `TeamCreate` and a working `team_name` exist? | No | The orchestrator's tool list has no `TeamCreate`, and its Agent tool describes `team_name` as "Deprecated; ignored. The session has a single implicit team." `SendMessage` exists |

**What follows for later tasks**
- Task 5 may use `omitClaudeMd` on the two document reviewers.
- Task 3 may turn the isolation phrase into "no `ct-*` agent lists Agent or Skill".
- Tasks 6 and 9 drop the team path. Task 10 adds `TeamCreate` to the dead names.

**Not checked:** project-level CLAUDE.md and `.claude/rules/`. Claude Code does not load either from a session scratchpad (the debug log says so), so the random words planted there were invisible to both agents.

## Live checks of the new loop (plan Task 1)

| Check | Result |
|---|---|
| Reviewer on a repo with one planted defect and one test that cannot fail | Found both, and the missing boundary test that hid the defect. Repo HEAD and status unchanged |
| The same reviewer on the corrected repo | No findings. 18 mutations tried, all caught |
| New loop, clean task, fresh session | One implementer, one reviewer, no fix needed. 165 s, $1.31 |
| New loop, task with planted defects, fresh session | One reviewer (3 findings, all real), one fixer, one fix look, then closed. 236 s, $1.61 |
| Old loop (`e046ebd`), the same clean task | Implementer, three auditors and a separate test re-run: five agents. At least 236 s (the session's active turns; waiting between them is not counted), $4.92. This is the check failing on the old version, as it should |

## Replay on known answers

Four first builds from the last job, whose real defects are listed in the three audit reports. Each was rebuilt as a two-commit repo whose trees match the originals exactly. The brief held the original task text, without notes added later, and the implementer's report verbatim; all four reports were recovered. Reviewers were not told it was a replay. One run each.

### Scores against the 14 real defects that round 1 found at the time

| Build | Real defects | Run 1 | Run 2 |
|---|---|---|---|
| `6451bcf` (Task 1) | 1 | 1 | not rerun |
| `cd45c54` (Task 3) | 7 | 5 | 6 |
| `5f6528e` (Task 4) | 5 | 2 | 3 |
| `7b21de8` (Task 5) | 1 | 0 | 1 |
| **Total** | **14** | **8** | **11** (with run 1's result for `6451bcf`) |

- **Must-find three** (T1-R1-01, T3-R1-02, T3-R1-03): all found in both runs.
- **Suggested as "fix now":** 6 of the 14 in run 1 and 9 of the 14 in run 2. The others were found, but filed as hardening or an older problem. In run 2 these were T3-R1-14 and T5-R1-05. Both could be argued either way: one is a test that can pass wrongly, the other an old test outside the task.
- **Missed in run 2:**
  - T3-R1-04: handlers that catch their own exception and exit 0 are invisible. The report suggests matching that text, but does not say the dispatcher drops it. Not counted.
  - T4-R1-07: dispatcher tests under the real home delete stale lock files. The safety switch for these runs turns that hook off. The reviewer listed it as hidden but did not read through to the defect.
  - T4-R1-20: a test writes a real cache file and calls the real `gh`. The reviewer saw the `gh` trace in the scratch home and did not follow it up.
- **Strict counting in run 1:** T3-R1-05 appeared in a table of results but was not raised as a finding, so it was not counted. That was decided before the last build's result was in.

### Noise

| | Findings | Real defect | Hardening or older | Nit | Noisy "fix now" |
|---|---|---|---|---|---|
| Run 1 (4 builds) | 20 | 7 | 8 | 5 | 0 |
| Run 2 (3 builds) plus run 1 for `6451bcf` | 34 | 11 | 17 | 6 | 2 |
| Round 1 at the time (10 reviewer runs) | 65 | | | | |

The two noisy ones are both on `cd45c54`: a hanging guard gets PASS, and two source-only hooks are never compiled. Both are true. They count as noise because the audit classed the second as hardening, and the first needs a hang that no task was likely to cause.

Pass mark: at least 11 of 14 (11), the must-find three (yes), at most 65 findings (34), fewer noisy "fix now" items than matched defects (2 against 11).

### What changed between the runs

`05479bb`, in `agents/ct-spec-reviewer.md` only, 20 lines added:
1. Tests are code that runs on the user's machine: what do they write, delete or leave behind?
2. Safety switches and the scratch home hide behaviour: list what was hidden and read it; account for every file that changed.
3. The purpose of the task is part of the spec, also in files the diff did not touch.
4. Everything seen going wrong is raised as a finding.

### Safety and fairness

- **Fairness:** the transcripts of all seven runs were searched. No run opened the live code, the audit reports or the tracker item. No second run opened the first run's folders.
- **Real files:** compared by name, size and time before and after both runs, recursively for the `~/.claude` and `~/.config` places, top level only for `/tmp`. Nothing changed under `ci-watch`, `security` or `harness-metrics.jsonl`. The codesight `usage.log` grew by one line, from the orchestrator's own query. In run 2 every line added to `engram-delivery.jsonl` carries this session's id; in run 1 that was checked only for the lines that name the replay.
- **Side effects:** the old builds append to the fixed path `/tmp/builder-self-check.log`; no hook or script in the repo uses it any more. They also leave small `engram-delivery-dedup-*` and `claude-verification-*` files in `/tmp`. One dedup file vanished and came back during run 1. Its owner was not identified; a session start clears that kind of file.

## Live runs of the rewritten parts (plan Tasks 5 to 8)

Fresh headless sessions in scratch projects. Each was one run, so they show that a path works, not how often.

| Task | Run | Result |
|---|---|---|
| 5, agents | Implementer, reviewer, one fix, one fix look | 397 s, $3.22. The implementer read the shared files by path and quoted RED evidence for each test. The reviewer found 1 real defect (a test that could not fail) and raised no false "no RED evidence". Side effect: the run wrote three practice items into the real tracker; they were dropped, and later runs were told not to |
| 6, planning | Planning worker, one plan review, one fix | $2.31. The plan has no code blocks and the exact checklist line. The real lifecycle hook blocks it with the box open and allows it with the box ticked |
| 6, design team | One Team Leader with two specialists | $4.97. Each specialist got the other's findings and answered; one design doc; repo unchanged. Planner and design team each built a throwaway version to test their claims, which adds cost |
| 7, resume | A session that stopped between build and review | $0.59. It names the missing review as the next step |
| 7, docs check in QA | One shop with a stale README line, one without | The stale line is reported in the first, and no docs problem in the second |
| 8, routing | Five prompts before and after the rewrite | Old text 4 of 5 by the table, new text 5 of 5. After the fixes 7 of 7, with two prompts added |

Task 9 changed skills and hooks; `scripts/probe-live-hooks.sh` passed on the live hooks. Task 10 is documentation.

## Size and tone, before and after

`1c54a75` (main before this job) against the end of Task 10. For information only: shorter and calmer does not prove better. A shouted line holds MUST, NEVER, ALWAYS, MANDATORY, CRITICAL, REQUIRED, DO NOT, STOP, BANNED, WRONG, ONLY or NOT in capitals, or "rationalization".

| Group | Files before | after | Lines before | after | Shouted before | after |
|---|---|---|---|---|---|---|
| README.md | 1 | 1 | 598 | 424 | 4 | 2 |
| SKILL.md (router) | 1 | 1 | 195 | 149 | 10 | 0 |
| agents/ | 9 | 8 | 1225 | 877 | 87 | 0 |
| phases/ | 25 | 20 | 2206 | 1820 | 124 | 0 |
| pipeline skills | 14 | 14 | 1785 | 1574 | 142 | 24 |
| **Total** | 50 | 44 | 6009 | 4844 | 367 | 26 |

The three parked agents are left out. The README was corrected after this count and grew by about 25 lines. Of the 24 left in the skills, 17 are in the digest of review lessons for Codex, where capitals mark a technical point; the others are examples of the old style, a fixed output, or a skill description.

## Not checked

- Whether the reviewer catches as much on builds it has not been tuned on. Part 2 of the trial, a real task, is the first such test.
- `6451bcf` with the improved text.
- How much scores vary between runs of the same build.
