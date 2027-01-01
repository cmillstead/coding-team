# Handoff — coding-team tune-up step 1 "Repair or Remove" (TRK-268), mid-execution

Written 2026-12-30 (session clock ~2026-12-31 UTC) because the user asked to compact.
Resume by reading this file, then the plan. Do not trust this file for mutable state:
re-run the Step "Verify state first" commands.

## UPDATE 2027-01-01 — ALL PHASE 5 GATES DONE (this supersedes the "Phase 5 exit gates" list below)

HEAD is `d126eeb` (pre-review audit fixes: six of seven findings from `/private/tmp/claude-501/s/565825594765/scratchpad/preflight/REPORT.md`; the seventh, V6, is on TRK-322). Not pushed, no PR. Checked by the orchestrator at `d126eeb`: full suite `3652 passed, 0 failed, 19 skipped, 1 xfailed`; ruff clean; `probe-live-hooks: PASS`. Full suite at `914f376` was `3405 passed, 0 failed`. Codex whole-diff review (`codex review --base main`, round 1 of 1) at `d126eeb`: no findings; telemetry logged; `- [x] Second-opinion review` ticked in the plan. Leftovers noted on TRK-280 and TRK-322.

New live behaviour from `d126eeb`: `git add` with globs, braces or `:`-magic paths is blocked (name the files); abbreviated `--all`/`--update`/`--pathspec-*` flags are read as git reads them; brace/glob names in a push are blocked; the docs-only / pointer-only exemption applies only to a lone `git commit` with no pathspec and no `-a/-i/-o/-p` (so `git add x && git commit …` in one line needs passing test and lint runs); exempt commits now need a parseable `-m "type: …"` message.

ONLY REMAINING: Phase 6 — present the 4 completion options to the user; `/release` only on the user's explicit word; then flip the plan to `status: complete`; then the post-merge steps below.

## CURRENT STATE (2026-12-31 — read after the update above; it supersedes the task table rows for 17–19)

All 19 plan tasks are built and committed. Branch `chore/tune-up-repair-or-remove`, not pushed, no PR. Commits since Task 16: `d637f95` Task 17 build, `9a64996` Task 17 audit fixes, `7aad711` Task 18, `d889987` Task 19, `914f376` whole-branch QA fixes (HEAD at the time of writing; this handoff edit is uncommitted unless `git status` is clean).

Phase 5 exit gates:
1. Full suite + lint: last full run I READ was at `d889987`: `3387 passed, 0 failed, 19 skipped, 1 xfailed`. A full run at `914f376` was started in the background (task `b5la6kty6`); its result has NOT been read. Re-run if unsure: `python3 -m pytest -q /Users/cevin/.claude/skills/coding-team --rootdir /Users/cevin/.claude/skills/coding-team` (takes about 10 minutes; it may be moved to the background, which is fine for reading the result but does NOT count for the commit gate). Then `ruff check /Users/cevin/.claude/skills/coding-team` and `bash /Users/cevin/.claude/skills/coding-team/scripts/probe-live-hooks.sh` (one transient FAIL was seen on the non-repo hook `session-capture-check.py: timeout after 5s`; a re-run passed).
2. QA reviewer on the whole diff: DONE (one must-fix + cleanup, fixed in `914f376`; follow-ups on TRK-322 and TRK-271).
3. Doc-drift scan: counted as done by the QA review's dangling-reference and instruction-vs-guard sections plus Task 19 (orchestrator decision, told to the user).
4. Codex whole-diff review (`/second-opinion review`, required): NOT yet dispatched. Its mandatory pre-flight pattern check was delegated to a read-only agent (id `a70b3e9e687e0fa01`; report at `/private/tmp/claude-501/s/565825594765/scratchpad/preflight/REPORT.md`, diff at `…/preflight/branch.diff`). Next: read that report; fix any VIOLATION through an implementer; then run `codex review --base main` from the repo root with output captured to a scratchpad file (see `skills/second-opinion/reference.md` for the exact command; `codex exec` needs `< /dev/null`); validate every finding path exists in this repo; triage (real defect in what the branch built → fix via implementer; hardening/older → tracker; nit → drop); at most 2 Codex rounds; emit the run telemetry record (`harness codex --log`, see reference.md "Learning Capture" step 4); tick `- [ ] Second-opinion review` in the plan.

