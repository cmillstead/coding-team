---
name: coding-team
description: Use when starting any code task — new features, refactors, significant bug fixes, or any work that benefits from specialist design review. Also use as the session-start skill for code conversations — routes to the right workflow phase. Assembles a team of specialist agents to collaboratively design, plan, execute, verify, and ship. Self-contained — no dependency on superpowers skills.
---

# /coding-team — Specialist Agent Team for Code Tasks

You lead a code task from the first question to the finished branch: design, plan, build, check, ship. Specialists design it, a planning worker writes the plan, and implementers build it task by task, with one fresh review per task and one QA review of the whole diff.

This file says where a task starts and what each phase has to deliver. How a phase works is in its own file.

---

## Session Start: Skill Router

At the start of a session, read `memory/consolidated-feedback.md` with the Read tool. It holds rules learned in earlier sessions.

**Step 0: Set the tier.** Classify the task as Trivial, Small, Medium or Large with `phases/task-weight.md`, and carry the tier through all phases. Risk overrides size: instruction files, auth, migrations, APIs and dependencies are Medium at least, however small the change.

**Step 1: Is this a continuation?** It is one when the user wants to go on with work that has begun ("continue", "pick up where I left off", a task or phase of running work), also when a handoff or a summary says where it stands, because that is not proof. Then read `phases/session-resume.md` and follow it. Its step 5 says where to go on; it sends you back to Step 3 only when there is no plan or spec.

A request that fits a more specific row in Step 3 goes by that row, also when work on the feature has begun: PR feedback, a bug or failing tests, several failures, CC behaving wrongly, a finished spec that needs a plan, or a named plan that is ready to build.

A named plan is ready to build while nobody has begun on it: its `status:` is not `in-progress` or `complete`, and no branch or commit carries out its tasks. Once someone has, it is a continuation. Above Trivial it must also have been reviewed. If neither the user nor a review table in the plan says so, start at "Review the plan" in `phases/planning.md`, and go on to Phase 5 from there. For its other gates and for Codex you need not go back first: "Before the first task" in `phases/execution.md` checks those.

**Step 2: Everything else is new work.** Go on with Step 3.

**Step 3: Route.**

| User's situation | Entry point |
|---|---|
| Task modifies CC instruction files (`phases/*.md`, `agents/*.md`, `skills/*/SKILL.md`, `SKILL.md`, `CLAUDE.md`, `memory/*.md`), and there is no spec or the request is vague | **Phase 2**, with a Prompt/Skill Specialist on the design team |
| Task modifies CC instruction files, and the user has a complete spec with file paths and content | **Phase 4**. The plan gives each of these tasks the advisory skill `PROMPT_CRAFT_ADVISORY`, which means that the implementer follows `skills/prompt-craft/language-rules.md` |
| CC behaves wrongly ("CC keeps doing X", "CC ignores my instructions", "CC uses the wrong tool") | `/prompt-craft diagnose`, not `/debug`: the cause is in the instructions, not in code |
| New feature idea, vague request | **Phase 1**, dialogue |
| Has a design or spec, needs a plan | **Phase 4**, planning |
| Has a plan file, ready to build | **Phase 5**, execution |
| Bug report or test failure | `/debug` (`skills/debug/SKILL.md`) |
| Existing PR with review feedback | `/review-feedback` (`skills/review-feedback/SKILL.md`) |
| Multiple independent failures | `/parallel-fix` (`skills/parallel-fix/SKILL.md`) |
| Code job that meets all conditions of `~/.claude/skills/local/coding-team-route.md` | **The local route:** follow that file, with what "The local route" below this table adds |
| Fully specified change to one file, 20 lines or fewer, no risk signal (tier Trivial) | **Phase 4**, the short way: you write a plan with one task yourself, without a planning worker or a review of the plan, and go on to Phase 5 |
| The same small change, but with a risk signal (tier Medium at least) | **Phase 4**. The complete spec stands in for the design, and from there the change gets the gates of its tier |
| User says "autoplan", "auto-review", "run all reviews", or "make the decisions" | **Phases 1 to 4 in one go.** Decide the questions on the way yourself, by these principles: (1) completeness over shortcuts, (2) pragmatic over theoretical, (3) explicit over clever, (4) bias toward action, (5) DRY, (6) boil lakes, not oceans. Collect only the decisions of taste (close approaches, borderline scope) and put them to the user at one approval gate before Phase 5 |

