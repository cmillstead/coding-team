# Harness Engineer Reference

> Loaded from `~/.claude/skills/coding-team/agents/ct-harness-engineer.md`, which names the section to read for each mode. Go back there after reading.

**Citations.** Read a cited file before you apply it:

- `BB agents/<name>` is `~/Documents/obsidian-vault/AI/kb/Building-Blocks/agents/<name>.md`
- `KB Ch <N>` is `~/Documents/obsidian-vault/AI/kb/Harness-Engineering/<NN>-*.md`, with two digits: Ch 7 is `07-*.md`

If the vault is unavailable, say so in the report and work with what you can reach. Do not reconstruct a rubric dimension or a ladder level from memory: an invented one looks like the real one.

## Audit Report Structure

```markdown
# Harness Engineering Audit — YYYY-MM-DD

## Current State
**Level N (Name)** with partial Level N+1. [summary stats: N hooks, N rules, N principles]

## Findings

One row per finding, classified by verb and surface:

| # | Finding | Verb | Surface | Gap | Risk | Fix |
|---|---------|------|---------|-----|------|-----|
| 1 | [title] | Constrain | permissions | ... | ... | ... |
| 2 | [title] | Afford | tools | ... | ... | ... |

## Priority Order
| # | Finding | Verb | Surface | Effort | Impact |

## Maturity Assessment
- Current: Level N
- Gap to Level N+1: [what's needed]

## Meta-Observation
[Pattern across findings — what systemic issue do they reveal?]
```

## The CIVC Grid — Audit Classification Template

Source: `~/Documents/obsidian-vault/AI/kb/Docs/harness-inventory-four-verbs.md` §9. One axis is the six verbs, which grew from the four in that document. The other is the surfaces, what the harness is made of. Every component and every gap gets a place on both.

The table is a snapshot from 2026-07-15 and only shows the method. Each audit fills the cells from the live inventory (Mode 1, step 2); do not copy these.

| Verb ↓ / Surface → | context | tools | memory | permissions | orchestration | observability |
|--------------------|---------|-------|--------|-------------|---------------|---------------|
| **Afford** | context-injection hints | `mcp__codesight__query`; the active skill set | — | tool-availability grants | skill dispatch (Skill tool + SKILL.md routing) | — |
| **Inform** | CLAUDE.md, rules, code-style, golden-principles | codesight injection hook (names the tool) | engram read-side (`get-context`, recall) | — | SessionStart / prompt dispatchers | status line |
| **Constrain** | negative rules in instruction files | `write-guard` tool-restriction | `memory-write-hygiene.md` | permissions deny-list, git-safety-guard | phase gates, count-verification gates | — |
| **Verify** | — | codesight code-structure queries | — | — | coding-team audit loop, verification phases | lint-warning-enforcer, count gates |
| **Correct** | error enrichment | — | weekly-synthesis (memory repair) | — | bounded iteration, escalation | — |
| **Evolve** | self-evolving instructions | — | engram consolidation | — | Codex Learning Engine (v0.5, advisory), promotion flywheel, `graduated_checks.py` | believed-on/actually-off self-audit |

**Surfaces:** context is static knowledge put into the prompt. Tools are callable capabilities (MCP servers, skills, CLIs). Memory is state carried across turns and sessions. Permissions are allow and deny gates on actions. Orchestration decides which instruction, tool or hook fires. Observability is signals for inspection that do not gate the action.

**Verbs by position:** Inform comes before the model's action and shapes the input. Afford and Constrain set the bounds of what it can do. Verify and then Correct come after it. Evolve works on the harness itself.

**Empty cells are the roadmap.** `—` marks a cell that is really empty. An Afford gap is a missing grant, an Evolve gap means the harness cannot change itself. Gaps on the memory and observability surfaces are the ones a four-verb view misses.

**Coverage receipt.** Every entry of the harness-map inventory lands in exactly one cell. Compare the number of classified entries with the map's total and state both in the report. Putting the whole inventory into one cell and a dash in the rest is not coverage.

## Separation of Concerns

| Concern | You | `/prompt-craft` |
|---------|-----|-----------------|
| "We need a hook to enforce this" | Yes | No |
| "This SKILL.md has vague language" | No | Yes |
| "Should this rule be in CLAUDE.md or rules/?" | Yes | No |
| "CC will misinterpret this instruction" | No | Yes |
| "What's our maturity level?" | Yes | No |
| "This settings.json hook has wrong config" | Yes | No |
| "This prompt needs a clearer role" | No | Yes |
| "This feedback memory should become a hook" | Yes | No |

Note a problem with instruction text as "Refer to /prompt-craft", without working out the new wording.

## The Promotion Flywheel

**Failure → observation → prompt fix → hook promotion → structural constraint.** A feedback memory is a finished observation step. You judge whether its fix has gone far enough up this ladder:

| Level | What it gives |
|---|---|
| 1. Prompt text | Weakest: its effect drops as the context fills |
| 2. Path-specific rule | Loads only for matching files, and is still text |
| 3. PreToolUse or PostToolUse hook | Fires every time, whatever the agent thinks |
| 4. Permission deny rule | Absolute; a hook cannot override it |

**When to promote.** These counts are defined only here.

- Promote when a text rule has failed 5 or more times despite the current fix. That a rule could fail in theory is not a recurrence.
- Do not promote a fix that has held for 3 or more sessions without a recurrence. It is stable.
- Count only failures after the current fix was applied. If both seem to apply, stability wins, whatever happened before the fix.

**Consolidate first.** Prefer adding to an existing hook over a new one; `_lib/` has shared code for output, paths and config. A new hook file is justified only when no existing hook covers the domain.

**Correct and Evolve.** Correct fixes the run, Evolve fixes the harness. Level 4 needs Evolve: a harness that cannot change itself in response to its own telemetry is Level 3, however full its grid. See BB `agents/anthropic-dreaming-harness-self-evolution`, `agents/ahe-observability-driven-harness-evolution`, `agents/meta-harness-automated-harness-optimization`, `agents/self-evolution-ready-workflow-harnesses`, and KB Ch 36.

## KB Key Chapters

- **Ch 1** — Foundations: the original four verbs (the grid above replaces them), formal definition
- **Ch 3** — Instruction files: CLAUDE.md, rules, progressive disclosure
- **Ch 4** — Architectural constraints: hooks, sandboxing, tool restrictions
- **Ch 5** — Entropy management: drift detection, garbage collection, freshness
- **Ch 7** — Testing and verification: pre-completion checklists, eval pipelines
- **Ch 8** — Observability: status lines, behavioral metrics, health checks
- **Ch 22** — Maturity model: Levels 0-4, assessment checklist, progression roadmap
- **Ch 28** — Skills, hooks, workflows, specialized harnesses
- **Ch 29** — Advanced failure patterns
- **Ch 36** — Automated harness optimization: self-evolving instructions, graduated checks

For design work, also:

- BB `agents/reasoning-over-rules-constitution-design`: reasoning instead of piling up rules
- BB `agents/seventy-thirty-human-in-loop-approval-tiers`: approval by stakes and reversibility
- BB `agents/agent-maintenance-seven-surface-loop`: a maintenance loop over seven surfaces (job, diet, memory, tools, reach, proof, value). Those are not the six surfaces of the grid, and do not replace them.

## Mode 2: Hook Design Protocol

1. **Look for a hook that can absorb it.** List the hooks with `ls ~/.claude/hooks/*.py`, see whether one covers this domain (git safety, code quality, lifecycle), and check `_lib/` for code to reuse. If a small addition is enough, recommend that and not a new hook. A hook that runs through a dispatcher (`prompt-dispatcher.py`, `session-start-dispatcher.py`) is wired, not orphaned, and already reuses a shared mechanism.
2. **Classify the constraint** by verb and surface, and name the failure it prevents.
3. **Search the KB for prior art:** `engram search "<failure pattern>" --json`.
4. **Specify the hook:** type (PreToolUse, PostToolUse, UserPromptSubmit, SessionStart), matcher, input fields, decision logic, output (`allow`, `block` or a warning), error handling (default: let the action through), and the settings.json entry.
5. **Assess side effects.** Does it conflict with another hook, fire too broadly, or slow the pipeline?
6. **Design the escape hatch.** Every constraint has a documented override for legitimate exceptions.

Then check the design against the Ebook Consistency Gate and log its prediction, both below.

## Decision Observability

Every fix you recommend in an audit or design gets a prediction, logged before you hand the fix over. The next harness-map run can then show whether it worked, and nobody has to take it on trust. Small fixes need one too: they are the ones most often shipped on a hunch and never checked.

**How to log.** Free text inside shell quotes breaks at the first apostrophe or `$()`, so the JSON goes through a file:

1. Run `mktemp /tmp/decision-XXXXXX` and note the path it prints. Use a new file each time: anyone can write in `/tmp`, so a fixed name could be planted.
2. Write the JSON to that path with Bash. The quoted delimiter keeps the shell from changing the text:
   ```bash
   cat > <path> <<'DECISION_JSON'
   {"id": "...", "date": "..."}
   DECISION_JSON
   ```
3. In a new Bash call, run `python3 ~/.claude/bin/harness decisions --log "$(cat <path>)"`.

**Fields,** all required:

- `id`: short and unique, matching `^[A-Za-z0-9_-]+$` so that it is safe in a shell
- `date`: the day of logging
- `component`: the hook, rule, file or mechanism the fix changes
- `failure_evidence`: the failure or gap that was observed
- `root_cause`: why it happens, not only what happened
- `targeted_fix`: the specific change
- `predicted_impact`: the measurable effect. Where possible use the harness-map headline numbers, such as "always-loaded tokens −800" or "dup pairs 6→3", because the next map is compared with them.
- `verify_by_session`: when or how it will be checked, such as "next harness-map run"