THE COMMIT GATE IS NOW STRICT (live in every session): a commit or push needs the MOST RECENT test run and the MOST RECENT lint run of the session to have finished with exit 0 as plain foreground commands (no pipe, no `;`, not backgrounded, not timed out). Recipe before any commit, including a docs commit when the repo has staged code: `python3 -m pytest -q /Users/cevin/.claude/skills/coding-team/hooks/tests/test_posttooluse_dispatcher.py` (51 tests, foreground), then `ruff check /Users/cevin/.claude/skills/coding-team`, then commit. A subagent's or a backgrounded failing/in-flight run in the same session re-locks the gate (state is per session; TRK-322).

Then Phase 6: present the 4 completion options; `/release` only on the user's explicit word; flip the plan to `status: complete`. After merge: the `~/.claude` session work on TRK-271 (pointer bump, `scripts/deploy.sh` to prune three dangling hook links, dead `GIT_SAFETY_ALLOW_COMPOUND` env + auto-mode rule — the rule removal needs the user's explicit word, stale "git pull is not gated" line in `~/.claude/CLAUDE.md`), memory-note updates, `track move TRK-268 done` only when merged and live. Then TRK-272 (with TRK-269 folded in), TRK-270, TRK-280. Another session's request to add a routing row to SKILL.md waits until this branch merges.

User-visible behaviour changes to mention at hand-off: every Bash call is about 47 ms slower (guard runs after each call); the full suite now takes about 10 minutes; unusual test runners (`tox`, custom scripts, `cd x; pytest`) no longer count — use `make test`/`npm run test` or an `&&` chain; I re-added a "pre-existing is not a reason to commit" line to the gate's block text (my call, user informed, no objection recorded).

## Task

Bring coding-team up to date for current models. User-chosen order (2026-12-30):
"tune-up first, then rebuild". Three steps, tracked under epic TRK-267:

1. **TRK-268 — repair or remove broken guards (THIS work, in progress).**
2. TRK-269 — rewrite instructions for current models (not started).
3. TRK-270 — move the build-and-review loop into a Workflow script (not started).

Spec for step 1: `docs/reports/2026-12-30-modernization-review.md` section 3 (12 findings).
Plan (19 tasks, strictly serial, `status: in-progress`):
`/Users/cevin/.claude/skills/coding-team/docs/plans/2026-12-30-tune-up-repair-or-remove.md`
**`docs/plans/` is gitignored — the plan exists on disk only. `git status` will never show it.**

## Acceptance criteria

- All 19 plan tasks have a commit (or an explicit user-approved skip); the plan's
  "Project-Specific Eval Criteria" section holds.
- Full suite green and `ruff check` clean on the branch.
- Phase 5 exit gates run: QA reviewer on the whole diff, doc-drift scan, Codex whole-diff
  review (`/second-opinion review`), and the plan's `- [ ] Second-opinion review` line ticked.
- User picks a completion option; `/release` ships; plan frontmatter flipped to `status: complete`.
- Then a `~/.claude` session does the submodule-pointer bump (two-repo ship flow) and TRK-271.

## Repo state (verified by command at handoff time)

- Repo: `/Users/cevin/.claude/skills/coding-team` (GitHub `cmillstead/coding-team`), branch
  `chore/tune-up-repair-or-remove`, not pushed, no open PR (`gh -R cmillstead/coding-team pr list` → empty).
- **Updated 2026-12-31.** `git status --short` → clean at `781bb00`.
- Commits on the branch above `main` (`fd7102e`), oldest first: `bd3ae6a`, `d6f86d2`, `6451bcf`,
  `ae0c400`, `d7e2773`, `bcc1d34`, `e94bb0d`, `1cf7222`, `30e9f94` (review, baseline fix, Tasks 1–2
  and their audit fixes, this handoff), then Task 3: `cd45c54` (build), `2856e20`, `15d3dec`,
  `781bb00` (three audit-fix rounds). Read `git log --oneline main..HEAD` for the truth.
- `~/.claude` (parent repo, coding-team is its submodule) is untouched by this work and must stay so.

## Files touched so far

