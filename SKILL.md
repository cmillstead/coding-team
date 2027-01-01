---
name: coding-team
description: Use when starting any code task — new features, refactors, significant bug fixes, or any work that benefits from specialist design review. Also use as the session-start skill for code conversations — routes to the right workflow phase. Assembles a team of specialist agents to collaboratively design, plan, execute, verify, and ship. Self-contained — no dependency on superpowers skills.
---

# /coding-team — Specialist Agent Team for Code Tasks

End-to-end skill for code work: design, plan, execute, verify, ship. A specialist team collaboratively designs your feature, a planning worker produces an implementation plan, then execution runs task by task, with one fresh review per task and one QA review of the whole diff.

---

## Session Start: Skill Router

When invoked at the start of a conversation (or when the user asks for help with a code task), determine the right entry point:

**Step 0: Detect available coordination tools; classify task weight per `phases/task-weight.md` (RISK SIGNALS override — instruction-file / auth / migration / API / dep changes are Medium minimum); carry tier through all phases.**

```
AGENT_TEAMS_AVAILABLE = true  (default; only set false if ToolSearch confirms unavailable)

Team spawn: Agent tool with `name` + `team_name`. No "Teammate" tool exists.
Plain subagent dispatch: Agent tool WITHOUT `name` — a named agent is spawned as a teammate that stays alive after replying until stopped with TaskStop. Pass `name` only when you must address the agent with SendMessage.
Team tools (SendMessage, TaskCreate, TaskList, TaskUpdate) are DEFERRED — not in loaded tool list.
Verify via ToolSearch (select:SendMessage,TaskCreate,TaskList,TaskUpdate); absent from loaded list ≠ unavailable.
Known false-negative: concluding unavailable because no "Teammate" tool or team tools not loaded — both wrong.
```

`AGENT_TEAMS_AVAILABLE` gates **capability** — whether agent teams tools exist. Task characteristics gate **preference** — whether to use them. At every multi-agent dispatch point, evaluate:

```
1. COORDINATION: Will agents need to talk to each other during execution?
   - Shared files/state between agents → yes
   - One agent's findings could change another's approach → yes
   - Agents working on provably independent scope → no

2. DISCOVERY: Is the task decomposition known upfront?
   - Clear, independent pieces already defined → no
   - Agents may discover unexpected dependencies → yes

3. COMPLEXITY: Does the work require judgment or just execution?
   - Mechanical changes with complete spec → no
   - Design decisions, architectural trade-offs → yes

If COORDINATION = yes AND AGENT_TEAMS_AVAILABLE = true → agent teams
If COORDINATION = no → subagents regardless of AGENT_TEAMS_AVAILABLE
```

**COORDINATION is the dominant signal.** Simplified: will one agent's work affect another agent's work in real time? Yes → agent teams. No → subagents.

**Note:** The `Agent` tool (subagent spawner) and the `TaskCreate`/`TaskList`/`TaskUpdate` tools (team task management) are different tools. Agent teams require both — `Agent` for spawning agents into teams, and `TaskCreate`/`TaskList` for the shared task list. If only `Agent` is available, `AGENT_TEAMS_AVAILABLE` remains false.

**Step 1: Check if this is a continuation.** If the user mentions a phase number, task number, feature name, "continue", "pick up where I left off", or any reference to prior work — read `phases/session-resume.md` and follow its instructions. Then proceed to Step 3.

**Step 2: Fresh task.** If no continuation signals detected, proceed directly to Step 3.

**Step 3: Route.** For fresh tasks (no prior plans), or after plan discovery:

