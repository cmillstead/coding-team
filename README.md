# coding-team

Self-contained agent team skill for [Claude Code](https://claude.com/claude-code). Design, plan, execute, verify, and ship code — end to end.

## What it does

`/coding-team` takes a code task from the first question to a finished branch. The main session leads; agents design, plan, build and review:

1. **Dialogue** — clarify the request and agree on an approach
2. **Design team** — specialists look at the approach from several sides and turn it into one design
3. **Spec review** — the design is written up as a spec and reviewed once
4. **Planning** — an implementation plan whose tasks can be built test first
5. **Execution** — one implementer per task and one fresh review per task, then a full test run, one QA review of the whole diff, and a review by a different model (Codex)
6. **Completion** — merge, pull request, keep or discard, and a record of what was learned

How much of this runs depends on the size and the risk of the change (see [Tiers](#tiers)).

`SKILL.md` is the pipeline: it routes the request, and says for each phase what goes in, what comes out and when it is done. How a phase works is in its own file in `phases/`, which is read only when that phase begins. `/build` is an alias for `/coding-team`. Most parts, such as `/debug` and `/release`, also work on their own (see [Commands and skills](#commands-and-skills)).

A `SKILL.md` may have at most 500 lines; `hooks/write-guard.py` blocks a longer one.

## How it works

### Tiers

Every task gets a tier: Trivial, Small, Medium or Large. It is the higher of two values, size and risk. A one-line change to auth, a migration, a public API, a dependency or an instruction file is Medium at least. The tier decides which gates run, and it is worked out again on the finished diff, where it can only go up. `phases/task-weight.md` has the definitions and the table of gates.

### Session routing

Work that has already begun is resumed from what is in the repo: the plan, the branch, the commits. A handoff or a summary only says where to look. A review without proof that it ran is run again. After more than 24 hours you also see what landed on main in the meantime, and your pull requests with failing CI (`phases/session-resume.md`).

A request that fits a more specific row below goes by that row, also when work on the feature has begun.

| You have... | Entry point |
|---|---|
| A change to CC instruction files, without a complete spec | Phase 2, with a Prompt/Skill Specialist |
| A change to CC instruction files, with a complete spec | Phase 4; the implementer follows `skills/prompt-craft/language-rules.md` |
| Claude Code behaving wrongly ("CC keeps doing X", "CC ignores my instructions") | `/prompt-craft diagnose` |
| A vague idea or a new feature request | Phase 1 |
| A design or spec that needs a plan | Phase 4 |
| A plan file that is ready to build | Phase 5, once the plan has had the reviews its tier asks for |
| A bug report or a failing test | `/debug` |
| A pull request with review feedback | `/review-feedback` |
| Several independent failures | `/parallel-fix` |
| A simple, clearly specified code change, with `claude-local` installed and no plan in progress | The local route: a local model makes the edit instead of an implementer. `phases/task-weight.md` says which checks follow |
| A fully specified change to one file, 20 lines or fewer, no risk signal | Phase 4 the short way: a plan with one task, without a planning worker or a plan review, then Phase 5 |
| The same small change with a risk signal | Phase 4, with the gates of its tier (Medium at least) |
| The wish to be asked only once ("autoplan", "make the decisions") | Phases 1 to 4 in one go, with one approval before Phase 5 |

You approve the approach in Phase 1 and the design in Phase 2. After that nothing waits for your approval until the choice in Phase 6. You are still asked when something needs your decision, such as a finding that stays open.

### Phase 1: Dialogue

Reads the project context and asks what is unclear, one question at a time. Then it proposes 2 or 3 approaches with their trade-offs: one is the smallest that works, one the best architecture in the long run. No design work begins until you approve one. Trivial and Small tasks skip this phase when the request already settles everything. Details: `phases/dialogue.md`.

### Phase 2: Design team

Runs at Medium and Large. A Team Leader picks specialists to fit the task, from 2 for a small change up to 9 for one that touches the whole system: architect, senior coder, tester, security, UX/UI, DevOps, data, performance, technical writer, prompt/skill. Each analyzes the approach from its own side. The Team Leader then sends each one the findings of the others for a cross-review, and writes the design doc. Lessons from earlier sessions go in as advice: the project's `docs/team-memory.md`, and similar past work found through engram. Details, with the roles and team sizes: `phases/design-team.md`.

### Phase 3: Spec review

Runs at Medium and Large. The approved design is saved as a spec and gets one review and one fix. What is still open goes to you. The design was already approved, so there is no second approval. When the architecture is new (a service, data flow, external integration or database schema), Codex, if it is installed, is asked for its view before the plan exists. Details: `phases/spec-review.md`.

### Phase 4: Planning

A planning worker first questions the scope: what exists already, and what is the smallest set of changes that reaches the goal? The plan then says what has to be true when the work is done and how to check it. Each task has its files, behaviour, interfaces and acceptance commands. It contains finished code only where the exact text is the requirement, because the implementer writes the code. When the plan answers a list of findings, every finding has a row: fix, deferred or false positive.

The plan gets one review and one fix. At Medium and Large, Codex reviews it too. Details: `phases/planning.md` and `phases/plan-format.md`.

### Phase 5: Execution

The main session is the **orchestrator**. It sends out agents, runs the full test suite itself, and decides what happens to findings. It may make a small correction to source code itself while a task is being worked on, or while a task or the final QA review is being settled, up to 20 lines in one file. Every task of the plan, anything larger, and every instruction file or hook goes to an implementer.

The test suite has to be green before the first task. Failures that were there before are fixed first; only you can defer one.

For each task:

1. **Build.** One implementer writes the code test first and commits it. For each new or changed test, its report quotes the failing output from before the fix, or says why there is none.
2. **Review.** One fresh reviewer checks the spec, whether the tests can fail, and safety. It runs the code in a scratch copy and edits nothing.
3. **Triage.** A real defect is fixed now, hardening and older problems go to the tracker, and a nit is dropped.
4. **Fix once, look once.** One implementer fixes what was accepted, and a fresh reviewer looks at that fix. No further round opens.

After the last task, in this order:

1. The full test suite and the linter pass on the finished branch.
2. One QA review of the whole diff: do the tasks fit together, can every new feature be reached, is the documentation still true? Trivial skips it.
3. Codex reviews the whole diff, in at most 2 rounds. Trivial skips it. If Codex is not installed, you are told that this gate did not run.

Details: `phases/execution.md`, `phases/audit-loop.md` and `phases/post-execution-review.md`.

### Phase 6: Completion

Four options: merge locally (not into main or master), push and create a pull request, keep the branch, or discard it (you type "discard" to confirm). After a push, CI is watched and a code failure gets at most 3 fix attempts; then you decide what happens to the pull request. If the session ends while CI is red and you have not chosen to leave the pull request open, it is closed; its commits are pushed first. A pull request is merged only when you say so.

Above Trivial, a completion summary, the decisions you name and the lessons of the session are saved (see [Output files](#output-files)). Details: `phases/completion.md` and `phases/ci-fix-protocol.md`.

### Parallel work

Agents that work at the same time are plain subagents, started together with the Agent tool. They cannot see each other. When one agent's findings could change what another does, the orchestrator or the Team Leader passes them on with SendMessage. Two agents never edit the same files at the same time. "Several Agents at Once" in `SKILL.md` has the rules.

## Commands and skills

Each skill is in `skills/<name>/SKILL.md`. `commands/<name>.md` is a thin stub that reads it; `commands/build.md` reads the main `SKILL.md`.

| Command | Purpose |
|---|---|
| `/coding-team`, `/build` | The whole pipeline |
| `/a11y` | Accessibility audit of source code: WCAG, keyboard navigation, ARIA |
| `/api-qa` | API contract testing: validation, error responses, security, performance |
| `/debug` | Root cause investigation in four phases. No fix before the cause is known; competing explanations are checked in parallel |
| `/dep-audit` | Dependency health, licenses and upgrade paths |
| `/doc-sync` | After shipping: bring the docs in line with the code |
| `/doc-write` | Write docs from scratch, or improve existing ones |
| `/harness-engineer` | Design and audit of hooks, rules and settings |
| `/incident` | Coordination of a production incident, and post-mortems |
| `/migration-guide` | Upgrade guides for breaking changes |
| `/onboard` | Guided tour of an unfamiliar codebase |
| `/parallel-fix` | One agent for each of 3 or more independent failures |
| `/prompt-craft` | Write, audit and diagnose skills, CLAUDE.md and agent prompts |
| `/release` | Ship a finished branch: sync with the base branch, test, second-opinion gate (also without a plan; Trivial changes are skipped), pull request, CI. Merges only when you say so |
| `/retrospective` | Look back at how a feature was built. Saves to `docs/retros/` |
| `/review-feedback` | Check review feedback against the code, then fix it or push back with reasons |
| `/scope-lock`, `/scope-unlock` | Keep edits to one directory while debugging, and end that. An instruction to Claude, not a technical block |
| `/second-opinion` | Review, challenge or open question to a different model, through the OpenAI Codex CLI |
| `/tdd` | Red, green, refactor, with a check at each step |
| `/verify` | Evidence before claims: run the command, read the output, then claim the result |
| `/worktree` | Isolated git worktree for feature work |

## Guiding principles

They hold in every phase. "Rules for Every Phase" in `SKILL.md` has them in full.

- **A request to fix covers everything in scope.** Every finding gets an outcome: fixed, deferred or false positive. Only you defer one.
- **A failing test is fixed,** however old it is, unless you defer it.
- **A hook that blocks is obeyed.** One that errors is reported, and the work stops.
- **Claims need evidence.** "It passes" is said only after the command was run and its output read.
- **Replace weak output, do not patch it.** A new agent gets a tighter prompt. One agent has one task and one scope.
- **The same failed approach is tried at most 3 times.** Then it goes to you.
- **Dispatch first.** Agents start before the lead does its own light work.
- **Tests use real implementations.** `reference/test-files.md` names the few cases where a mock is allowed.
- **A plan leaves nothing to guess:** behaviour, interfaces, exact files and acceptance commands.

## Installation

Clone to your skills directory:

```bash
git clone git@github.com:cmillstead/coding-team.git ~/.claude/skills/coding-team
```

### Deploy hooks, agents, and config

The deploy script links hooks, agents, rules, reference files and config from the repo into `~/.claude/`:

```bash
cd ~/.claude/skills/coding-team
bash scripts/deploy.sh
```

This deploys hooks to `~/.claude/hooks/`, agents to `~/.claude/agents/`, rules to `~/.claude/rules/`, reference files to `~/.claude/reference/`, and config and the status line script to `~/.claude/`. Always run deploy BEFORE updating `settings.json` hook references. It does not link `skills/` and `commands/`; see [Standalone skills](#standalone-skills-recommended).

`deploy.sh` creates **relative symlinks** at the destination rather than copies — there is one physical file per artifact (the source in this repo), and the deployed path is just a link pointing back to it. This makes drift impossible. Run with `--dry-run` to preview what symlinks would be created without writing anything.

### Hook execution path

**Deploy does not register the hooks. Until you add them, no guard runs.** Do not rely on its warnings: it gives them only if `settings.json` already exists, and never for `prompt-dispatcher.py`. After the deploy, merge this into `~/.claude/settings.json`:

```json
{
  "hooks": {
    "PreToolUse": [{ "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.claude/hooks/pretooluse-dispatcher.py" }] }],
    "PostToolUse": [{ "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.claude/hooks/posttooluse-dispatcher.py" }] }],
    "UserPromptSubmit": [{ "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.claude/hooks/prompt-dispatcher.py" }] }],
    "SessionStart": [{ "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.claude/hooks/session-start-dispatcher.py" }] }]
  }
}
```

**Known limit:** `hooks/prompt-dispatcher.py` lists its hooks by absolute path, for one machine. Change `HOOK_PATHS` there to your own home directory. Otherwise CI failures found by ci-watch are not shown, and the `/paul:apply` prompt gate is off. Some hooks that the prompt and session-start dispatchers call are not part of this repo.

`settings.json` names only these **4 dispatchers**, not the individual hook scripts. Each consolidates the per-event hook set into a single matcher="" entry that routes internally by tool name (or, for SessionStart, by subprocess):

| Dispatcher | Event | Routes to |
|---|---|---|
| `pretooluse-dispatcher.py` | PreToolUse | Agent: `paul-apply-agent-guard.py` (blocking — PAUL plan-review gate, runs first), `codesight-hooks.py` (prompt injection). Edit\|Write: `clean-tree-gate.py` (blocking — plan completion clean-tree guard, runs before write-guard), `write-guard.py` (blocking — instruction files the active plan does not list, deployed migrations, mocks in tests, a `SKILL.md` over 500 lines, PAUL phase order), `engram-pretool-inject.py` (runs last). Read: `engram-pretool-inject.py` (non-blocking — injects graph knowledge for the touched file). Bash: `git-safety-guard.py` (blocking — no commit, merge, rebase or plain pull on main; no push to main from any branch; no broad or secret-file staging; a commit or push needs the latest test run and the latest lint run to have passed, except a commit of documentation or submodule pointers only), then the external `rtk hook claude`, if `rtk` is installed |
| `posttooluse-dispatcher.py` | PostToolUse | Bash: `lint-warning-enforcer.py`, `git-safety-guard.py` (records passing test/lint runs for the commit gate; prints nothing), `ci-watch-arm.py` (arms the post-push CI watcher). Edit\|Write: `codesight-hooks.py` (reindex). Skill: `coding-team-lifecycle.py`. `mcp__codesight__query`: `codesight-hooks.py` (usage logging) |
| `prompt-dispatcher.py` | UserPromptSubmit | `paul-apply-review-guard.py` (PAUL plan-review gate, `/paul:apply` prompts, runs first), then the prompt-time hook set (including `ci-watch-inject.py`, which surfaces post-push CI-failure markers), run in-process via `runpy` (not subprocessed) |
| `session-start-dispatcher.py` | SessionStart | `hook-health-check.py` (runs each hook with empty input and reports crashes, syntax errors, timeouts and dangling symlinks; also checks MCP binaries, skill symlinks, the length of instruction files and the size of what every session loads), `engram-session-start.py` (non-blocking — engram briefing: active projects + open handoffs + recent decisions; clears the pre-tool dedup), `ci-orphan-detector.sh`, and other session-start checks, each run as its own subprocess in its own interpreter |

The PreToolUse dispatcher forwards the stdout and exit code of a blocking hook verbatim — no rewriting or re-serialization, so the block decision reaches Claude Code byte-identical to running the handler directly.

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

The pipeline also uses some of the standalone skills: `/second-opinion` for the Codex gates, and the ones its routing table names. So link at least these:

```bash
for skill in second-opinion debug review-feedback parallel-fix prompt-craft release; do
  ln -sfn ~/.claude/skills/coding-team/skills/$skill ~/.claude/skills/$skill
done
```

For the `/build` alias, link its command file:

```bash
mkdir -p ~/.claude/commands
ln -sfn ~/.claude/skills/coding-team/commands/build.md ~/.claude/commands/build.md
```

### Standalone skills (recommended)

Expose individual protocols as standalone slash commands:

```bash
# All standalone skills
for skill in debug verify review-feedback worktree parallel-fix tdd prompt-craft harness-engineer second-opinion scope-lock scope-unlock release retrospective doc-sync doc-write dep-audit migration-guide onboard a11y api-qa incident; do
  ln -sfn ~/.claude/skills/coding-team/skills/$skill ~/.claude/skills/$skill
done
```

Or pick just the ones you want:

```bash
# Just debugging and verification
ln -sfn ~/.claude/skills/coding-team/skills/debug ~/.claude/skills/debug
ln -sfn ~/.claude/skills/coding-team/skills/verify ~/.claude/skills/verify
```

## External prerequisites

coding-team references some files and tools it does not itself provide. These must be populated or installed separately:

- **`~/.claude/rules-on-demand/`** — houses rules that are broader than this repo's always-loaded rule (`rules/hook-bypass.md`). Expected members include precomputation guidance for orchestrators, chunk-taxonomy-work patterns for large analysis tasks, skill & CC instruction file rules, vault-path-resolution rules, multi-pass-audit patterns, migration-file rules and hook naming rules.
- **`engram` CLI** — structured knowledge search and cross-session memory. Used by the design team's context retrieval, `/debug`, `ct-harness-engineer` and two hooks. Without it their results are left out.
- **Codex CLI** — used by `/second-opinion` and the Codex gates (`npm install -g @openai/codex`). Without it those gates are skipped and you are told so (the early look in Phase 3 is skipped without a word).
- **codesight-mcp** — code search and call graphs for the agents. Without it they fall back to Grep and Read.
- **`gh` CLI** — pull requests and CI.
- **`claude-local`** (optional) — runs a local model that makes simple edits, for the local route. It also needs `~/.claude/skills/local/coding-team-route.md`, which says what counts as simple. If one of the two is missing, those changes go the normal way.

## Usage

```
/coding-team

Add caching to the API response layer with TTL-based invalidation
```

Or, if you linked it, invoke the build command directly:

```
/build Add caching to the API response layer with TTL-based invalidation
```

A typo, a rename or another small, fully specified change in one file goes by the local route if it can, and otherwise through the short way: a plan with one task, the build, and one review.

## File structure

Commands and skills are in the table [above](#commands-and-skills).

```
SKILL.md                          # the pipeline: routing and what each phase delivers
README.md                         # this file
commands/                         # slash commands: thin stubs for the skills, and /build
skills/                           # standalone skills, one directory each, some with reference files
phases/                           # pipeline phase files, loaded on demand
  session-resume.md               #   find the plan and the place to go on
  task-weight.md                  #   tiers and the gates that run at each
  dialogue.md                     #   Phase 1 — clarify, propose, approve
  design-team.md                  #   Phase 2 — specialists, cross-review, design doc
  design-team-context-retrieval.md  # team memory and past episodes for the design team
  spec-review.md                  #   Phase 3 — write the spec, one review
  planning.md                     #   Phase 4 — planning worker, one review of the plan
  planning-reference.md           #   code lookups for the planning worker
  plan-format.md                  #   plan template and its notes
  planning-next-steps.md          #   Codex review of the plan, hand-over to Phase 5
  execution.md                    #   Phase 5 — before, during and after the tasks
  audit-loop.md                   #   the review of a task: triage, one fix, one look at the fix
  post-execution-review.md        #   Codex review of the finished diff
  completion.md                   #   Phase 6 — options, records, closing the plan
  completion-reference.md         #   decision records
  ci-fix-protocol.md              #   sorting out a CI failure, limit on fix attempts
  memory-nudge.md                 #   saving what the session learned
  wiki-generation.md              #   wiki article for the vault
  reference-files.md              #   index of all reference files
  agent-standards.md              #   UI/UX standards for dispatched agents
cookbook/                         # background material, not read by the pipeline
  case-studies.md                 #   failure patterns from past work
  context-inheritance-matrix.md   #   which agent gets which shared file, and how
hooks/                            # Claude Code hooks, deployed to ~/.claude/hooks/
  pretooluse-dispatcher.py        #   PreToolUse dispatcher (routing: see "Hook execution path")
  posttooluse-dispatcher.py       #   PostToolUse dispatcher
  prompt-dispatcher.py            #   UserPromptSubmit dispatcher
  session-start-dispatcher.py     #   SessionStart dispatcher
  clean-tree-gate.py              #   PreToolUse(Edit|Write) — snapshots pre-run dirt at plan arming (planned→in-progress) and blocks flipping a plan to status: complete only on work created SINCE (baseline subtraction; pre-existing junk grandfathered)
  codesight-hooks.py              #   codesight indexing integration
  coding-team-lifecycle.py        #   PostToolUse(Skill) — second-opinion gate, read from the active plan's Completion Checklist
  engram-pretool-inject.py        #   PreToolUse(Read|Edit|Write) — non-blocking; injects graph knowledge for the touched file, fail-open, once per file per session
  engram-session-start.py         #   SessionStart — non-blocking engram briefing (active projects, open handoffs, recent decisions); clears the pre-tool dedup
  git-safety-guard.py             #   PreToolUse(Bash) — blocks commit/merge/rebase/plain pull on main, a push to main from any branch, broad or secret-file staging, and a commit/push without a passed latest test run and lint run; PostToolUse(Bash) — records passing test/lint runs
  hook-health-check.py            #   SessionStart — reports broken hooks, missing MCP binaries, dangling links, overlong instruction files
  lint-warning-enforcer.py        #   PostToolUse(Bash) — tells Claude to fix lint warnings; does not block
  paul-apply-agent-guard.py       #   Path B fence — blocks an Agent dispatch that executes a PAUL plan lacking a fresh Codex PASS
  paul-apply-review-guard.py      #   Path A fence — blocks /paul:apply when no fresh Codex PASS exists
  write-guard.py                  #   PreToolUse(Edit|Write) — blocks, for the main session and agents alike, instruction files that the active plan does not list; also deployed migrations, mocks in tests, overlong SKILL.md files and skipped PAUL phases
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
  deploy.sh                       #   link hooks, agents, rules, reference files and config into ~/.claude/
  statusline-command.sh           #   Claude Code status line formatting
  probe-live-hooks.sh             #   runs the deployed hooks against sample events; run after every hook edit
  check-indexes.py                #   checks that agents, phases, skills and the paths that instruction files name fit together, and that no file names a dead artifact (run in CI)
  check-model-tiers.py            #   checks that no agents/*.md or phases/*.md file hardcodes an agent model tier (run in CI)
  log-run.py                      #   checks the record of a pipeline run and adds it to ~/.claude/harness-metrics.jsonl
  hook-contract-probe/            #   checks which hook output shapes Claude Code delivers to the model
agents/                           # native agent definitions (deployed to ~/.claude/agents/); only the implementer has Edit and Write
  ct-implementer.md               #   builds one task: code, tests, commit
  ct-spec-reviewer.md             #   the one reviewer of a task, and of its fix (Bash, for a scratch copy)
  ct-qa-reviewer.md               #   the one review of the whole diff, documentation included (Bash, for a scratch copy)
  ct-spec-doc-reviewer.md         #   reviews the spec (no Bash, does not see CLAUDE.md)
  ct-plan-doc-reviewer.md         #   reviews the plan (no Bash, does not see CLAUDE.md)
  ct-harness-engineer.md          #   audits and designs hooks, rules and settings, for /harness-engineer (Bash, for inspection)
  ct-simplify-auditor.md          #   parked: no phase dispatches it (no Bash)
  ct-harden-auditor.md            #   parked: no phase dispatches it (Bash)
  ct-prompt-craft-auditor.md      #   parked: no phase dispatches it (no Bash)
  reference/                      #   on-demand agent reference files
    harness-engineer-reference.md #     on-demand reference for harness engineer
    implementer-reference.md      #     on-demand reference for implementer
config/                           # global instruction files (deployed to ~/.claude/)
  golden-principles.md            #   principles for ambiguous decisions
  code-style.md                   #   language-specific style rules (Python, TS, JS, HTML, SCSS, Rust)
  command-hygiene.md              #   how agents issue shell commands
rules/                            # ALWAYS-LOADED rules (deployed to ~/.claude/rules/ — every session, and every subagent except the two document reviewers)
  hook-bypass.md                  #   hook bypass prevention
  README.md                       #   what belongs here; not deployed
reference/                        # on-demand includes (deployed to ~/.claude/reference/ — loaded only when a prompt says `Read`)
  finding-integrity.md            #   Finding Integrity + BLOCKED protocol
  codesight-fallback.md           #   codesight MCP retry-once-then-degrade
  mcp-resilience.md               #   MCP retry limits and graceful degradation
  test-files.md                   #   test file rules — real implementations, no mocks
  dark-features.md                #   dark feature detection — verify reachability
  process-rules-enforcement-design.md  # the reasons behind the process rules, and the decision memo
  user-facing-translation.md      #   how to write results up for the user
  engram-cli.md                   #   Engram knowledge-graph CLI reference
  obsidian-vault.md               #   Obsidian vault structure and /save convention
  skill-suggestions.md            #   proactive skill-suggestion trigger table
memory/                           # behavioral feedback, persists across sessions and grows over time
  MEMORY.md                       #   index
  consolidated-feedback.md        #   distilled rules from all feedback (read at the start of a session)
  active-rules.md                 #   currently active behavioral rules
  patterns.md                     #   patterns that hold across projects
  feedback-*.md                   #   individual feedback entries (history, not loaded)
  decisions/                      #   decision records
  archive/                        #   old project notes
docs/                             # dated records: plans, reports, retros, handoffs
```

## Output files

The skill writes these in the project it works on:

- `docs/plans/YYYY-MM-DD-<feature>-design.md` — spec (Phase 3, Medium and Large)
- `docs/plans/YYYY-MM-DD-<feature>.md` — implementation plan (Phase 4)
- `docs/retros/YYYY-MM-DD-<feature>-completion.md` — completion summary (Phase 6, above Trivial)
- `docs/retros/YYYY-MM-DD-<feature>.md` — retrospective, with the completion summary added (via `/retrospective`)
- `docs/debug/YYYY-MM-DD-<symptom>.md` — debug reports with architectural notes (via `/debug`)
- `docs/project-evals.md` — checks that earlier sessions missed. `/retrospective` and `/debug` add to it, and every plan takes them over
- `docs/team-memory.md` — facts and known landmines of the project (Phase 6, above Trivial). Full sections rotate to `docs/team-memory-archive.md`
- `memory/decisions/YYYY-MM-DD-<slug>.md` — decisions you asked to record (Phase 6, `/retrospective`)

Outside the project, Phase 6 adds a record of the run to `~/.claude/harness-metrics.jsonl`. Above Trivial it also saves patterns that hold across projects to `memory/patterns.md` in this repo, and a description of the session to an Obsidian vault (`phases/memory-nudge.md`). At Medium and Large, and at Small when a pattern came back, it writes a wiki article to the same vault and adds it to the topic index (`phases/wiki-generation.md`).

## Troubleshooting: Claude won't use coding-team

If the main session writes code that should go through `/coding-team`, another instruction is usually telling it to. Edits of its own during Phase 5 can also be within the limits: "Phase 5 Edit Routing" in `SKILL.md` allows a small correction of up to 20 lines of source code in one file, but not a task of the plan.

`/prompt-craft diagnose` looks for the cause. Describe the symptom, such as "the agent uses Edit directly instead of invoking /coding-team". It finds the line that should produce the behavior you want, checks its wording against `skills/prompt-craft/language-rules.md`, looks for instructions that compete with it, and proposes a fix.

**Common causes in CLAUDE.md:**

| What is there | Why it gets in the way | Fix |
|---|---|---|
| "Write tests alongside new code" | It says that the session writes the tests | Say who does it: "The implementer writes the tests with the code" |
| "Read code-style.md when writing Python" | It says that the session writes Python | Take it out. Implementers read `~/.claude/code-style.md` by path themselves |
| An exception without a limit ("skip it for simple changes") | Any change can count as simple | Give the limit that was decided, such as "one file, 20 lines or fewer, no risk signal", and the reason for the rule |
| Nothing says who writes the code | Editing directly is the shortest way | One plain line near the top: who writes the code, and that the work is sent through `/coding-team` |

Correct or remove the line that conflicts. A second, louder rule next to it does not settle the conflict.

## Credits

Builds on ideas from:
- [superpowers](https://github.com/anthropics/claude-plugins-official) — TDD, verification gates, systematic debugging, worktrees, code review, plan execution
- [gstack](https://github.com/garrytan/gstack) — investigate, review, ship, and design review workflows
- [pskoett/agent-teams-simplify-and-harden](https://github.com/pskoett/pskoett-ai-skills) — split audit, refactor gate, drift check, learning loop (the first three have since been replaced by one review per task)
- [wshobson/team-composition-patterns](https://github.com/wshobson/agents) — team sizing heuristics, checking competing hypotheses in parallel
- [alinaqi/claude-bootstrap](https://github.com/alinaqi/claude-bootstrap) — independent TDD verification

## License

MIT