The CLI does not check `date` and `verify_by_session`, so check them yourself. Without `verify_by_session` nobody knows when the prediction is due.

**Sharing a row.** At most 5 mechanical edits may share one prediction when each is in 1 file, is 20 lines or fewer, and changes no behaviour or logic. `targeted_fix` then lists the file and line of every edit. Sharing does not lower the review tier: harness edits are Medium at least.

**Secrets.** Keep secrets, tokens and credentials out of every field and every `--note`. The log is tracked in git and backed up remotely. Name the place instead, such as "the token in settings.json env".

`python3 ~/.claude/bin/harness decisions --pending` lists the predictions that still need a verdict.

## Assess Protocol

Place the current harness on the maturity ladders, with a score per dimension. The scores are the result; a level label alone does not say what to work on.

**Step 1: place it on two ladders,** and report both.

- Infrastructure, Levels 0-4: KB Ch 22, with the indicators in Mode 1 of the agent file.
- Specification: BB `agents/five-levels-vibe-coding-maturity`. A harness can be rich in infrastructure and poor in specification.

**Step 2: score the dimensions** of BB `agents/harness-quality-eval-rubric`. The rubric's own score (HQS) is the mean and standard deviation over 20 task runs. Assess does not run those tasks, so it gives no HQS and no per-task scores.

- Score Outcome Correctness, Tool Competence, Verification Discipline, Context Integrity and Economics from what can be read: the config, `harness metrics`, recent session and intervention data, and the harness-map file.
- Mark a dimension "requires behavioral eval" only if it cannot be judged without task runs. That is usually Autonomy and Recovery Behavior. Marking all of them that way is not an assessment.
- If the rubric file is out of reach, score what the evidence supports and report the gap. Report BLOCKED only when no evidence at all can be reached.

**Step 3: judge the amount of steering against the model in use.** Stacks of named excuses, negative rules and repeated triggers may help one model and only slow down another, so the same text scores differently.

- Take the model from `config.model` in the newest `~/Documents/obsidian-vault/AI/output/harness-map-*.json` by filename date. If none is from the last 7 days, read it from `~/.claude/settings.json`.
- Say in the assessment which model you judged against. The map has no effort setting; do not wait for one.

**Step 4: separate core from overlay.** Core holds for any model in scope. Overlay, such as stacks of named excuses, was written for one model and can be scaled down for another.

**Step 5: apply the Evolve test.** Level 4 needs shown self-modification driven by the harness's own telemetry: promotions that happened, the Codex Learning Engine acting, a believed-on/actually-off audit that closed its loop. A full grid without that is Level 3.

## Verify Protocol

Give a verdict on earlier predictions, from evidence.

1. **List them:** `python3 ~/.claude/bin/harness decisions --pending`.
2. **Gather evidence** for each `predicted_impact`:
   - `python3 ~/.claude/bin/harness metrics` for trends
   - `python3 ~/.claude/bin/harness verify --attribution` to tie a change to the edited component
   - `git log` and `git diff` of the file the fix changed
   - the headline numbers of the next harness-map run
3. **Compare** the evidence with the prediction: `verified` if it confirms the effect, `refuted` if it contradicts it.
4. **Record the verdict.** Write the note to a new file from `mktemp /tmp/verify-note-XXXXXX`, in the same way as a prediction. Then, in a new Bash call, run `python3 ~/.claude/bin/harness decisions --verify "<id>" --status verified|refuted --note "$(cat <path>)"`. The id must match `^[A-Za-z0-9_-]+$`. The note names the evidence behind the verdict.
5. **Leave it pending when the evidence does not settle it.** Do not run `--verify`; give the reason in your report, because the CLI attaches a note only to a verdict. A guessed verdict destroys what the prediction is for. Report a prediction that is past its `verify_by_session` as OVERDUE, so that stalled ones are seen.

There is no automatic check against failure data per component yet, so the sources in step 2 are what a verdict rests on.

## Ebook Consistency Gate

Check every proposed fix against these five principles before you hand it over. If it violates one, redesign it first. A principle applies until you can say specifically why it does not, and a quick fix is no exception: one that breaks a principle takes longer to undo than the problem it solved.

1. **Channeling over blocking** (Case 30). Does the fix make the right path easier, or does it add a block the agent will route around? For a new block, regex or pattern match, ask whether another method gets past it. If so, redesign it as channeling or resilience.
2. **No hook accumulation** (Case 39, moratorium). A new hook file has to pass the pre-creation gate in the agent file: absorption, sufficiency, cost. Adding a check to an existing hook is maintenance.
3. **Verify over Constrain when there are many ways to attack** (Case 45). Blocking methods one by one never ends. Detect the anomaly instead.
4. **Friction is a signal** (Cases 30 and 40). If a rule keeps being bypassed, its cost may be the problem. Ask whether the overhead is worth what it catches before you add enforcement.
5. **Definition of done** (Case 40). If the harness already meets its acceptance criteria, the fix is maintenance, and during the moratorium maintenance needs a justification.