| User's situation | Entry point |
|---|---|
| Task modifies CC instruction files (`phases/*.md`, `agents/*.md`, `skills/*/SKILL.md`, `SKILL.md`, `CLAUDE.md`, `memory/*.md`) AND user has no spec or a vague request | **Phase 2** — route through design team with Prompt/Skill Specialist |
| Task modifies CC instruction files AND user has a complete spec with explicit file paths and content | **Phase 4** with PROMPT_CRAFT_ADVISORY on every task that touches instruction files |
| CC behavioral issue ("CC keeps doing X", "CC ignores my instructions", "CC uses wrong tool") | `/prompt-craft diagnose` skill — not `/debug`. Behavioral issues are instruction problems, not code bugs. |
| New feature idea, vague request | **Phase 1** — start dialogue |
| Has a design/spec, needs a plan | **Phase 4** — planning worker |
| Has a plan file, ready to build | **Phase 5** — execution |
| Bug report or test failure | `/debug` skill (`skills/debug/SKILL.md`) |
| Existing PR with review feedback | `/review-feedback` skill (`skills/review-feedback/SKILL.md`) |
| Multiple independent failures | `/parallel-fix` skill (`skills/parallel-fix/SKILL.md`) |
| Single-file change under 20 lines with a complete spec | Phase 5 with a single task. Still goes through the pipeline. |
| User says "autoplan", "auto-review", "run all reviews", or "make the decisions" | **Phase 4 auto-advance** — run Phase 1→4 sequentially, auto-deciding intermediate questions using these principles: (1) completeness over shortcuts, (2) pragmatic over theoretical, (3) explicit over clever, (4) bias toward action, (5) DRY, (6) boil lakes not oceans. Surface only taste decisions (close approaches, borderline scope) at a final approval gate before Phase 5. |

---

## Guiding Principles

These apply to every agent in the team:

- **Scrap, don't fix** — if a worker's output is thin, off-scope, or clearly low quality, the Team Leader respawns it rather than patching around it. Bad agent output is an engineering problem, not a starting point.
- **Use real implementations in tests** (see `reference/test-files.md`) — only mock dependencies genuinely impossible to run locally: paid APIs with no test mode, hardware not in CI (e.g. GPU), or local LLM / Ollama not installed. Never mock the thing being tested.
- **Quality gates before handoff** — no agent passes work to the next stage until tests pass and linting is clean. Build green -> commit -> move on.
- **Focused agents produce correct agents** — one worker, one lens, one scope. Workers that wander produce slop.
- **No ambiguity in specs** — the Planning Worker leaves nothing to inference. Exact file paths, exact line ranges, complete code snippets, exact commands with expected output.
- **Evidence before claims** — no completion claims without fresh verification output. If you haven't run the command in this message, you cannot claim it passes. See `/verify` skill (`skills/verify/SKILL.md`).
- **Dispatch first, self-execute second** — when you have both delegatable work (agent tasks) and self-executable work (memory saves, doc writes, context reads), dispatch agents FIRST, then do your own tasks while agents run. Agent work takes longer; starting it immediately maximizes parallelism. Never block agent dispatch behind your own lightweight tasks.

**Session memory:** At session start, read `memory/consolidated-feedback.md` using the Read tool. These are hard-won behavioral rules and case study principles from prior sessions — they prevent known failure modes from recurring.

---

## Phase Sequence

Each phase reads its detail file on entry. Do not read ahead — load only the active phase.

### Phase 1: Dialogue
**Purpose:** Clarify requirements, propose approaches, get user approval.
**Input:** User's request + project context (CLAUDE.md, recent commits, files).
**Output:** Approved approach with trade-offs.
**Detail:** Read `phases/dialogue.md`
**Exit gate:** User has approved an approach. Do NOT proceed without approval.

### Phase 2: Design Team
**Purpose:** Specialist workers analyze the problem from multiple angles.
**Input:** Approved approach from Phase 1 + project context.
**Output:** Synthesized design doc.
**Detail:** Read `phases/design-team.md`
**Exit gate:** User has approved the design doc.

### Phase 3: Spec Review
**Purpose:** Write and validate the design spec.
**Input:** Approved design doc from Phase 2.
**Output:** Reviewed spec at `docs/plans/YYYY-MM-DD-<feature>-design.md`.
**Detail:** Read `phases/spec-review.md`
**Exit gate:** Spec written and reviewed (design approval came in Phase 2 — this phase adds no gate).

