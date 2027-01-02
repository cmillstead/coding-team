# Reference Files

Loaded on demand by the skill router. Not needed during active phase work.

---

**Standalone skills** (can be invoked independently or from the pipeline):

| Skill | Path | Purpose |
|-------|------|---------|
| `/a11y` | `skills/a11y/SKILL.md` | **DISABLED** (off in skillOverrides) — WCAG 2.2 AA source code audit |
| `/api-qa` | `skills/api-qa/SKILL.md` | **DISABLED** (off in skillOverrides) — API endpoint testing |
| `/debug` | `skills/debug/SKILL.md` | Four-phase root cause investigation |
| `/dep-audit` | `skills/dep-audit/SKILL.md` | Dependency audit — staleness, license risk, upgrade paths, health |
| `/doc-sync` | `skills/doc-sync/SKILL.md` | Post-ship documentation update |
| `/doc-write` | `skills/doc-write/SKILL.md` | Write or improve documentation from scratch — README, ARCHITECTURE, API references, tutorials |
| `/harness-engineer` | `skills/harness-engineer/SKILL.md` | Harness infrastructure: hooks, rules, settings, constraint promotion, maturity assessment. For systems design — not instruction text. |
| `/incident` | `skills/incident/SKILL.md` | Production incident coordination, response process design, post-mortems |
| `/migration-guide` | `skills/migration-guide/SKILL.md` | **DISABLED** (off in skillOverrides) — upgrade/migration guides for breaking changes |
| `/onboard` | `skills/onboard/SKILL.md` | **DISABLED** (off in skillOverrides) — guided orientation to an unfamiliar codebase |
| `/parallel-fix` | `skills/parallel-fix/SKILL.md` | Parallel agent dispatch for independent failures |
| `/prompt-craft` | `skills/prompt-craft/SKILL.md` | Skill & prompt engineering, diagnosis, audit. For instruction text quality — not harness infrastructure. |
| `/release` | `skills/release/SKILL.md` | Automated release: sync, test, push, PR |
| `/retrospective` | `skills/retrospective/SKILL.md` | Post-ship engineering retrospective. |
| `/review-feedback` | `skills/review-feedback/SKILL.md` | How to handle review feedback |
| `/scope-lock` | `skills/scope-lock/SKILL.md` | Restrict edits to a directory during debugging |
| `/scope-unlock` | `skills/scope-unlock/SKILL.md` | Remove scope-lock edit restriction |
| `/second-opinion` | `skills/second-opinion/SKILL.md` | Cross-model second opinion via OpenAI Codex CLI |
| `/tdd` | `skills/tdd/SKILL.md` | Test-driven development cycle |
| `/verify` | `skills/verify/SKILL.md` | Evidence-before-claims gates |
| `/worktree` | `skills/worktree/SKILL.md` | Git worktree setup and cleanup |

**Phase details** (loaded on demand by the active phase):

| Phase | File |
|-------|------|
| Session Resume | `phases/session-resume.md` |
| Dialogue | `phases/dialogue.md` |
| Design Team | `phases/design-team.md` |
| Spec Review | `phases/spec-review.md` |
| Planning | `phases/planning.md` |
| Execution | `phases/execution.md` |
| Post-Execution Review | `phases/post-execution-review.md` |
| Completion | `phases/completion.md` |

**Extracted on-demand files** (loaded by phase files when needed):