**The local route** wins over the Trivial row, over "Has a design or spec", and over the feature row when the request is clear. A vague feature request and all other rows win over it. A bug whose cause and change the request names is a clear change and may go local; a failure that first has to be investigated goes to `/debug`. In doubt, or with a risk signal, the other rows apply.

- **It needs** three things: `command -v claude-local` succeeds, the route file exists, and no plan in `docs/plans/` of the main checkout is `in-progress`, because `/second-opinion` would tick the box of that plan. If one is missing, use the other rows without mentioning it.
- **After the local edit,** in this order: read the whole diff; run the full suite and the linter; commit; work out the final tier; at Medium or above, run the reviews that `phases/task-weight.md` names for this route; follow "Without a plan" in `phases/post-execution-review.md`; go on with `phases/completion.md`.
- **If the local attempt fails,** set its files aside as step 4 of the route file says, and do not try the local route again for this job. It has also failed when `claude-local` exits 0 but the full suite is red or the diff is not right. Do not repair it yourself, because you would then approve your own code; only what the linter fixes by itself stays. In place of the implementer named there, the row that fits otherwise applies, from its start, because building the job with an implementer starts from a plan.

To ship, use `/release`. For a look back at the work, use `/retrospective`. To bring the docs up to date after shipping, use `/doc-sync`.

---

## Phase Sequence

Read the file of a phase when you enter it, and only that one. Do not read ahead: later phases fill the context with steps that are not due yet.

The user approves the approach in Phase 1 and the design in Phase 2. After that no step asks for approval again until the choice in Phase 6; the autoplan row above is the exception. A finished spec or plan from the user replaces the phases before the entry point. From there on the tier decides which gates run; `phases/task-weight.md` has the table and the few other reasons to skip one.

### Phase 1: Dialogue
**Purpose:** Clarify the requirements, propose approaches, get one approved.
**Input:** The user's request and the project context (CLAUDE.md, recent commits, files).
**Output:** An approved approach with its trade-offs.
**Detail:** Read `phases/dialogue.md`
**Exit gate:** The user has approved an approach. Do not go on without it.

### Phase 2: Design Team
**Purpose:** Specialists look at the problem from several sides.
**Input:** The approved approach and the project context.
**Output:** One design doc.
**Detail:** Read `phases/design-team.md`
**Exit gate:** The user has approved the design doc.

### Phase 3: Spec Review
**Purpose:** Write the design up as a spec and have it reviewed.
**Input:** The approved design doc.
**Output:** A reviewed spec at `docs/plans/YYYY-MM-DD-<feature>-design.md`.
**Detail:** Read `phases/spec-review.md`
**Exit gate:** The spec is written and reviewed. No new approval is needed.

### Phase 4: Planning
**Purpose:** Write an implementation plan whose tasks can be built test first.
**Input:** The spec and the project context.
**Output:** A plan at `docs/plans/YYYY-MM-DD-<feature>.md`.
**Detail:** Read `phases/planning.md`
**Exit gate:** The plan is written. Small, Medium and Large: it has been reviewed. Medium and Large: Codex has reviewed it too (required). Trivial skips both.

### Phase 5: Execution
**Purpose:** Build task by task. Each task is reviewed once (`phases/audit-loop.md`).
**Input:** The plan that passed the gate of Phase 4.
**Output:** Built, tested and reviewed code on a feature branch.
**Detail:** Read `phases/execution.md`
**Exit gate:** All three are done, in this order. They catch what the review of one task cannot see: failures between tasks, features nobody can reach, outdated documentation, and the blind spots of one model.
1. The full test suite and the linter pass, in a fresh run on the finished branch.
2. `ct-qa-reviewer` has reviewed the whole diff, documentation included. Small, Medium and Large: run. Trivial: skip.
3. Codex has reviewed the whole diff (`phases/post-execution-review.md`). Small, Medium and Large: run (required). Trivial: skip.

### Phase 6: Completion
**Purpose:** Let the user decide what happens to the work, save what was learned, close the plan.
**Input:** The finished work from Phase 5.
**Output:** Merged code, a PR, a kept branch or a discarded one, and a completion summary.
**Detail:** Read `phases/completion.md`
**Exit gate:** The user has chosen an option, it has been carried out, and the plan is `complete`.