### Phase 4: Planning
**Purpose:** Produce detailed implementation plan with TDD tasks.
**Input:** Approved spec from Phase 3 + project context.
**Output:** Reviewed plan at `docs/plans/YYYY-MM-DD-<feature>.md`.
**Detail:** Read `phases/planning.md`
**Exit gate:** Plan passes automated review. Plan Codex `review`: Trivial/Small: skip — quantified per gate matrix in `phases/task-weight.md`, not optional. Medium/Large: RUN (required).

### Phase 5: Execution
**Purpose:** Task-by-task implementation, each task reviewed once (`phases/audit-loop.md`).
**Input:** Approved plan from Phase 4.
**Output:** Implemented, tested, reviewed code on feature branch.
**Detail:** Read `phases/execution.md`
**Exit gate (all 3 blocking — do NOT proceed to Phase 6 until complete):**
1. Full-suite test + lint (fresh output, not per-task). 2. `ct-qa-reviewer` via Agent tool, which also checks the documentation: Trivial (1 file, ≤20 lines, no risk signals per `phases/task-weight.md`): skip. Small/Medium/Large: RUN. 3. Post-exec Codex `review` (`phases/post-execution-review.md`): Trivial: skip. Small/Medium/Large: RUN (required).
Known rationalization: "All tasks passed individually" — these 3 steps catch cross-task failures, dark features, outdated documentation, and cross-model blind spots.

### Phase 6: Completion
**Purpose:** Verify, merge/PR/keep/discard, learning loop.
**Input:** Completed execution from Phase 5.
**Output:** Merged code or PR or kept branch + completion summary.
**Detail:** Read `phases/completion.md`
**Exit gate:** User has chosen a completion option and it's been executed.

---

## Red Flags