| File | Loaded by | Purpose |
|------|---------------|---------|
| `phases/audit-loop.md` | execution.md | The review loop: one review per task, triage, one fix, one look at the fix; safeguards for review runs on this repo's hooks |
| `phases/ci-fix-protocol.md` | completion.md, session-resume.md, skills/release/SKILL.md | Watching CI after a push, sorting out a failure, at most 3 fix attempts, and closing a red pull request without losing commits |
| `phases/memory-nudge.md` | completion-reference.md; completion.md after "Discard" | What the session learned: team memory in the project, patterns across projects, and the episode in the vault |
| `phases/plan-format.md` | planning.md | Plan template with its Completion Checklist, the status values, and the `instruction_files:` list |
| `phases/planning-next-steps.md` | planning.md | Codex review of the plan by tier, the user's override, and the hand-over to execution |
| `phases/design-team-context-retrieval.md` | design-team.md | Team memory and episodes for the design team |
| `phases/reference-files.md` | SKILL.md | Standalone skills, phase details, on-demand files, agent definitions |
| `phases/agent-standards.md` | SKILL.md | UI/UX standards for dispatched agents |
| `phases/task-weight.md` | SKILL.md; every gate refers to it | How the tier is worked out, and which gates run at each tier |
| `phases/wiki-generation.md` | completion.md | Tier-gated vault wiki article generation |
| `agents/reference/implementer-reference.md` | ct-implementer.md | Code exploration and organization, the four forms of RED evidence, when to stop, self-review, CI fix context |
| `agents/reference/harness-engineer-reference.md` | ct-harness-engineer.md | Report template, CIVC grid, promotion counts, prediction log, and the protocols for hook design, assess and verify |
| `reference/codesight-fallback.md` | implementer-reference.md, ct-spec-reviewer.md, ct-harden-auditor.md, ct-simplify-auditor.md, ct-qa-reviewer.md, ct-harness-engineer.md | codesight MCP retry-once-then-degrade protocol |
| `reference/finding-integrity.md` | ct-spec-reviewer.md, ct-harden-auditor.md, ct-simplify-auditor.md, ct-qa-reviewer.md, ct-prompt-craft-auditor.md, ct-harness-engineer.md | Finding Integrity + BLOCKED protocol |
| `reference/mcp-resilience.md` | codesight-fallback.md, ct-harden-auditor.md, ct-simplify-auditor.md | Repo-wide MCP retry-once-then-degrade rule that codesight-fallback instantiates |
| `reference/test-files.md` | ct-implementer.md, ct-qa-reviewer.md, ct-spec-reviewer.md, SKILL.md, skills/tdd/SKILL.md | Test file rules — real implementations, no mocks |
| `reference/dark-features.md` | implementer-reference.md | Dark feature detection — verify every new feature is reachable from ≥1 entry point |
| `reference/engram-cli.md` | global CLAUDE.md | Engram knowledge-graph CLI command reference |
| `reference/skill-suggestions.md` | global CLAUDE.md | Proactive skill-suggestion trigger table |
| `reference/obsidian-vault.md` | global CLAUDE.md | Obsidian vault structure and `/save` convention |
| `reference/process-rules-enforcement-design.md` | planning.md, audit-loop.md, execution.md | The reasons behind the six process rules and "purpose over letter", the format of a decision memo, and why Trivial changes are exempt |
| `skills/debug/reference.md` | debug/SKILL.md | Pattern-analysis signature table, after-3-failed-fixes detail |
| `phases/completion-reference.md` | completion.md | Template for decision records, and the hand-over to `phases/memory-nudge.md` |
| `phases/planning-reference.md` | planning.md | The codesight and GitHub lookups for the planning worker |

**Agent definitions** (used by the execution loop):

| File | Purpose |
|------|---------|
| `agents/ct-implementer.md` | Implementer — writes code, tests, and commits using TDD discipline |
| `agents/ct-spec-reviewer.md` | The one reviewer of each task, and of the fix diff — spec, tests that can fail, safety (Bash for a scratch copy, no edit tools) |
| `agents/ct-qa-reviewer.md` | Feature-level QA review after all tasks complete — integration, edge cases, dark features, test coverage gaps, outdated documentation (Bash for a scratch copy, no edit tools) |
| `agents/ct-harness-engineer.md` | Harness engineer — hooks, rules, settings, constraint promotion, maturity (Bash for audit commands). For harness audits and hook design, not a per-task reviewer |
| `agents/ct-spec-doc-reviewer.md` | Design doc reviewer — completeness, consistency, readiness for planning (read-only) |
| `agents/ct-plan-doc-reviewer.md` | Plan doc reviewer — completeness, spec alignment, task decomposition, finding coverage (read-only) |

**Parked agents** (not dispatched by any phase; kept until the trial of the one-review loop is decided, TRK-272):

| File | Was |
|------|-----|
| `agents/ct-simplify-auditor.md` | Simplify auditor. Its rule on guards now lives in `agents/ct-spec-reviewer.md` |
| `agents/ct-harden-auditor.md` | Harden auditor. Its questions are now part of `agents/ct-spec-reviewer.md` |
| `agents/ct-prompt-craft-auditor.md` | Prompt-craft auditor. Instruction files are now reviewed by `agents/ct-spec-reviewer.md` |
