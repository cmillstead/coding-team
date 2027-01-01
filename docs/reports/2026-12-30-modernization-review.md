# coding-team modernization review — 2026-12-30

Scope: read-only review of this repo (skill file, phase files, agent files, hooks, scripts) against
the models and Claude Code features available today. Nothing was changed.

How it was done: I read `SKILL.md`, 12 of the 25 phase files, 4 of the 9 agent files, the June
Workflow design doc, and the run log (`~/.claude/harness-metrics.jsonl`). One helper read every hook
and ran the test suite. One helper read the current official docs. Raw hook notes:
`/private/tmp/claude-501/s/565825594765/scratchpad/hooks-survey.md` (scratch — will not survive a reboot).

Each claim below is marked **[checked]** (I confirmed it myself with a command), **[helper]** (a
helper read the code, I did not re-check), or **[docs]** (rests on the published docs, not a live test).

## 1. The short version

- The pipeline's *shape* is still sound. Its *wording* and about half of its *guards* are aimed at
  problems older models had.
- Several guards are not doing anything today. Some never did.
- The repo has been quiet since 2026-09-06, and the run log stops on 2026-09-01 [checked].
- Three things are clearly worth keeping as they are: the outside-model review, the size-and-risk
  ladder, and the small set of true safety blocks.

## 2. What is earning its keep

| Thing | Evidence |
|---|---|
| Outside-model (Codex) review | Of 14 runs that recorded an outcome, 12 ended with code changes, 2 with none [checked] |
| Size-and-risk ladder (`phases/task-weight.md`) | One place decides which checks run. The idea is right; the file is 99 lines saying it about five times |
| Plan file as the single state | Survives `/clear`; hooks and resume both read it |
| True safety blocks | No commit/push/merge on a protected branch, no secret-named or broad `git add`, no edits to committed migrations [helper] |
| Read-only reviewers | Keeps "finding" and "fixing" apart |
| Knowledge-graph notes on file reads | Worked on nearly every Read in this session [checked] — but 766 of 1,953 logged attempts were errors, each up to 2 s of waiting [helper] |

Test suite: 1,687 passed, 18 skipped, 1 expected-fail, 0 failed, 185 s [helper].

## 3. Things that are broken or switched off today

1. **Warnings from hooks probably never reach the model.** `hooks/_lib/output.py:19-26` prints
   `{"decision":"allow","reason":...}`. The current docs say that shape is logged, not shown to the
   model. Affects the loop detector, the lint-warning nag, write-guard's four advisories, and the
   "tests failed" notice. [docs — needs one live test]
2. **Two hooks look for the wrong field name.** After-tool events carry `tool_response`. These
   check for `tool_result`: `hooks/codesight-hooks.py:202`, `hooks/git-safety-guard.py:1175`
   [checked]. Effect: codesight auto-reindex and usage logging never run; the commit gate never
   learns whether tests passed [helper].
3. **The "tests ran before commit" gate checks that a test command was typed, not that it passed.**
   A failing run still unlocks the commit (`hooks/git-safety-guard.py:1205-1226`, `:1361-1373`) [helper].
4. **The loop detector cannot see failures.** After-tool hooks do not fire on a failed shell
   command, and no failure hook is registered — `PostToolUseFailure` is absent from
   `~/.claude/settings.json` [checked].
5. **The chained-command block is switched off for every session.** `~/.claude/settings.json:13`
   sets `GIT_SAFETY_ALLOW_COMPOUND=1` [checked]. `hooks/_lib/compound_allow.py` (156 lines, 245 test
   lines) therefore never blocks.
6. **`hooks/builder-self-check.py` runs ruff, mypy and tests after every edit and nothing reads the
   result** (it writes only to `/tmp/builder-self-check.log`) [helper].
7. **Half of `hooks/hook-health-check.py` (about 340 lines) reads files nothing has written since
   2026-03-28** [helper].
8. **`hooks/deploy-drift-check.py` cannot detect drift.** Deployed hooks are symlinks, so its
   compare always matches [helper; matches existing memory note].
9. **Safety gaps.** `git status && git add -A`, `git add -u` and `git commit -a` get past the
   broad-add block. `pull`, `rebase`, `reset --hard` and force-push are not gated at all [helper].