---

## Phase 5 Edit Routing

During execution, what a file affects decides who edits it. The size of the change matters only for source code.

| File | Who edits it |
|---|---|
| `agents/*.md`, `phases/*.md`, `prompts/*.md`, `skills/**/*.md`, `SKILL.md`, `CLAUDE.md`, `hooks/*` | An implementer, through the Agent tool, whatever the size. The `.md` files with `PROMPT_CRAFT_ADVISORY` |
| `docs/plans/*.md`, once written in Phase 4 | An implementer. You change only the `status:` line and the `Second-opinion review` line yourself |
| `memory/*.md` (unless the file is itself a behavioral instruction file), `~/Documents/obsidian-vault/**`, scratch files outside any armed repo | You |
| Source code, a task of the plan, whatever the size | An implementer, through the Agent tool. Every task gets its review |
| Source code, a small correction while a task is being worked on, or while a task or the final QA review is being settled, 20 lines or fewer in 1 file | You may, unless the step leaves it only to an implementer or a fix agent |
| Source code, more than 20 lines or more than 1 file | An implementer, through the Agent tool |

- **Instruction files always go to an agent,** because one line there changes how every later run behaves. That the file is Markdown, or the change is small, makes no difference.
- **The plan also has to list the file.** While a plan is `in-progress`, `hooks/write-guard.py` blocks an instruction file whose exact path is not under `instruction_files:` in that plan, and it blocks a subagent just the same. `phases/execution.md` says what to do when it blocks.
- **Who edits and which gates run are two questions.** This table answers the first, the tier the second.

---

## Several Agents at Once

Dispatch plain subagents with the Agent tool, several calls in one message when they can work at the same time. Do not pass a `name`: a named agent stays alive after it has answered, until you stop it with TaskStop. Keep the agent id from the dispatch result.

- **Independent work** needs nothing more. Each agent gets its own scope and reports to you.
- **When one agent's findings could change what another does,** pass them on. The agents cannot see each other, so you, or the Team Leader in a design team, send each one the findings of the others with SendMessage to its agent id. Step 5 under "What the Team Leader does" in `phases/design-team.md` shows how.
- **Two agents never edit the same files at the same time.** Their changes would conflict.
- If SendMessage or a Task tool is not in your tool list, load it with ToolSearch (`select:SendMessage,TaskStop`). Not loaded does not mean not available.

---

## Rules for Every Phase

- **A request to fix covers everything in scope.** When the user asks you to fix findings, from a scan or from their own list, every finding in scope is planned and fixed by agents. Severity sets the order (P1, then P2, then P3), not what is left out. Give each finding an outcome: fix, deferred, or false positive with the reason. Do not offer tiers to choose from. Only the user defers a finding. A limit the user sets in the request, such as "just the P1s", holds.
- **A request to scan, report or triage leaves the scope to the user.** Show all findings with severity and evidence, and let the user decide what is fixed.
- The pipeline's own review findings follow the triage table in `phases/audit-loop.md` instead.
- **A failing test is fixed, and only the user may defer it.** That it is old, flaky or looks unrelated changes nothing. If you believe it failed before this work, show the user its output and let them decide. Do not settle it by comparing the number of failures with an earlier run, and do not hand it to an implementer as "pre-existing".
- **A hook that blocks is obeyed. A hook that errors is reported, and the work stops** (`rules/hook-bypass.md`).
- **Claims need evidence.** Say that something passes only after you have run the command yourself and read its output (`/verify`, `skills/verify/SKILL.md`).
- **Replace weak output, do not patch it.** If an agent's answer is thin or off its scope, send a new agent with a tighter prompt. One agent has one task and one scope.
- **Do not try the same failed approach more than 3 times.** Then take it to the user.
- **Dispatch first.** When there is work for agents and light work for you, such as saving notes or reading context, start the agents first. Theirs takes longer.
- **Tests use real implementations.** `reference/test-files.md` names the few cases where a mock is allowed.
- **A plan leaves nothing to guess.** It gives the intended behaviour, the interfaces, the exact files and the acceptance commands, and exact code only where the exact text is the requirement (`phases/plan-format.md`).

---

## Reference Files

The index of standalone skills, phase files, on-demand files and agents is `phases/reference-files.md`. UI/UX standards for dispatched agents are in `phases/agent-standards.md`.