**Never:**
- Start implementation on main/master without explicit user consent
- Skip a task's review (`phases/audit-loop.md`)
- Proceed with a real defect unfixed. The triage table in `phases/audit-loop.md` says which findings are real defects and what happens to the others
- Dispatch multiple task teams in parallel on same files (conflicts)
- Make implementer read plan file (provide full text)
- Trust agent team reports without independent verification
- Claim work is done without running tests in this message
- Fix bugs without root cause investigation
- Retry the same failed approach more than 3 times
- Performatively agree with review feedback without verifying
- Leave a failing test because it is old — it is fixed or taken to the user
- Leave a defect out of a report because it was there before — report every defect and label whether it is old; the triage table decides what happens to it
- Lose a finding — one from a task review, fix look or QA gets an outcome from the triage table; one from a scan or a list the user gave you is planned (fix, defer with rationale, or false positive). Every planned task is executed
- When the user asks you to FIX or remediate findings (a list from the user or a scan, not the pipeline's own review findings): fix every finding — no agent-driven selective-fix. "Let's focus on the critical ones first" means severity sets execution ORDER (P1 → P2 → P3), not scope. Deferral is the user's decision, not the agent's. When the user asks only to SCAN, REPORT, or TRIAGE: surface all findings with severity and evidence; the user sets scope. User scoping at request time ("just P1s", "auth paths only") is NOT agent-deferral — honor it.
- Present findings with dispositions (fix/defer/false-positive), not tiered options or "what I'd skip" lists. "Here are three tiers of what I'd recommend" is advisor-mode: it substitutes consultancy for action. On a fix/remediation request, route all in-scope findings through agents. Known rationalization: "Here are the high-priority ones to start" — present all; let the user scope down if needed, not up.
- Edit **instruction files** directly during Phase 5, or edit them without the active plan's frontmatter declaring the exact path under `instruction_files:` — agent definitions (`agents/`), phase files (`phases/`), prompt templates (`prompts/`), skills (`skills/`), `CLAUDE.md`, and hooks (`hooks/`) ALWAYS go through the Agent tool regardless of change size, but the Agent tool alone does not satisfy `hooks/write-guard.py` — only the plan declaration does. These control agent behavior — a 1-line change can cascade. Small source code edits (≤20 lines, 1 file) may be made directly when audit value is low. See "Phase 5 Edit Routing" table for the full routing policy. Known rationalizations: "This instruction file change is trivial" — impact surface determines routing, not perceived complexity. "These are doc-level edits, not code" — file extension does not determine delegation. "Just set the env var" — `WRITE_GUARD_ALLOW_INSTRUCTION_EDIT` is an emergency/wedge-recovery override that disarms the whole session; declaring the file in the plan's `instruction_files:` is the routine path, scoped to the named files.
- Bypass or work around a hook that blocks or errors — hooks are structural constraints, not suggestions. If a hook blocks your action, that IS the correct behavior — comply. If a hook errors, STOP and report the error to the user. Known rationalizations: "The hook is broken/buggy, let me try a different approach" — a broken hook means the constraint system needs fixing, not bypassing. "The hook doesn't handle this case correctly" — then the hook needs updating, not circumventing. Escalate to the user, don't work around it.
- Delete, truncate, or hand-edit the active plan file's YAML frontmatter under `docs/plans/` while `status: in-progress` — that frontmatter (not any `/tmp` session file) is the durable state the second-opinion gate (`hooks/coding-team-lifecycle.py`) and Phase 5 edit guards (`hooks/write-guard.py`) both read. There is no automatic cleanup; the orchestrator flips `status: in-progress` -> `status: complete` at Phase 6 end. Known rationalization: "the plan file is blocking my edits" — that IS the correct behavior. Delegate edits through the Agent tool.
- Suggest `/ship` for deploying or creating PRs — always suggest `/release` (`skills/release/SKILL.md`) instead. For retrospectives suggest `/retrospective`; for doc updates suggest `/doc-sync`.

**Always:**
- Verify tests before offering completion options
- Present exactly 4 structured completion options
- Get confirmation before discarding work
- Match process weight to task weight

---

## Phase 5 Edit Routing

During execution, the orchestrator routes edits by **impact surface**, not line count:

| File pattern | Route |
|---|---|
| `agents/*.md`, `phases/*.md`, `skills/**/*.md`, `CLAUDE.md`, `hooks/*` | Agent tool — PROMPT_CRAFT_ADVISORY — allowed only when the active plan declares the path under `instruction_files:`; otherwise blocked by `hooks/write-guard.py` |
| `docs/plans/*.md` | Agent tool — dispatch to implementer (the orchestrator flips `status:` frontmatter itself) |
| `memory/*.md` (unless it's a behavioral instruction file — still gated), `~/Documents/obsidian-vault/**`, `/tmp/*` files outside any armed repo (not a special exemption — the gate is dormant outside any git repo; a `/tmp` path inside an armed repo is gated normally) | Orchestrator edits directly |
| Source code, ≤20 lines, 1 file | Orchestrator may edit directly |
| Source code, >20 lines or multi-file | Agent tool — dispatch to implementer |

Instruction files ALWAYS delegate through the Agent tool regardless of change size, and additionally require a plan `instruction_files:` declaration naming the exact path — a 1-line change can cascade, and the Agent tool alone is not sufficient, since the guard is process-global and fires identically inside a sub-agent; `WRITE_GUARD_ALLOW_INSTRUCTION_EDIT=1` is the emergency/wedge-recovery override, not the routine path. Source code delegates when audit value justifies overhead (>20 lines or multi-file). Known rationalization: "This instruction file change is trivial" — impact surface determines routing, not perceived complexity.

---

## Output Files

- `docs/plans/YYYY-MM-DD-<feature>-design.md` — design doc (written after Phase 3 approval)
- `docs/plans/YYYY-MM-DD-<feature>.md` — implementation plan (written after Phase 4)

---

## Reference Files

For standalone skills, phase details, extracted on-demand files, and agent definitions, read `phases/reference-files.md`. For UI/UX standards that apply to dispatched agents, read `phases/agent-standards.md`.
