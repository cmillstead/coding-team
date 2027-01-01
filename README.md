# coding-team

Self-contained agent team skill for [Claude Code](https://claude.com/claude-code). Design, plan, execute, verify, and ship code — end to end.

## What it does

Assembles specialist agent teams to collaboratively work through code tasks. The skill routes your request to the right phase, assembles the right team, picks the right coordination mode, and manages the full lifecycle:

1. **Dialogue** — clarify requirements, explore approaches, get alignment
2. **Design team** — specialist workers analyze the problem from multiple angles
3. **Spec review** — automated reviewer validates the design doc
4. **Planning** — detailed TDD implementation plan
5. **Execution** — task teams (implementer + audit team) build and verify
6. **Completion** — full verification, learning loop, then merge / PR / keep / discard

The main SKILL.md (~200 lines) at the repo root is the pipeline itself — it is a router that knows the phase sequence, input/output contracts, and which file in `phases/` to read for details. `commands/build.md` is a thin slash-command alias: it carries no phase logic of its own and simply tells the agent to read `SKILL.md` and follow `phases/*.md`. Phase files in `phases/` load on demand. Commands in `commands/` can be invoked as standalone slash commands.

## Architecture

### Composable phases

`SKILL.md` is the router and the pipeline: it knows the phase sequence, input/output contracts, and which file to read for details. `commands/build.md` is a thin alias that hands off to `SKILL.md` — it exists only so `/build` works as a slash command. Phase files load on demand. Commands can be invoked independently outside the pipeline.

**Context window budget:**

| Invocation | Loaded | Lines |
|---|---|---|
| `/coding-team` (router decides) | SKILL.md | ~200 |
| `/coding-team` → resume session | SKILL.md + `phases/session-resume.md` | ~313 |
| `/coding-team` → Phase 1 (dialogue) | SKILL.md + `phases/dialogue.md` | ~239 |
| `/coding-team` → Phase 2 (design) | SKILL.md + `phases/design-team.md` | ~353 |
| `/coding-team` → Phase 4 (planning) | SKILL.md + `phases/planning.md` | ~382 |
| `/coding-team` → Phase 5 (execution) | SKILL.md + `phases/execution.md` | ~405 |
| `/coding-team` → Phase 5 post-exec | SKILL.md + execution + `phases/post-execution-review.md` | ~481 |
| `/coding-team` → Phase 6 (completion) | SKILL.md + `phases/completion.md` | ~361 |
| `/build` (command, alias) | `commands/build.md` → `SKILL.md` + active phase | ~25 + pipeline |
| `/debug` (standalone) | `skills/debug/SKILL.md` only | ~200 |
| `/verify` (standalone) | `skills/verify/SKILL.md` only | ~55 |
| `/prompt-craft` (standalone) | `skills/prompt-craft/SKILL.md` only | ~152 |
| `/doc-write` (standalone) | `skills/doc-write/SKILL.md` only | ~189 |
| `/dep-audit` (standalone) | `skills/dep-audit/SKILL.md` only | ~108 |
| `/migration-guide` (standalone) | `skills/migration-guide/SKILL.md` only | ~127 |
| `/onboard` (standalone) | `skills/onboard/SKILL.md` only | ~101 |
| `/a11y` (standalone) | `skills/a11y/SKILL.md` only | ~106 |
| `/api-qa` (standalone) | `skills/api-qa/SKILL.md` only | ~93 |
| `/incident` (standalone) | `skills/incident/SKILL.md` only | ~129 |

Phase files do not reference each other. The SKILL.md's phase contracts define the input/output handoff between phases.

### Agent teams vs subagents

The skill uses two coordination modes and picks between them at every dispatch point using a three-signal heuristic:

**Agent teams** (native Claude Code agent teams — `TeamCreate` to form a team, the `Agent` tool with `name`/`team_name` to spawn teammates into it, `SendMessage` for direct messaging, `TaskCreate`/`TaskList`/`TaskUpdate` for the shared task list, `TaskStop` + lead-only cleanup for teardown) — used when agents need to coordinate in real time. There is no `Teammate` tool. Requires `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`, v2.1.32+, Opus 4.6.

**Subagents** (Task/Agent tool, fire-and-forget) — used when work is pre-decomposed, independent, and agents just need to execute and report back.

The deciding question: **will one agent's work affect another agent's work in real time?** Yes → agent teams. No → subagents.

Three signals evaluated at each dispatch point:

| Signal | Yes → leans agent teams | No → leans subagents |
|---|---|---|
| **COORDINATION** — will agents need to talk? | Shared files/state, one agent's findings change another's approach | Provably independent scope, no overlap |
| **DISCOVERY** — is decomposition known upfront? | Unknown root cause, uncertain task boundaries | Pre-partitioned by user or plan |
| **COMPLEXITY** — does the work require judgment? | Design decisions, architectural trade-offs, ambiguous requirements | Mechanical changes, pattern-apply, copy-paste from spec |

COORDINATION is the dominant signal. If agents don't need to talk to each other, subagents are almost always right — even for complex tasks.

**Typical routing by phase:**

| Phase | Typical mode | Why |
|---|---|---|
| Design team (primary analysis) | Agent teams | Workers analyze unknown codebase from different angles, cross-domain concerns |
| Design team (cross-review) | Agent teams | Workers challenge each other's findings directly |
| Execution (implementer per task) | Subagents | Plan pre-decomposes into independent tasks with distinct files |
| Execution (audit team) | Subagents | Read-only reviewers report independently to lead |
| Debugging (3+ competing hypotheses) | Agent teams | Investigators disprove each other in real time |
| Parallel fix (independent domains) | Subagents | Pre-triaged, no coordination needed |
| Parallel fix (shared infrastructure) | Agent teams | Cross-domain discovery prevents conflicting fixes |

When agent teams aren't available, all patterns fall back to subagents.

## How it works

### Session routing

When invoked, the skill detects available coordination tools (agent teams vs subagents only), then checks whether you're continuing prior work. If you mention a phase, task number, feature name, or "continue" — it finds the **main repo root** (not a worktree), lists `docs/plans/*.md` to discover existing plans (never guesses filenames), reads headers to match your request, checks git log for progress, and for sessions idle 24+ hours checks what changed on main and surfaces a context refresh before resuming at the next incomplete task.

For fresh tasks (no prior plans), it routes based on what you bring:

| You have... | Entry point |
|---|---|
| Task modifying CC instruction files + vague request | Phase 2 with Prompt/Skill Specialist |
| Task modifying CC instruction files + complete spec | Phase 4 with prompt-craft advisory |
| CC behavioral issue ("CC keeps doing X", "CC ignores instructions") | `/prompt-craft diagnose` |
| A vague idea or new feature request | Phase 1 — dialogue to clarify |
| A design or spec, needs a plan | Phase 4 — planning worker |
| A plan file, ready to build | Phase 5 — execution |
| A bug report or test failure | `/debug` skill |
| A PR with review feedback | `/review-feedback` skill |
| Multiple independent failures | `/parallel-fix` skill |
| Single-file change under 20 lines with a complete spec | Phase 5 with a single task |

### Phase 1: Dialogue

Reads project context, then asks clarifying questions one at a time — multiple choice preferred, open-ended when needed. For UI-related work, a visual companion is offered.

Proposes 2-3 approaches with trade-offs: at least one minimal viable approach (smallest diff), at least one ideal architecture approach (best long-term trajectory), and for complex features a dream state sketch (current → this plan → 12-month ideal). No work begins until you approve.

### Phase 2: Design team

Before spawning workers, the skill retrieves context from prior sessions: project-local `docs/team-memory.md` (codebase facts and known landmines) and relevant past episodes via engram hybrid search (pattern-matched, not keyword-matched). Both are passed as advisory context to all workers.

A Team Leader spawns specialist workers to analyze the problem. Workers run in parallel and are composed dynamically based on what the task needs.

**Specialist roles:**

| Role | Focus | Skip when |
|---|---|---|
| Architect | System design, composability, data flow | Trivial bug fixes |
| Senior Coder | Implementation approach, patterns, idiomatic code | Never |
| UX/UI Designer | First-run UX, error messages, discoverability | Pure backend / no user-facing surface |
| Tester | Test strategy, edge cases, coverage | Never |
| Security Engineer | Trust boundaries, input validation, threat model | Pure refactors with no new surface area |
| DevOps/Infra | CI/CD, deployment, observability | No deployment or infra changes |
| Data Engineer | Schema design, migrations, query performance | No data layer changes |
| Performance Engineer | Profiling, benchmarks, latency budgets | No performance-sensitive paths |
| Technical Writer | API docs, user guides, changelog | No public-facing or doc surface |
| Prompt/Skill Specialist | Prompt quality, skill coverage, instruction clarity | No prompt/skill changes in scope |

**Team sizing:**

| Complexity | Workers | Signals |
|---|---|---|
| Simple (1-2 files) | 2 | Isolated bug, single concern |
| Moderate (3-10 files) | 3-4 | Multi-file changes, 2-3 concerns |
| Complex (10-30 files) | 4-6 | Cross-cutting concerns, large features |
| Very complex (30+ files) | 6-9 | Full-stack features, systemic changes |

Workers produce findings from their specialist lens, then a cross-review pass lets workers flag cross-domain issues (via direct messaging with agent teams, or leader-mediated with subagents). The Team Leader synthesizes everything into a design doc.

If a worker's output is thin, off-scope, or low quality, the Team Leader respawns it with a tighter prompt rather than patching around bad output.

### Phase 3: Spec review

The design doc is written to `docs/plans/YYYY-MM-DD-<feature>-design.md` and passed through an automated spec reviewer that checks for completeness, consistency, clarity, scope, and YAGNI violations. Up to 3 review iterations before surfacing issues to you. You get a final review before proceeding.

### Phase 4: Planning

A Planning Worker (Architect + Senior Coder) produces a detailed implementation plan. Before writing tasks, it challenges scope: what existing code already solves sub-problems, what is the minimum set of changes, and if 8+ files or 2+ new classes are needed, can it be simpler?

**Plan structure:** header with goal/architecture/tech stack, context brief (environment, sacred paths, decision history, external dependencies, known landmines), project-specific eval criteria for auditors (accumulated from `docs/project-evals.md` + context-derived), file structure mapping, tasks with exact file paths, line ranges, complete code, exact commands with expected output. Each step is one action (2-5 minutes) with no ambiguity. Includes a failure modes table, NOT in scope section, what already exists section, and a traceability table when sourced from scan findings or review feedback — every input item mapped to fix, defer, or false positive. Nothing silently dropped.

The plan goes through an automated plan reviewer (up to 3 iterations) before being saved to `docs/plans/YYYY-MM-DD-<feature>.md`.

### Phase 5: Execution

The main agent is the **orchestrator** — it dispatches agents, reads results, and decides what to do next. It never writes code, edits files, or runs tests directly during this phase.

Before the first task, the full test suite runs to establish a **baseline**. Pre-existing failures are fixed before new work begins.

Each task gets a **task team**: an implementer (using TDD) plus an audit team of 3-4 reviewers (spec and simplify are read-only; harden has Bash access for dependency audits) dispatched in parallel after the implementer reports done.

**Implementer** reports one of: DONE, DONE_WITH_CONCERNS, NEEDS_CONTEXT, or BLOCKED. Every report carries **pre-fix RED evidence**: per new-or-modified test, either the verbatim failing output captured before the fix, or an explicit reason it was legitimately green, could not be made to fail, or that no test changed. A test that cannot be made to fail is itself a finding, not something to keep quietly. Blocked tasks are assessed and escalated — never ignored or retried without changes.

**Audit team** (read-only, fresh agents each round):
- **Spec reviewer** — does the code match the spec? Was TDD followed, and is the pre-fix RED evidence present and sound? Flags vacuous assertions — tests that pin the half that already worked — and possible doc drift.
- **Simplify auditor** — dead code, naming, over-abstraction. Only flags things "clearly wrong, not just imperfect."
- **Harden auditor** — input validation, injection vectors, auth, race conditions. Exploitable issues, not theoretical risks.
- **Prompt-craft auditor** (conditional) — only for tasks modifying CC instruction files. Checks framing, tool names, prohibitions, thresholds.

**Audit triage** applies a refactor gate ("would a senior engineer say this is clearly wrong?"), routes by severity, checks budget (30%+ diff growth → tighten scope), and checks for drift against the original task. The loop exits on clean audit, low-only findings, or 3-round cap.

**Completeness checks** run at two levels: per-task (every step accounted for before audit) and end-of-execution (every plan task has a commit before Phase 6).

**Documentation checks** run at three levels: per-task (implementer scans doc files before reporting DONE), end-of-execution (doc drift scan agent against the full diff), and spec reviewer backstop (flags possible doc drift when implementer claims "no impact").

**Phase transition reminders** print after every exit gate — guiding you to the next phase, suggesting when to clear context, and recommending relevant skills (`/second-opinion`, `/prompt-craft`, `/scope-lock`). Mid-execution reminders fire every 3 tasks with progress and context check.

### Phase 6: Completion

Full test suite + linter verification, then four options: merge locally, push and create PR (max 3 CI fix attempts, auto-cleanup on failure), keep branch as-is, or discard (requires typing "discard" to confirm). Completion summary persists to `docs/retros/` — either incorporated into the retrospective or saved standalone if the user skips `/retrospective`. A decision log prompt asks the user to record any architectural decisions made during the feature to `memory/decisions/`. A **Memory Nudge** then extracts session learnings: codebase facts → project-local `docs/team-memory.md` (with archive rotation), cross-project patterns → `memory/patterns.md`, and a structured episode → Obsidian vault (pattern-rich for engram hybrid search retrieval in future Phase 2 sessions).

## Commands

Commands in `commands/` replace the old inline skill definitions. They can be invoked as standalone slash commands or used by the pipeline:

| Command | File | Purpose | Lines |
|---|---|---|---|
| `/build` | `commands/build.md` | Thin alias for the `/coding-team` pipeline (`SKILL.md` + `phases/`) | ~25 |
| `/verify` | `commands/verify.md` | Evidence-before-claims gate. Run the command, read the output, then claim the result. | ~55 |
| `/tdd` | `commands/tdd.md` | Red-green-refactor cycle with verification at each step. | ~31 |
| `/review-feedback` | `commands/review-feedback.md` | Technical evaluation of code review feedback. Push back when wrong. | ~90 |
| `/worktree` | `commands/worktree.md` | Isolated git worktree for feature work. | ~79 |
| `/parallel-fix` | `commands/parallel-fix.md` | Parallel agent dispatch for independent failures. | ~112 |
| `/second-opinion` | `commands/second-opinion.md` | Cross-model second opinion via OpenAI Codex CLI. | ~114 |
| `/scope-lock` | `commands/scope-lock.md` | Restrict edits to a directory during debugging. | ~43 |
| `/scope-unlock` | `commands/scope-unlock.md` | Remove scope-lock edit restriction. | ~20 |
| `/release` | `commands/release.md` | Automated release: sync base branch, test, push, create PR. | ~107 |
| `/retrospective` | `commands/retrospective.md` | Post-ship engineering retrospective. | ~87 |
| `/doc-sync` | `commands/doc-sync.md` | Post-ship documentation update — sync docs with shipped code. | ~64 |
| `/dep-audit` | `commands/dep-audit.md` | Dependency health, license, and upgrade audit. | ~108 |
| `/migration-guide` | `commands/migration-guide.md` | Breaking change upgrade guides. | ~121 |
| `/onboard` | `commands/onboard.md` | Guided codebase orientation. | ~102 |
| `/a11y` | `commands/a11y.md` | Accessibility audit — WCAG compliance, keyboard nav, ARIA. | ~107 |
| `/api-qa` | `commands/api-qa.md` | API contract testing — validation, error responses, breaking changes. | ~94 |
| `/incident` | `commands/incident.md` | Incident response — structured production incident coordination. | ~130 |

## Standalone skills

These are symlink targets in `skills/` that can be exposed as independent slash commands:

| Skill | Command | Purpose | Lines |
|---|---|---|---|
| Debug | `/debug` | Four-phase root cause investigation. Parallel hypothesis teams for complex bugs. | ~200 |
| Verify | `/verify` | Evidence-before-claims gate. | ~55 |
| TDD | `/tdd` | Red-green-refactor cycle with verification at each step. | ~31 |
| Review Feedback | `/review-feedback` | Technical evaluation of code review feedback. Push back when wrong. | ~91 |
| Worktree | `/worktree` | Isolated git worktree for feature work. | ~88 |
| Parallel Fix | `/parallel-fix` | Parallel agent dispatch for independent failures. | ~141 |
| Prompt Craft | `/prompt-craft` | Write, evaluate, and refine skills and agent prompts. Diagnose behavioral issues. | ~152 |
| Harness Engineer | `/harness-engineer` | Harness infrastructure design and audit: hooks, rules, settings, maturity. | ~118 |
| Second Opinion | `/second-opinion` | Cross-model second opinion via OpenAI Codex CLI. | ~115 |
| Scope Lock | `/scope-lock` | Restrict edits to a directory during debugging. | ~48 |
| Scope Unlock | `/scope-unlock` | Remove scope-lock edit restriction. | ~26 |
| Release | `/release` | Automated release: sync base branch, test, push, create PR. CI retry cap + orphan cleanup. | ~121 |
| Retrospective | `/retrospective` | Post-ship engineering retrospective. Saves to `docs/retros/`. | ~93 |
| Doc Sync | `/doc-sync` | Post-ship documentation update — sync docs with shipped code. | ~70 |
| Doc Write | `/doc-write` | Write docs from scratch or improve existing. | ~189 |
| Dep Audit | `/dep-audit` | Dependency health, license, and upgrade audit. | ~108 |
| Migration Guide | `/migration-guide` | Breaking change upgrade guides. | ~127 |
| Onboard | `/onboard` | Guided codebase orientation. | ~101 |
| A11y | `/a11y` | Accessibility audit — WCAG compliance, keyboard nav, ARIA. | ~106 |
| API QA | `/api-qa` | API contract testing — validation, error responses, breaking changes. | ~93 |
| Incident | `/incident` | Incident response — structured production incident coordination. | ~129 |

## Internalized protocols

### TDD

All implementation follows test-driven development: RED (write failing test) → verify RED → GREEN (minimal code to pass) → verify GREEN → REFACTOR → repeat. The verified-RED output is captured verbatim and carried in the implementer's report, so the cycle is checkable by a reviewer rather than self-attested. If code is written before a test, delete it and start over.

### Verification

Evidence-before-claims at every phase transition: identify the command, run it fresh, read full output, verify it confirms the claim, only then make the claim. No "should pass." No trusting agent reports without independent verification.

### Debugging

Four-phase root cause investigation: investigate (read errors, reproduce, trace data flow), analyze (match against known patterns), hypothesize (single theory for simple bugs, parallel teams for complex), implement (failing test, single fix, verify). No fixes without root cause investigation. 3-strike escalation to user.

### Review reception

Technical evaluation, not performative agreement. Read, understand, verify against codebase, evaluate technically, then respond or push back with reasoning. No "Great point!" — just fix it or discuss technically.

## Guiding principles

- **Scrap, don't fix** — if a worker's output is thin or off-scope, respawn it rather than patching around it
- **Never mock what you can use for real** — only mock external systems genuinely unavailable in the test environment
- **Quality gates before handoff** — no agent passes work until tests pass and linting is clean
- **Focused agents produce correct agents** — one worker, one lens, one scope
- **No ambiguity in specs** — exact file paths, exact line ranges, complete code, exact commands
- **Evidence before claims** — no completion claims without fresh verification output
- **Right-size the coordination** — agent teams when agents need to talk, subagents when they don't
- **Dispatch first, self-execute second** — start long-running agent work before doing lightweight self-tasks

## Installation

Clone to your skills directory:

```bash
git clone git@github.com:cmillstead/coding-team.git ~/.claude/skills/coding-team
```

### Enable agent teams

Agent teams require an environment variable. Add to your shell profile:

```bash
# In ~/.zshrc or ~/.bashrc
export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1
```

Or add to `~/.claude/settings.json`:

```json
{
  "env": {
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"
  }
}
```

Without this, all coordination falls back to subagents. The skill detects availability automatically at session start.

### Deploy hooks, agents, and config

The deploy script syncs hooks, agents, rules, and config from the repo to `~/.claude/`:

```bash
cd ~/.claude/skills/coding-team
bash scripts/deploy.sh
```

This deploys hooks to `~/.claude/hooks/`, agents to `~/.claude/agents/`, rules to `~/.claude/rules/`, and config to `~/.claude/`. Always run deploy BEFORE updating `settings.json` hook references.

`deploy.sh` creates **relative symlinks** at the destination rather than copies — there is one physical file per artifact (the source in this repo), and the deployed path is just a link pointing back to it. This makes drift impossible. Run with `--dry-run` to preview what symlinks would be created without writing anything.

### Hook execution path

`~/.claude/settings.json` does not register the individual hook scripts directly. It registers **4 dispatchers**, each consolidating the per-event hook set into a single matcher="" entry that routes internally by tool name (or, for SessionStart, by subprocess):

| Dispatcher | Event | Routes to |
|---|---|---|
| `pretooluse-dispatcher.py` | PreToolUse | `paul-apply-agent-guard.py` (blocking — PAUL plan-review gate, Agent branch, runs first), `clean-tree-gate.py` (blocking — plan completion clean-tree guard, Edit\|Write branch, runs before write-guard), `write-guard.py` (blocking — instruction-file edit guard), `git-safety-guard.py` (blocking, Bash branch — no commit, merge, rebase or plain pull on main; no push to main from any branch; no broad or secret-file staging; a commit or push needs the latest test run and the latest lint run to have passed), `codesight-hooks.py` (prompt injection), `engram-pretool-inject.py` (non-blocking — injects graph knowledge for the touched file; Read branch, and last in the Edit\|Write branch) |
| `posttooluse-dispatcher.py` | PostToolUse | Bash: `lint-warning-enforcer.py`, `git-safety-guard.py` (records passing test/lint runs for the commit gate; prints nothing), `ci-watch-arm.py` (arms the post-push CI watcher). Edit\|Write: `codesight-hooks.py` (reindex). Skill: `coding-team-lifecycle.py`. `mcp__codesight__query`: `codesight-hooks.py` (usage logging) |
| `prompt-dispatcher.py` | UserPromptSubmit | `paul-apply-review-guard.py` (PAUL plan-review gate, `/paul:apply` prompts, runs first), then the prompt-time hook set (including `ci-watch-inject.py`, which surfaces post-push CI-failure markers), run in-process via `runpy` (not subprocessed) |
| `session-start-dispatcher.py` | SessionStart | `hook-health-check.py` (structural checks only — runs each hook with empty input and reports crashes, syntax errors, timeouts and dangling symlinks), `engram-session-start.py` (non-blocking — engram briefing: active projects + open handoffs + recent decisions; clears the pre-tool dedup), `ci-orphan-detector.sh`, and other session-start checks, each run as its own subprocess in its own interpreter |

Blocking hooks (`write-guard.py`, `git-safety-guard.py`) have their stdout/exit code forwarded verbatim by the dispatcher — no rewriting or re-serialization, so the block decision reaches Claude Code byte-identical to running the handler directly.

Shared utilities live in `hooks/_lib/`: `event.py`, `git.py`, `output.py`, and `state.py` are used across multiple hooks; `graduated_checks.py` is called from `write-guard.py`, and `c5_detect.py` (C5-tier risk signal detection) backs `graduated_checks.py`; `active_plan.py` (active plan file resolution) is used by `write-guard.py`, `clean-tree-gate.py` and `coding-team-lifecycle.py`.

A hook that gives the model a non-blocking note must print it with `_lib.output.context` (`hookSpecificOutput.additionalContext`); a top-level `{"decision":"allow","reason":...}` is not delivered to the model. To re-run the contract probe that established this: `bash scripts/hook-contract-probe/run.sh <scratch-dir>` (a path that does not exist yet, outside this repo and outside `~/.claude`).

After editing any file under `hooks/`, run the live probe: `bash scripts/probe-live-hooks.sh`. Its last line must be `probe-live-hooks: PASS`.

### Post-push CI watcher (ci-watch)

After a `git push`, `gh pr create`, or `gh pr merge`, `ci-watch-arm.py` — using LOCAL git only,
so it returns in well under 100ms and never stalls the turn — resolves the commit SHA(s) pushed
(every refspec source, `--all`/`--tags`/`--mirror`/`--repo=`), the current HEAD (`gh pr create`),
or, for a `gh pr merge`, just the PR selector + repo, plus the repo the runs live in (the pushed
remote, or `gh -R`), and fire-and-forgets a detached `ci-watcher.py`. Every `gh` (network) call —
including resolving the PR merge-commit SHA — happens in that detached watcher, never in arm.

**Bounded contract.** Within a ~20-minute window the watcher watches the Actions runs it can see
for those SHAs and alerts on GitHub's **run conclusion** (no workflow-YAML parsing). It never
suppresses or mislabels a failure it observes and never reports a false green. It is NOT a
completeness oracle: runs that first appear, re-run, or chain AFTER the window are unseen — and
never falsely reported green. Ambiguous push/merge forms fall back to a safe-broad watch (current
HEAD + active in-window runs for the repo) rather than watching nothing or the wrong SHA.

Alerting conclusions: everything except `success`, `neutral`, `skipped` — i.e. `failure`,
`timed_out`, `startup_failure`, `action_required`, `cancelled`, `stale`, and any unknown value.
**`cancelled`/`stale` alert on purpose:** a cancelled run can still contain a failed job, so
never-miss on an observed run beats the rare over-alert on a superseded push. Markers are written
atomically (with a temp-dir fallback if the primary is unwritable) and surfaced into Claude's next
turn, then consumed; a corrupt/bad-schema marker becomes a non-consuming warning.

Fail-safe limitations (unseen, never false-green): late/chained/after-window re-runs (GitHub allows
re-runs for up to 30 days); merge-queue runs; `gh pr merge --auto`; `push.default=matching` bare
push; per-step continue-on-error beyond the run conclusion.

Disable entirely with `CT_CI_WATCH_DISABLE=1`.

### Full pipeline only

If you only want the `/coding-team` orchestrated pipeline, you're done after deploy.

### Standalone skills (recommended)

Expose individual protocols as standalone slash commands:

```bash
# All standalone skills
for skill in debug verify review-feedback worktree parallel-fix tdd prompt-craft harness-engineer second-opinion scope-lock scope-unlock release retrospective doc-sync doc-write dep-audit migration-guide onboard a11y api-qa incident; do
  ln -s ~/.claude/skills/coding-team/skills/$skill ~/.claude/skills/$skill
done
```

Or pick just the ones you want:

```bash
# Just debugging and verification
ln -s ~/.claude/skills/coding-team/skills/debug ~/.claude/skills/debug
ln -s ~/.claude/skills/coding-team/skills/verify ~/.claude/skills/verify
```

## External prerequisites

coding-team references some files and tools it does not itself provide. These must be populated or installed separately:

- **`~/.claude/rules-on-demand/`** — houses rules that are broader than this repo's 1 always-loaded rule (`hook-bypass.md`). Populated separately per decision D188. Expected members include precomputation guidance for orchestrators, chunk-taxonomy-work patterns for large analysis tasks, skill & CC instruction file rules, vault-path-resolution rules, and multi-pass-audit patterns.
- **`engram` CLI** — used by `ct-harness-engineer` (and referenced in project CLAUDE.md workflows) for structured knowledge search, node/edge queries, and cross-session memory. Install and configure separately; coding-team does not vendor it.

## Usage

```
/coding-team

Add caching to the API response layer with TTL-based invalidation
```

Or invoke the build command directly:

```
/build Add caching to the API response layer with TTL-based invalidation
```

For simple tasks (typo, rename, single-file fix), the skill skips to Phase 5 with a single task.

## File structure

```
SKILL.md                          # pipeline router + phase contracts (~200 lines)
README.md                         # this file
commands/                         # slash commands (22 files — thin stubs that read the matching skills/*/SKILL.md, invokable independently)
  build.md                        #   /build — thin alias for the /coding-team pipeline (~25 lines)
  verify.md                       #   /verify — evidence-before-claims
  tdd.md                          #   /tdd — red-green-refactor cycle
  review-feedback.md              #   /review-feedback — code review handling
  worktree.md                     #   /worktree — git worktree setup/cleanup
  parallel-fix.md                 #   /parallel-fix — parallel agent dispatch
  second-opinion.md               #   /second-opinion — cross-model review
  scope-lock.md                   #   /scope-lock — restrict edit directory
  scope-unlock.md                 #   /scope-unlock — remove edit restriction
  release.md                      #   /release — automated release workflow
  retrospective.md                #   /retrospective — post-ship retro
  doc-sync.md                     #   /doc-sync — post-ship doc update
  doc-write.md                    #   /doc-write — write docs from scratch or improve existing
  dep-audit.md                    #   /dep-audit — dependency audit
  migration-guide.md              #   /migration-guide — upgrade guides
  onboard.md                      #   /onboard — codebase orientation
  a11y.md                         #   /a11y — accessibility audit
  api-qa.md                       #   /api-qa — API contract testing
  incident.md                     #   /incident — incident response
  debug.md                        #   /debug — root cause investigation
  harness-engineer.md             #   /harness-engineer — harness infrastructure design & audit
  prompt-craft.md                 #   /prompt-craft — skill & prompt engineering
phases/                           # canonical pipeline phase files (21 files, loaded on demand)
  session-resume.md               #   continuation detection + plan discovery
  dialogue.md                     #   Phase 1 — clarify, propose, approve
  design-team.md                  #   Phase 2 — specialist workers + synthesis
  design-team-context-retrieval.md  # context retrieval for design team
  design-team-lifecycle.md        #   agent teams lifecycle details
  spec-review.md                  #   Phase 3 — write and validate design spec
  planning.md                     #   Phase 4 — detailed TDD implementation plan
  plan-format.md                  #   plan document template + task structure
  planning-next-steps.md          #   risk signals + second-opinion gate
  execution.md                    #   Phase 5 — task teams + audit loops
  execution-reminders.md          #   mid-execution progress reminders
  audit-loop.md                   #   audit team dispatch + triage
  doc-drift-scan.md               #   documentation drift scan
  post-execution-review.md        #   risk signals + Codex review
  ci-fix-protocol.md              #   CI failure classification + retry protocol
  completion.md                   #   Phase 6 — verify, merge/PR, learning loop
  memory-nudge.md                 #   session learning extraction
  reference-files.md              #   index of all reference files
  task-weight.md                  #   task weight classification + gate matrix
  named-rationalizations.md       #   catalog of known rationalization patterns to reject
  agent-standards.md              #   UI/UX standards for dispatched agents
cookbook/                         # historical / narrative material (2 files, not part of the live pipeline)
  case-studies.md                 #   worked examples and retrospective case studies
  context-inheritance-matrix.md   #   point-in-time verification artifact — historical content, not maintained
hooks/                            # Claude Code hooks, deployed to ~/.claude/hooks/
  pretooluse-dispatcher.py        #   PreToolUse dispatcher — routes to paul-apply-agent-guard, clean-tree-gate, write-guard, git-safety-guard, codesight-hooks, engram-pretool-inject
  posttooluse-dispatcher.py       #   PostToolUse dispatcher — routes to lint-warning-enforcer, git-safety-guard, ci-watch-arm (Bash), codesight-hooks (Edit|Write), coding-team-lifecycle (Skill)
  prompt-dispatcher.py            #   UserPromptSubmit dispatcher — routes to paul-apply-review-guard, then runs the prompt-time hook set in-process via runpy
  session-start-dispatcher.py     #   SessionStart dispatcher — runs hook-health-check, engram-session-start, ci-orphan-detector.sh, and related checks as subprocesses
  clean-tree-gate.py              #   PreToolUse(Edit|Write) — snapshots pre-run dirt at plan arming (planned→in-progress) and blocks flipping a plan to status: complete only on work created SINCE (baseline subtraction; pre-existing junk grandfathered)
  codesight-hooks.py              #   codesight indexing integration
  coding-team-lifecycle.py        #   PostToolUse(Skill) — second-opinion checkbox gate, read from plan frontmatter
  engram-pretool-inject.py        #   PreToolUse(Read|Edit|Write) — non-blocking; injects graph knowledge for the touched file, fail-open, once per file per session
  engram-session-start.py         #   SessionStart — non-blocking engram briefing (active projects, open handoffs, recent decisions); clears the pre-tool dedup
  git-safety-guard.py             #   PreToolUse(Bash) — blocks commit/merge/rebase/plain pull on main, a push to main from any branch, broad or secret-file staging, and a commit/push without a passed latest test run and lint run; PostToolUse(Bash) — records passing test/lint runs
  hook-health-check.py            #   SessionStart — structural checks only: runs each hook with empty input, reports crashes, syntax errors, timeouts, dangling symlinks
  lint-warning-enforcer.py        #   treats lint warnings as errors
  paul-apply-agent-guard.py       #   Path B fence — blocks an Agent dispatch that executes a PAUL plan lacking a fresh Codex PASS
  paul-apply-review-guard.py      #   Path A fence — blocks /paul:apply when no fresh Codex PASS exists
  write-guard.py                  #   blocks orchestrator edits to instruction files during Phase 5
  ci-orphan-detector.sh           #   SessionStart — flags open PRs with failing CI, stale local branches, and checkouts parked on merged branches
  ci-watch-arm.py                 #   PostToolUse(Bash) — after a push/PR-create/PR-merge, arms a detached CI watcher
  ci-watcher.py                   #   detached bounded watcher (spawned by ci-watch-arm.py) — alerts on GitHub's run conclusion
  ci-watch-inject.py              #   UserPromptSubmit — surfaces post-push CI-failure markers into the next turn
  _lib/                           #   shared hook utilities
    __init__.py
    event.py                      #     event parsing
    git.py                        #     git operations
    graduated_checks.py           #     registry of graduated Codex-learning checks
    output.py                     #     output formatting
    state.py                      #     session state management
    c5_detect.py                  #     C5-tier risk signal detection
    active_plan.py                #     active plan file resolution
    paul_review.py                #     PAUL plan-review PASS validation (shared by both fences)
    paul_review_check.py          #     PAUL plan-review status check helper
    paul_review_record.py         #     PAUL plan-review PASS artifact recorder
  tests/                          #   hook test suite (pytest)
scripts/                          # deployment and infrastructure scripts
  deploy.sh                       #   sync hooks, agents, rules, config from repo to ~/.claude/
  statusline-command.sh           #   Claude Code status line formatting
  probe-live-hooks.sh             #   runs the deployed hooks against sample events; run after every hook edit
  check-indexes.py                #   checks that agents, reference-file tables and skills indexes are consistent and no file names a dead artifact (run in CI)
  check-model-tiers.py            #   checks that no agents/*.md or phases/*.md file hardcodes an agent model tier
  hook-contract-probe/            #   checks which hook output shapes Claude Code delivers to the model
agents/                           # native agent definitions (deployed to ~/.claude/agents/)
  ct-implementer.md               #   implementer agent template
  ct-spec-reviewer.md             #   spec compliance + TDD verification (read-only)
  ct-simplify-auditor.md          #   simplify auditor — clarity/complexity (read-only)
  ct-harden-auditor.md            #   harden auditor — security/resilience (read-only)
  ct-qa-reviewer.md               #   QA reviewer — cross-task quality
  ct-prompt-craft-auditor.md      #   prompt-craft auditor — CC instruction quality (read-only)
  ct-harness-engineer.md          #   harness engineer — hooks, rules, maturity (report-only; Bash for inspection)
  ct-spec-doc-reviewer.md         #   design doc reviewer
  ct-plan-doc-reviewer.md         #   plan doc reviewer
  reference/                      #   on-demand agent reference files
    harness-engineer-reference.md #     on-demand reference for harness engineer
    implementer-reference.md      #     on-demand reference for implementer
config/                           # global instruction files (deployed to ~/.claude/)
  CLAUDE.md                       #   global CLAUDE.md — role, boundaries, workflow prefs
  golden-principles.md            #   16 tiebreaker principles for ambiguous decisions
  code-style.md                   #   language-specific style rules (Python, TS, JS, HTML, SCSS, Rust)
rules/                            # ALWAYS-LOADED rules (deployed to ~/.claude/rules/ — every session, every subagent)
  hook-bypass.md                  #   hook bypass prevention
reference/                        # on-demand includes (deployed to ~/.claude/reference/ — loaded only when a prompt says `Read`)
  finding-integrity.md            #   Finding Integrity + BLOCKED protocol
  codesight-fallback.md           #   codesight MCP retry-once-then-degrade
  mcp-resilience.md               #   MCP retry limits and graceful degradation
  test-files.md                   #   test file rules — real implementations, no mocks
  dark-features.md                #   dark feature detection — verify reachability
  engram-cli.md                   #   Engram knowledge-graph CLI reference
  obsidian-vault.md               #   Obsidian vault structure and /save convention
  skill-suggestions.md            #   proactive skill-suggestion trigger table
memory/                           # behavioral feedback, persists across sessions and grows over time
  MEMORY.md                       #   index — points to consolidated file
  consolidated-feedback.md        #   distilled rules from all feedback (loaded by default)
  active-rules.md                 #   currently active behavioral rules
  feedback-*.md                   #   individual feedback entries (history, not loaded)
  project-*.md                    #   project session notes
  reference-*.md                  #   reference documentation
skills/                           # standalone skills (symlink targets for independent use)
  debug/SKILL.md                  #   /debug — root cause investigation
  verify/SKILL.md                 #   /verify — evidence-before-claims gates
  review-feedback/SKILL.md        #   /review-feedback — handling review feedback
  worktree/SKILL.md               #   /worktree — git worktree setup/cleanup
  parallel-fix/SKILL.md           #   /parallel-fix — parallel agent dispatch
  tdd/SKILL.md                    #   /tdd — test-driven development cycle
  prompt-craft/SKILL.md           #   /prompt-craft — skill & prompt engineering
  harness-engineer/SKILL.md       #   /harness-engineer — harness infrastructure design & audit
  second-opinion/SKILL.md         #   /second-opinion — cross-model second opinion
  scope-lock/SKILL.md             #   /scope-lock — restrict edits to a directory
  scope-unlock/SKILL.md           #   /scope-unlock — remove edit restriction
  release/SKILL.md                #   /release — automated release workflow
  retrospective/SKILL.md          #   /retrospective — engineering retrospective
  doc-sync/SKILL.md               #   /doc-sync — post-ship documentation update
  doc-write/SKILL.md              #   /doc-write — write docs from scratch or improve existing
  dep-audit/SKILL.md              #   /dep-audit — dependency health, license, and upgrade audit
  migration-guide/SKILL.md        #   /migration-guide — breaking change upgrade guides
  onboard/SKILL.md                #   /onboard — guided codebase orientation
  a11y/SKILL.md                   #   accessibility audit — WCAG compliance, keyboard nav, ARIA
  api-qa/SKILL.md                 #   API contract testing — validation, error responses, breaking changes
  incident/SKILL.md               #   incident response — structured production incident coordination
```

## Output files

The skill writes artifacts during execution and at completion:

- `docs/plans/YYYY-MM-DD-<feature>-design.md` — design doc (after Phase 3 approval)
- `docs/plans/YYYY-MM-DD-<feature>.md` — implementation plan (after Phase 4)
- `docs/retros/YYYY-MM-DD-<feature>.md` — retrospective + completion summary (after Phase 6, via `/retrospective`)
- `docs/debug/YYYY-MM-DD-<symptom>.md` — debug reports with architectural notes (via `/debug`)
- `docs/project-evals.md` — accumulated eval criteria fed back to future planning workers (grows over time)

## Troubleshooting: Claude won't use coding-team

If the main agent writes code directly instead of delegating to `/coding-team`, the CLAUDE.md identity framing may have competing signals. The agent's role is 'engineering manager' — any language that implies it should write code conflicts with this identity.

Use `/prompt-craft diagnose` to find the conflict:

1. **Describe the symptom** — "the agent uses Edit directly instead of invoking /coding-team"
2. **prompt-craft traces the instruction** — finds the delegation rule and checks for competing signals
3. **It checks framing** — is the delegation rule the default path, or is it framed as an exception?
4. **It finds contradictions** — other lines in CLAUDE.md that assume the agent writes code

**Common culprits in CLAUDE.md:**

| Competing signal | Why it overrides delegation | Fix |
|---|---|---|
| "Write tests alongside new code" | Implies the agent writes tests | "Ensure tests exist (coding-team handles this)" |
| "Read code-style.md when writing Python" | Implies the agent writes Python | "Pass code-style.md to coding-team agents" |
| Escape hatch language ("skip", "simple", "trivial") | Agent reclassifies everything as "simple" | Quantify thresholds: "single-file under 20 lines" not "simple" |
| Identity statement not first section | Gets outweighed by surrounding code-writing context | Identity framing must be the first thing the agent reads |

**Key insight:** A single "don't write code" rule loses to five other lines that implicitly assume you DO write code. Every line in CLAUDE.md must be consistent with the delegation model. `/prompt-craft diagnose` finds these inconsistencies.

## Credits

Incorporates ideas from:
- [superpowers](https://github.com/anthropics/claude-plugins-official) — TDD, verification gates, systematic debugging, worktrees, code review, plan execution
- [gstack](https://github.com/garrytan/gstack) — investigate, review, ship, and design review workflows
- [pskoett/agent-teams-simplify-and-harden](https://github.com/pskoett/pskoett-ai-skills) — split audit, refactor gate, drift check, learning loop
- [wshobson/team-composition-patterns](https://github.com/wshobson/agents) — team sizing heuristics, parallel debug teams
- [alinaqi/claude-bootstrap](https://github.com/alinaqi/claude-bootstrap) — independent TDD verification

## License

MIT
