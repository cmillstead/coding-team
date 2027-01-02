# Context Inheritance Matrix

Which agent gets which shared file, and how. An agent that misses a shared file fails quietly: its work looks finished and breaks a rule it never saw. In a table the gap is visible. The reasons are in the decision record, `memory/decisions/2026-03-25-context-inheritance-as-matrix.md`.

**How to read a cell:**

- **Reads it:** the agent's own instructions, or the phase file it is told to follow, name the path, and the agent opens the file itself. Nobody pastes it.
- **In the brief:** whoever dispatches the agent puts the relevant content in the prompt.
- **No:** the agent does not get it.

| Shared file | Planning worker | Design team | Implementer | Task reviewer | QA reviewer | Spec doc reviewer | Plan doc reviewer | Harness engineer |
|---|---|---|---|---|---|---|---|---|
| CLAUDE.md and `~/.claude/rules/` | Loaded by Claude Code | Loaded by Claude Code | Loaded by Claude Code | Loaded by Claude Code | Loaded by Claude Code | No (`omitClaudeMd`) | No (`omitClaudeMd`) | Loaded by Claude Code |
| `~/.claude/golden-principles.md` | Reads it | Reads it | Reads it, for a design choice | Reads it (#17) | No | Reads it (#17) | No | Reads it |
| `~/.claude/code-style.md` | Reads it | Reads it | Reads it, when it writes code | No | No | No | No | No |
| `~/.claude/command-hygiene.md` | No | No | Reads it | No | No | No | No | No |
| `docs/team-memory.md` in the project | Reads it | In the brief | In the brief, the relevant entries | No | No | No | No | No |
| `docs/project-evals.md` in the project | Reads it, and copies it into the plan | No | No | In the brief, from the plan | In the brief, from the plan | No | In the brief, from the plan | No |
| `~/.claude/reference/test-files.md` | No | No | Reads it | Reads it | Reads it | No | No | No |
| `~/.claude/reference/finding-integrity.md` | No | No | No | Reads it | Reads it | No | No | Reads it |
| `skills/second-opinion/codex-learnings-digest.md` (what to do) | No | No | Reads it | No | No | No | No | No |
| `skills/second-opinion/codex-learnings-review-digest.md` (what to check) | No | No | No | Reads it | Reads it | No | No | No |
| `skills/prompt-craft/language-rules.md` | No | Only if a specialist starts `/prompt-craft` | Reads it, when the task has `PROMPT_CRAFT_ADVISORY` | No | No | No | No | No |

**Where each column comes from:**

| Agent | Its instructions | Its brief |
|---|---|---|
| Planning worker | "What the planning worker does" in `phases/planning.md` | "Dispatch the planning worker" in the same file |
| Design team: Team Leader and specialists | "What the Team Leader does" in `phases/design-team.md` | `phases/design-team-context-retrieval.md` |
| Implementer | `agents/ct-implementer.md` | "Implementer" in `phases/execution.md` |
| Task reviewer | `agents/ct-spec-reviewer.md` | "The loop" in `phases/audit-loop.md` |
| QA reviewer | `agents/ct-qa-reviewer.md` | "QA review of the whole diff" in `phases/execution.md` |
| Spec doc reviewer | `agents/ct-spec-doc-reviewer.md` | `phases/spec-review.md` |
| Plan doc reviewer | `agents/ct-plan-doc-reviewer.md` | "Review the plan" in `phases/planning.md` |
| Harness engineer | `agents/ct-harness-engineer.md` | `skills/harness-engineer/SKILL.md` |

`omitClaudeMd: true` in an agent's file works only when the agent is dispatched by its registered type, the `name:` in that file.

The three parked agents have no column, because no phase dispatches them (`phases/reference-files.md`).

## Open gaps

- **The planning worker and the design team do not get the design digest** (`codex-learnings-digest.md`). They write no code, but what they recommend goes into what the implementer builds. Whether they need it is undecided.
- **The two document reviewers do not get the review digest** (`codex-learnings-review-digest.md`). Part of it is about plans, so they could use it. Whether they need it is undecided.