- `docs/reports/2026-12-30-modernization-review.md` (new) — the review / spec
- `docs/reports/2026-12-30-hooks-survey.md` (new) — raw per-hook notes the review cites
- `docs/reports/2026-12-30-hook-contract-probe.md` (new) — probe results + "Agent name probe"
- `scripts/hook-contract-probe/probe_hook.py`, `scripts/hook-contract-probe/run.sh` (new)
- `hooks/tests/test_engram_pretool_inject.py`, `hooks/tests/test_pretooluse_dispatcher.py` (baseline fix)
- `docs/plans/2026-12-30-tune-up-repair-or-remove.md` (ignored, on disk)

## Plan progress

| Task | State |
|---|---|
| 1 hook-contract probe | Done (last fix `30e9f94`; 3 audit rounds, cap reached) |
| 2 agent `name` probe | Done (`ae0c400`). Outcome: **Variant B** for Task 7 |
| 3 live-hook probe | Done (`781bb00`; 3 audit rounds + one final fix round checked by the orchestrator: live probe PASS, suite `2008 passed, 18 skipped, 1 xfailed`, ruff clean). The script is a SMOKE TEST — see the dated notes in the plan's "Live-hook safety protocol" |
| 4 hermetic tests | Done (`5f6528e`, `362d220`, `3de1c39`, `2524e7c`, follow-up `fd1b226`; 3 audit rounds) |
| 5 delete deploy-drift-check | Done (`7b21de8`, `cc229e7`; 1 audit round). Live `~/.claude/hooks/deploy-drift-check.py` is now a dangling symlink; every session start lists it until TRK-271 prunes it |
| 6 trim hook-health-check | Done (`ccee09e`, `5ddb93f`; 2 audit rounds). Orchestrator check at `5ddb93f`: suite `2055 passed, 19 skipped, 1 xfailed`, ruff clean, probe PASS |
| 7 instruction-file corrections | Done (`a799d35`, review fixes `9e60ac8`; 1 review round). The plan's Variant B text for `SKILL.md:22` was wrong and is corrected in `9e60ac8`; `prompts/` restored in two lists. Other review items logged on TRK-272 |
| 8 delete `builder-self-check.py` | Done (`daef4fb`; 1 review round, no defects). Orchestrator check at `9e60ac8`: suite `2044 passed, 0 failed, 19 skipped, 1 xfailed`, ruff clean, probe PASS. **Baseline for Task 9 onward: 2044 passed.** Live `~/.claude/hooks/builder-self-check.py` is now a dangling symlink (TRK-271). Carried into Task 9: the new Write-route test should also cover an Edit event |
| 9 delete `loop-detection.py` | Done (`d236291`; 1 review round, no defects). Suite `2036 passed`, ruff clean, probe PASS |
| 10 PostToolUse advisories | Done (`d3f041f`, audit fix `0600514`; 1 review round). Suite at `d3f041f`: `2055 passed`. The lint reminder now really reaches the model; its false alarms on non-lint commands are logged on TRK-322, not fixed |
| 11 write-guard advisories | Done (`f49dad8`, audit fix `3a8995b`; 1 review round). Suite at `f49dad8`: `2025 passed, 0 failed, 19 skipped, 1 xfailed`. C1 reminder deleted and C1 returned to the live Codex-learnings set (D1 planner default, not an explicit user ruling). Leftovers on TRK-322. **Baseline for Task 12 onward: 2025 passed** (the two audit-fix commits were checked with their own test files only; the next full run covers them) |
| 12 codesight PostToolUse detection | Done (`9dd7425`, audit fix `7581a50`; 2 review rounds, second one clean). Suite at `7581a50`: `2051 passed, 0 failed, 19 skipped, 1 xfailed`, ruff clean. **Baseline for Task 13 onward: 2051 passed.** LIVE behaviour change in every session: codesight queries append to `~/.config/codesight-mcp/usage.log` again, and an Edit/Write under `~/src/<project>` starts a detached `codesight-mcp index` (30 s debounce, one indexer per project by flock, confined to resolved `~/src`). Leftovers on TRK-295 |
| 13 delete compound-command deny path | Done (`7cef311`; 1 review round, no defects). Suite `1980 passed, 0 failed, 19 skipped, 1 xfailed`. It surfaced pre-existing holes (`(git add .env)`, `{ git add .env; }`, `(git commit …)` on main); these were written into the plan as extra cases for Tasks 14 and 15. Interpreter-wrapper shapes (`bash -c`, `eval`) logged on TRK-280 |
| 14 close staging gaps | Done (`a641a91` build, `717348d` audit round 1, `01fd2e4` audit round 2). The splitter in `hooks/_lib/git.py` was replaced by one scanner `_ShellScan`; round 2 added comments, arithmetic, process-substitution redirect targets and live substitutions in unquoted-delimiter heredoc bodies. Orchestrator checks at `01fd2e4`: full suite `2339 passed, 0 failed, 19 skipped, 1 xfailed`, ruff clean, probe PASS. No third review round (round 2 mostly found defects in round 1's fixes; the Codex whole-diff review is the next check). Behaviour notes: a trailing `# comment` is dropped (`git add app.py # .env` is allowed); `((git add .env))` is arithmetic and not an add. Leftovers logged on TRK-280 |
| 15 protected-branch and push gaps | Done (`382036e` build, `1d6464c` audit round 1: ten items, `c686b15` audit round 2: three over-blocks narrowed). One audit (635 commands through the real hook) plus one regression re-run of the same commands; no third round. Orchestrator checks at `c686b15`: full suite `2899 passed, 0 failed, 19 skipped, 1 xfailed`, ruff clean, probe PASS. LIVE behaviour: push to main from any branch, pull/rebase on main, "switch to main then commit/merge/push" in one command, shell-keyword (`if git push …`) and `rtk`/`noglob`/`nocorrect` wrapped forms are blocked; a no-refspec push after a destination-changing `git config`/`git remote`/`git branch -u` is refused as unreadable. Leftovers on TRK-280 (two notes dated 2026-12-31). Lesson for Tasks 16-17 briefs: the builder twice left the live guard broken between Edits; briefs must say add → switch callers → remove |
| 16 verification classifier + locked state | Done (`9ee97d4` build, `204af98` audit round 1: linear capped prefix stripping, split only on real `&&` via new `git.and_segments`, no symlink-following on `.lock`/`.write-failed`). One audit, no second round. Orchestrator checks at `204af98`: full suite `3145 passed, 0 failed, 19 skipped, 1 xfailed`, ruff clean, probe PASS. LIVE: only real runner commands at the head of an `&&` segment are recorded as test/lint evidence; a command containing `do`/`then`/`else`/`elif`/`[[`/`function`/`case` or a function definition records nothing. The audit's items for Task 17 are in the plan under Task 17 ("Added 2026-12-31 from the Task 16 audit"), including the orchestrator decision that implementers commit on FOREGROUND runs and the orchestrator runs the full suite in the FOREGROUND (`timeout: 600000`) once the new gate is live. Leftovers on TRK-322 |
| 17–19 | Not started (17 commit gate requires a passing run; 18 dead output helpers, incl. unused `ask()` in `_lib/output.py` and `STALE_SECONDS` in `git-safety-guard.py`; 19 README/docs sync) |

**User rulings 2026-12-31:** (1) "finish this job first, then 272, fold 269 into it" — Tasks 7–19 finish and merge first; then TRK-272, which now carries TRK-269's scope. (2) D7: "remove the sentences, that's fine". (3) The user approved, and the orchestrator ran, a one-time delete of leftover `probe-live-hooks-run-*` dirs and `coding-team-active-plan-cache-*` files from the system temp dir; done, nothing owed.

**How to run Tasks 8–19 (lighter rules, recorded in the plan's "Live-hook safety protocol" notes):** one implementer, ONE review round, then the orchestrator sorts each finding — real defect in what the task built: fix; hardening or pre-existing weakness: log on a tracker item (TRK-306 for hook-health-check, TRK-272 for instruction text, new item otherwise); nit: drop. A second round only if the fix itself changed rule logic. Read-only reviewers of task N may run while the implementer of task N+1 works, if their files do not overlap. The orchestrator runs the full suite, ruff and the probe itself before closing a task. Codex whole-diff review at the end is unchanged and required. Why: the audit recorded on TRK-272 (176 findings: 12% real first-build defects, 11% defects from fix rounds, 74% hardening or nits; round 1 paid every time, rounds 2–3 mostly reviewed their own fixes).

Tracker items opened by this work: TRK-295 (hook state in world-writable `/tmp`), TRK-301 (lost "source hook has no deployed entry" warning), TRK-306 (hook-health-check leftovers, 16 low items). Triage rule now in the plan ("Live-hook safety protocol" notes): one review round per task; real defects fixed, hardening logged, nits dropped — the orchestrator's reading of the TRK-272 audit, not yet confirmed by the user in so many words.

(Updated 2026-12-31. "Remaining action 1" below is DONE and kept only as history.)

## Decisions and their canonical homes

| Decision | Home |
|---|---|
| Order: tune-up, then rebuild | Tracker: TRK-267 epic body; TRK-268/269/270 |
| D2: block `git rebase` while on main (user ruled 2026-12-30) | Plan, "User decisions" + Task 15 |
| D3/D4: `git reset --hard` and non-main force-push stay ungated (user said "yes" 2026-12-30) | Plan "User decisions"; follow-up TRK-280 |
| D1 (delete C1 path advisory, return C1 to Codex review), D5 (delete loop-detection), D6 (plain pull on main blocked, `--ff-only` allowed), D7 (remove sentences pointing at uninstalled skills) | Plan "User decisions" — planner defaults I told the user about; user did not object; NOT explicit rulings |
| Work in place, no worktree | Memory `project_worktree-isolation-design` + `reference_absolute-symlinks-alias-live-tree` (worktrees unsafe here); stated to user |
| Named Agent dispatch spawns a teammate that never exits; omit `name` for plain dispatch | `docs/reports/2026-12-30-hook-contract-probe.md` "Agent name probe"; memory `feedback-agent-idle-without-report.md` (updated 2026-12-30) |
| Out-of-repo fixes (`~/.claude` CLAUDE.md pull wording, `GIT_SAFETY_ALLOW_COMPOUND` in settings.json, dangling hook symlinks after deletions, stale `~/.claude/commands/*.md`) | Tracker TRK-271; plan "Out-of-repo follow-ups" |
| Plan review is closed: reviewer cap (3 rounds) and Codex cap (2 rounds) both reached; last revision was read by the orchestrator (Tasks 14–17) but not re-reviewed | This file only — it is history, not a rule |

## Blockers / open risks

1. **RESOLVED 2026-12-31 — full suite auto-backgrounded at ~180 s.** Measured: only SUBAGENT Bash
   calls are moved to the background at 180 s; the MAIN session runs the full suite (about 7 min)
   in the foreground. Ruling, written into the plan under Tasks 16 and 17: the orchestrator runs the
   full suite for those tasks. The rest of this item is the original write-up, kept as history.
   **Original: Full suite gets auto-backgrounded at ~180 s (was open, to resolve before plan Task 17).**
   The Task 1 implementer ran the suite with Bash `timeout: 600000` and the harness still moved it
   to the background at about 180 s (it then finished green). Plan Task 17 makes the commit gate
   refuse any test run whose `PostToolUse` carries `backgroundTaskId` / `timedOutAfterMs`. If the
   suite (≈185 s) can never finish in the foreground, no commit could pass the gate after Task 17.
   **Reproduced by the Task 1 harden auditor (a subagent):** with `timeout: 600000` the tool result
   was "Command was moved to the background (ID: …) after running for 180s. Output is being written
   to: …/tasks/<id>.output. You will be notified when it completes." It later completed with exit 0;
   wall time under 359 s. Two independent subagents saw it, so treat it as a fact of this
   environment for subagents; whether the MAIN session is also cut at 180 s is not yet measured.
   To do before Task 16/17: measure it in the main session; then choose and write into the plan one of — (a) find the setting that controls
   auto-backgrounding and document the foreground invocation, (b) make the suite finish under the
   limit (e.g. split into two invocations each under ~150 s; `pytest-xdist` would be a new
   dependency → ask the user first), (c) define an honest pass signal for a backgrounded run
   (needs design + a plan amendment). Do not "solve" it by having implementers run a narrower
   pytest after the full one — that is the dodge the gate exists to stop.
2. **Verification buffer eviction:** the Task 1 implementer's commit was blocked once ("linting not
   run") because the long suite run pushed the earlier ruff run out. Until Task 17 lands, tell every
   implementer: run `ruff check` LAST, right before `git commit`.
3. **Secrets in a subagent transcript (user informed, user's call):** the baseline-fix implementer
   ran a bare `env`; six live secrets are in that subagent's local transcript. Not written to any
   file or commit. Every brief since says "never print the whole environment".
4. **A parallel session is active on the same repo's tracker:** TRK-272 ("Lighten coding-team
   pipeline + instruction sc…"), TRK-278, TRK-279, TRK-282 appeared in `track list` during this
   session and were NOT created here. TRK-272 may overlap TRK-269. Check with the user before
   starting TRK-269, and `git fetch` + re-check branch state before every push.

## Remaining actions

### 0. Verify state first (always)

```
git -C /Users/cevin/.claude/skills/coding-team fetch
git -C /Users/cevin/.claude/skills/coding-team branch --show-current     # expect chore/tune-up-repair-or-remove
git -C /Users/cevin/.claude/skills/coding-team status --short            # expect empty
git -C /Users/cevin/.claude/skills/coding-team log --oneline -8
grep -n "^status:" /Users/cevin/.claude/skills/coding-team/docs/plans/2026-12-30-tune-up-repair-or-remove.md   # expect status: in-progress
```

Then `/coding-team continue` (routes through `phases/session-resume.md`), or drive Phase 5 by hand
from `phases/execution.md` + `phases/audit-loop.md`.

- Looks broken but isn't: the SessionStart banner lists a stale local branch
  `feat/engram-delivery-hooks` and "3 instruction files over 200 lines" — both pre-existing, not ours.
- While the plan is `in-progress`, `hooks/write-guard.py` blocks Edit/Write to `agents/`, `phases/`,
  `skills/**/SKILL.md`, `commands/`, `hooks/**`, `SKILL.md` unless the path is listed under
  `instruction_files:` in the plan frontmatter (65 entries). A block on an unlisted file is correct:
  add the path to the frontmatter (the orchestrator edits plan frontmatter; the Edit must replace the
  whole `---` block in one call), never use the env override.

### 1. Finish Task 1's audit round — DONE (history only; skip to action 2)

- Spec reviewer result (in hand): Spec PASS; one medium finding to fix — in
  `scripts/hook-contract-probe/run.sh` cases **c1 and c5b pass on an empty answer file**
  (judge near `:156-157`, `:178-179`); fix = require the literal `NONE-VISIBLE` in the answer for
  c1 and c5b, and require `claude` exit 0 for every case. Low findings to fix in the same round:
  header comment at `run.sh:10-12` overstates "every file goes to <out-dir>"; three report sentences
  in `docs/reports/2026-12-30-hook-contract-probe.md` overreach (`:164` "at once" → fires when the
  call is handed to the background / timeout elapses; `:44-45` "none of the user's own hooks…take
  part" is an inference from flags, say so; `:152-153` scope to "a Bash call that exits non-zero").
  Low finding 2 (t1/t2 FAIL/INCONCLUSIVE judge branches never exercised): orchestrator ruling =
  fix cheaply if the judge can be fed a hand-written `events.jsonl`; otherwise record as accepted.
- Harden-auditor result (in hand; 0 critical, 0 high, 2 medium, 4 low; its verification run was
  green: status clean, `bash -n` clean, ruff clean, three refusal paths exit 2 and create nothing,
  suite `1687 passed, 0 failed, 18 skipped, 1 xfailed`). All six get fixed in the round:
  1. MEDIUM `run.sh:40-53` (`is_inside`, `check_out_dir`): the out-dir refusal compares path
     components case-sensitively on a case-insensitive volume — `/Users/cevin/.CLAUDE/x` and
     `/Users/cevin/.Claude/skills/Coding-Team/x` are ACCEPTED. Fix: decide containment by file
     identity (`os.path.samefile` / `st_dev`+`st_ino` of each existing ancestor vs each forbidden
     root); keep the component check as a second layer. Also correct the header claim at
     `run.sh:10` and report line 22.
  2. MEDIUM `run.sh:290-298, 151-164, 178-179`: same defect the spec reviewer found — `claude_exit`
     never feeds the verdict; c1, c5b and c3's "nonce absent" half pass on an empty answer. Fix:
     pass `claude_exit` to the judge (non-zero → FAIL/INCONCLUSIVE) and require a non-empty answer,
     with the literal `NONE-VISIBLE` for c1 and c5b.
  3. LOW `run.sh:54-60, 228`: an existing empty out-dir is accepted without an owner check. Fix:
     create the leaf dir in the script with mode 700 and fail if it exists (or require
     `st_uid == getuid()` and no group/other write bit).
  4. LOW `run.sh:274-288`: `--allowedTools Bash` is unrestricted; a wandering model could read
     `settings-<case>.json` (holds the nonces). Fix: scope the permission to the case's command
     (`--allowedTools "Bash(<cmd>)"`) or pass nonces to the hook by env var, not a readable file.
  5. LOW `probe_hook.py:8-29`: validate argv and `PROBE_OUT` up front with a one-line stderr
     message; cap the stdin read (1 MB). NOTE: the plan gives this file's content as "exact" —
     the fix changes it on purpose; say so in the commit message.
  6. LOW report `:24`, `:67`: replace the machine-specific scratch path with `<out-dir>`.
  (The empty `## Agent name probe` heading it mentions is already filled by `ae0c400`.)
  Scratch leftovers: `/private/tmp/claude-501/s/565825594765/scratchpad/harden-audit/` holds two
  empty dirs; the "added working directory" notice for `…/links/to-claude-home` was the auditor's
  refusal test and that path is already removed. Not damage.
- Then dispatch ONE implementer with all findings from both auditors, re-audit with FRESH auditors
  (max 3 rounds, stop-lines in the plan "Review-loop stop-lines"), mark Task 1 complete.
- Re-running the probe costs ~11 short `claude -p --model haiku` calls and needs a fresh out-dir:
  `bash /Users/cevin/.claude/skills/coding-team/scripts/hook-contract-probe/run.sh <out-dir>`
  where `<out-dir>` is a path that does not exist yet, outside the repo and ~/.claude (the script
  creates it and refuses an existing directory)
  → expect `hook-contract-probe: ALL PASS (11 cases)`, exit 0.

### 2. Tasks 3 → 19, one at a time, in order

For each task: record BASE sha → dispatch implementer → completeness check (count plan steps vs
report) → `git status --short` clean check → audit (spec reviewer + harden auditor always; simplify
auditor when the task adds non-trivial code; `Coding Team Harness Engineer` when `hooks/*` or
`agents/*.md` change; `Coding Team Prompt-Craft Auditor` for Task 7) → fix round(s) → next task.

- Gate commands (verified this session): full suite
  `python3 -m pytest -q /Users/cevin/.claude/skills/coding-team --rootdir /Users/cevin/.claude/skills/coding-team`
  → `2008 passed, 0 failed, 18 skipped, 1 xfailed` (orchestrator run of 2026-12-31 at `781bb00`,
  about 7 minutes; it grows with every task that adds tests. The xfail is `test_clean_tree_gate.py::test_baseline_dirty_file_reedited_is_known_leak`,
  expected). Lint: `ruff check /Users/cevin/.claude/skills/coding-team` → `Ruff: No issues found`
  (output is rtk-wrapped; that line is the pass).
- From Task 3 on, after every hook edit: `bash /Users/cevin/.claude/skills/coding-team/scripts/probe-live-hooks.sh`
  → last line `probe-live-hooks: PASS` (run 2026-12-31 at `781bb00`: PASS, about 10 s). It is a
  smoke test: for tasks that change a guard's rules (6, 11, 13, 14, 15, 16, 17) the hook's own
  pytest file is the gate. The plan's "Live-hook safety protocol" lists exact source strings the
  probe's test file depends on; a task that changes one updates the test file in the same task.
- Audit rounds per task are capped at 3 (plan "Review-loop stop-lines"). Tasks 1 and 3 both hit it.
- Left for the user: 111 leftover temp folders named `probe-live-hooks-run-*` / `probe live hooks
  run *` in the system temp dir (from killed test runs before `781bb00`). Harmless. Not deleted.
- Subagent hygiene learned the hard way (put in every brief): delete only files you created, by
  exact path; never by name pattern or content match in `/tmp`; never run the real
  `session-start-dispatcher.py` or `prompt-dispatcher.py` against the real HOME.
- Hooks are LIVE: `~/.claude/hooks/*` are symlinks into this repo's `hooks/`. A syntax error in
  `hooks/_lib/output.py`, `_lib/__init__.py` or `_lib/event.py` blocks every Edit/Write/Bash.
  If a tool call returns `HOOK CRASH`: STOP, do not repair through another tool, hand the user the
  plan's "Wedge recovery" command (plan section "Live-hook safety protocol"):
  `git -C /Users/cevin/.claude/skills/coding-team stash push --include-untracked -m "wedge-rescue" -- hooks/`
  (tested by the planner in a scratch clone only, never on the live checkout).
- Task 7 input: Variant B wording (see probe report). Task 2 is already done.
- Looks broken but isn't:
  - A guard may block a Bash command that merely CONTAINS the text of a broad `git add` (e.g. in a
    heredoc). Known, errs toward block; write such files with the Write tool.
  - `rtk` rewrites many Bash commands (`grep` → `rtk grep`); auto mode may ask you to re-issue the
    rewritten call. zsh needs `--include=*.md` quoted (`"--include=*.md"`).
  - `ENGRAM_PRETOOL_SCORE_FLOOR=0.60` is in the session env (from `~/.claude/settings.json`); tests
    that spawn the injector must scrub it — `d6f86d2` did that for two helpers. Other test helpers
    still start from `{**os.environ}`; plan Task 4 (hermetic tests) is the place to generalise it.
  - Running the suite appends rows to `~/.claude/security/phase-gate-overrides.log` and
    `~/.config/codesight-mcp/usage.log` until Task 4 lands. Expected, not a regression.
  - `codex exec` hangs without `< /dev/null`; `-o <file>` DOES exist now (the skill text says it
    does not); `-C <dir>` sets the repo; use `-s read-only` for reviews.

### 3. Phase 5 exit gates, then Phase 6

Follow `phases/execution.md` "Plan Completeness Verification" onward, `phases/doc-drift-scan.md`,
`phases/post-execution-review.md`, `phases/completion.md`. Codex whole-diff review is REQUIRED
(tier Large). Its pre-flight means reading `skills/second-opinion/codex-learnings.d/_header.md`
plus every top-level entry (36 live entries at handoff; C1 returns to the live set in Task 11).
Ship through `/release` only on the user's word; return-to-base is
`git fetch origin main:main` → `git checkout main` → `git branch -d chore/tune-up-repair-or-remove`.
After Task 15 lands, a plain `git pull` on main is blocked by design; use `--ff-only`.

### 4. After the branch merges

- `~/.claude` session: submodule pointer bump via branch + PR (memory
  `feedback_coding-team-two-repo-ship-flow`), run `scripts/deploy.sh` once to prune the dangling
  hook symlinks the deletions leave, then TRK-271.
- Update memory notes the plan lists under "Out-of-repo follow-ups" item 5
  (`feedback_verification-buffer-eviction-blocks-pushes`, `project_compound-allow-no-autoallow-surface`,
  `feedback_tee-masks-exit-codes`). `feedback-agent-idle-without-report` is already updated.
- `track move TRK-268 done` only when merged AND live.

## Dispatch templates (what worked this session)

- **Never pass `name`** to the Agent tool. Agents run async; the report arrives as a hand-back
  message. One implementer at a time.
- Implementer (`subagent_type: "Coding Team Implementer"`): tell it to READ the task from the plan
  by line range (re-derive ranges with `grep -nE "^### Task " <plan>` — numbers shift when the plan
  is edited) plus plan sections "Context Brief", "Live-hook safety protocol", "Execution order";
  give the baseline counts; require: one command per Bash call, no `cd`, no pipes to tail/tee,
  never print the whole environment, stage by explicit file name, never `git commit -a`,
  `ruff check` last before commit, commit message ends with
  `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`, STOP on `HOOK CRASH`, report with
  per-step evidence + pre-fix RED output verbatim + `git status --short`.
- Spec reviewer (`"Coding Team Spec Reviewer"`, no shell): give task line range, the implementer's
  report pasted, `git log --oneline BASE..HEAD` pasted, and ask specifically for vacuous
  verdicts/tests.
- Harden auditor (`"Coding Team Harden Auditor"`, has Bash): security/robustness review of the
  changed files PLUS the independent verification run (status, lint, full suite, task-specific
  both-ways checks). Report only.

## Scratch material (volatile — `/private/tmp/claude-501/s/565825594765/scratchpad/`, lost on reboot)

`codex-plan-review-r1.txt`, `codex-plan-review-r2.txt` (Codex's two plan reviews; all findings are
already folded into the plan), `rev/plan-before-r6.md` (plan before the last revision),
`hook-probe/` and `hook-probe-task1/` (probe run artifacts; results are recorded in the probe
report), `metrics.py` (summary of `~/.claude/harness-metrics.jsonl`). Nothing here is needed to
finish; the repo copies are authoritative.