10. **Agent-team mode is on** (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`, `settings.json:8`)
    [checked]. Per the docs, any agent launched with a `name` then becomes a "teammate", not a plain
    helper. `SKILL.md:23` tells the orchestrator to launch with `name`. This likely explains the
    "agent goes idle without reporting" problem already in memory. [docs]
11. **Instructions point at things that do not exist** [checked]: `/brainstorming` (`SKILL.md:10`),
    `~/.claude/skills/skill-taxonomy.yml` (`phases/design-team.md:119`), `/harness-retro`
    (`phases/completion.md:144`), a `prompts/` directory (`SKILL.md:158`), gstack skills (`/ship`,
    `/retro`), `TaskOutput` (`phases/design-team.md:42`), and the context-keep memory tool
    (`phases/planning.md:54`, `phases/completion-reference.md:43`).
12. **The test suite writes into real files outside the repo**:
    `~/.claude/security/phase-gate-overrides.log` [checked] and `~/.config/codesight-mcp/usage.log`
    [helper]. The helper's run added rows to both.

## 4. Leftovers from older models

Anthropic's current guidance for the newest models [docs]: calm wording works better than shouting;
give the goal and the reason, not a script; remove "double-check your work" and "always delegate"
lines, because new models already do both and the push makes them overdo it; a rule containing
"never" is read as absolute.

Measured against that:

- **Shouting.** Lines containing MANDATORY / CRITICAL / NEVER / MUST / "Do NOT" / VERBATIM / "Known
  rationalization" [checked]: `skills/release/SKILL.md` 17, `phases/execution.md` 13,
  `agents/ct-implementer.md` 13, `skills/second-opinion/SKILL.md` 13, `phases/planning.md` 10.
- **Arguing with imagined excuses.** `phases/named-rationalizations.md` (71 lines) plus inline
  "Known rationalization:" lines in most files. Written to out-argue a model that looked for exits.
- **"Context pressure" rules.** `phases/planning.md:144-153`, `phases/execution.md:153-154`, and
  "clear at 60%" prompts in five phase files [checked]. These were tuned for a small window. On a
  1M window, 60% is 600,000 tokens.
- **The 200-line cap.** Blocking at `hooks/write-guard.py:910` [helper]; its stated reason is that
  shouted labels stop working past 200 lines. Current docs say keep a skill file under 500 lines.
- **Plans that contain the finished code.** `phases/plan-format.md:125` asks for complete code and
  2-5 minute steps so the implementer has "nothing to infer". The planner writes the code, then the
  implementer types it again.
- **Pasting shared files into every prompt.** `phases/execution.md:88-91` has the orchestrator read
  and paste code-style, command-hygiene and golden-principles into each implementer prompt. Agent
  files can now preload these themselves (`skills:` field) [docs].
- **"The CLAUDE.md delegation rule does not apply to you."** Repeated in every agent file. Agent
  files can now skip CLAUDE.md entirely (`omitClaudeMd: true`) [docs].
- **Two definitions of each reviewer.** `phases/audit-loop.md:12` says to launch reviewers as the
  generic "Explore"/"general-purpose" types and paste the agent file in. The `ct-*` agents are
  registered as real agent types today [checked — they appear in this session's agent list].
- **A ban on per-agent model settings** (`scripts/check-model-tiers.py`). Sensible reason (a
  hard-coded model silently downgraded 20 runs). But agents can now also set an *effort* level
  [docs], which this repo does not use.
- **Agent cleanup lore.** `TaskStop` reaping in `phases/audit-loop.md:22` and
  `phases/completion.md:165-169` works around behaviour that item 3.10 may be causing.
- **Features not used at all**: per-agent effort, per-agent worktree isolation, the Workflow tool,
  hook matchers (all four hooks match every tool call; a do-nothing pass costs about 0.15 s before
  and after each call [helper]), path-scoped rules, and the built-in `/code-review`, `/simplify`
  and `/security-review`, which overlap the simplify and harden reviewers.

## 5. Size and cost

- Hooks: 11,651 lines of code, 23,655 lines of tests [helper]. By the helper's sort, true safety
  blocks are a small share; most of the rest polices process (who may edit which file when, whether
  the tree is clean, whether a checkbox is ticked).
- Run log, 38 runs [checked]: 228 implementer launches and about 220 reviewer launches. Average
  2.2 review rounds and 10.9 findings per run.
- The log does **not** record which reviewer found what. So today nobody can say which of the four
  per-task reviewers is worth its cost. That has to be measured before anything is cut.

## 6. Where the docs and the code disagree

The code is what runs.

- `~/.claude/CLAUDE.md` says a `git pull` on main is blocked. It is not gated (`hooks/git-safety-guard.py:395`) [helper].
- `~/.claude/CLAUDE.md` names `claude-opus-4-8[1m]` as the model to keep. This session runs Fable 5.2.
- `hooks/deploy-drift-check.py:18-26` says three hooks must not be deployed; `scripts/deploy.sh:34-37` deploys every hook [helper].
- `hooks/ci-orphan-detector.sh:148` recommends `git checkout <base> && git pull`, the opposite of the return sequence in `~/.claude/CLAUDE.md` [helper].
- `SKILL.md:51` describes a `Task` tool as the agent spawner; `SKILL.md:23` says it is the `Agent` tool.
- `phases/design-team.md:119` says the team reads a skill taxonomy file; `phases/planning.md:19` says no taxonomy file is needed; the file does not exist.

## 7. Recommended order of work

**Step 1 — Repair or remove.** Every item in section 3. For each dead guard, decide: fix it (if it
guards something real, like 3.3 and 3.9) or delete it with its tests (3.5, 3.6, 3.7, 3.8). Remove
the dead references. Stop the tests writing outside the repo. Start by live-testing 3.1 and 3.10,
since both rest on docs.

**Step 2 — Rewrite the words for today's models.** Calm tone, goal plus reason, one statement of
each rule. Drop the context-pressure rules and the excuse-arguing. Lighten the plan format. Move
shared context into agent settings (`skills:`, `omitClaudeMd`, `effort`). Add "which reviewer found
it" to the run log. Judge it by running the same real task before and after.

**Step 3 — Move the loop into a Workflow script.** The June design
(`docs/plans/2026-06-20-coding-team-workflow-refactor-design.md`) was parked on four unknowns.
Three are now answered [docs]: structured results, `pipeline()` and `log()` all exist. The
exact caching promise on resume is still not stated. Pilot the build-and-review loop first, as that
doc proposed. Once a script runs the steps, the hooks that only police step order can go.

Steps 1 and 2 are needed whichever way step 3 goes.
