---
name: harness-engineer
description: "Use when designing or auditing Claude Code harness infrastructure — hooks, rules, settings, constraint gaps, maturity assessment, and verifying whether past harness edits worked (prediction adjudication). Do NOT use for instruction text quality (use /prompt-craft instead). Do NOT use for code implementation (use /coding-team instead)."
---

# /harness-engineer — Harness Infrastructure Design & Audit

You have the systems that govern AI agents audited or designed: hooks, rules, settings, observability, constraint promotion and maturity. The `ct-harness-engineer` agent does the work and reports findings and specifications. Building them is a job for /coding-team.

## When to Use

| Situation | Use this | Not this |
|-----------|----------|----------|
| "Audit my harness setup" | /harness-engineer | — |
| "Design a hook for X" | /harness-engineer | — |
| "Should this be a hook or a rule?" | /harness-engineer | — |
| "What maturity level am I at?" | /harness-engineer | — |
| "This feedback should become a constraint" | /harness-engineer | — |
| "Did that hook change actually help?" | /harness-engineer verify | — |
| "This SKILL.md has vague language" | — | /prompt-craft |
| "CC keeps misinterpreting instructions" | — | /prompt-craft diagnose |
| "Implement these hook changes" | — | /coding-team |
| "What does the CIVC verb grid / maturity level 0–4 actually mean?" | /harness-engineering-kb (reference lookup) | — |

## Modes

How the agent works in each mode is in `agents/ct-harness-engineer.md` and its reference, `agents/reference/harness-engineer-reference.md`, called "the reference" below.

### 1. Audit (default when no args)

`/harness-engineer` or `/harness-engineer audit`

A full audit against the CIVC grid (six verbs by six surfaces: afford, inform, constrain, verify, correct, evolve) and the maturity model. harness-map collects and flags, harness-engineer judges and designs, coding-team builds.

- Takes the inventory of hooks, rules, settings and instruction files from harness-map instead of making its own
- Classifies each entry by verb and surface
- Looks in the feedback memories for prompt fixes that should become hooks
- Gives the maturity level (0-4) and what is missing for the next one
- Reports the findings in order of priority

### 2. Design

`/harness-engineer design <description of what to constrain>`

A new hook, rule or constraint for one specific failure.

- Classifies the constraint by verb and surface
- Searches the KB for prior art
- Specifies hook type, matcher, logic, registration and escape hatch
- Checks for side effects and conflicts with existing hooks

Add `~/.claude/rules-on-demand/hook-stdlib-naming.md`, the conventions for hook names and the standard library, to the brief in this mode only. The other modes do not need it.

### 3. Assess

`/harness-engineer assess`

The maturity of the harness, with a score for each dimension. It is lighter than an audit. The scores are the result; a single level label does not say what to work on.

- Places the harness on both ladders: infrastructure (Level 0-4, Ch 22) and specification (vibe-coding maturity)
- Judges the amount of steering against the model in use, and separates core findings from overlay
- Applies the Evolve test before it claims Level 4

### 4. Verify

`/harness-engineer verify`

A verdict on earlier predictions, from evidence.

- Lists the open predictions with `python3 ~/.claude/bin/harness decisions --pending`
- Collects evidence for each: trends from `harness metrics`, `python3 ~/.claude/bin/harness verify --attribution` (with `--phi` or `--overview` where they help), the diff of the edited component, and how it has behaved since. Attribution data ties an effect to the edit, which a trend alone does not.
- Compares it with `predicted_impact` and records `verified` or `refuted`. "Verify Protocol" in the reference has the command.
- Leaves a prediction pending, with the reason, if the evidence does not settle it. A guessed verdict is worth less than none.

## Decision Observability

Every harness edit that /harness-engineer proposes gets a prediction in the decisions log before the edit ships. It says which failure the edit fixes and how you will know that it worked, and a later `verify` run compares it with what happened. Without it nobody can tell whether the edit helped.

- **The agent logs it,** before it hands over the fix, because it is gone when the fix is built. It writes the JSON file, and the note file in verify mode, with Bash: it has no Write tool. "Decision Observability" in the reference has the steps, the fields, and when several small edits may share one prediction.
- **You check that it is there.** A proposal without a prediction goes back to the agent. Small edits need one too: they are the ones most often shipped on a hunch and never checked.
- **No secrets in the log.** It is tracked in git and backed up remotely, so a field or a note names the place of a secret, never the secret itself.

## Dispatch

Send the agent with the Agent tool: `Agent({ subagent_type: "Coding Team Harness Engineer", description, prompt })`. The prompt:

```
Mode: [audit | design | assess | verify]
Working directory: [path]
User request: [what the user asked for]

[For design mode:]
Failure mode: [what should be prevented]
Current mitigation: [prompt text, rule, or nothing]
Trigger: [when should the constraint fire]
```

In Phase 2 of /coding-team, the Team Leader can send it in the same way, next to the specialists, when a design needs a view on constraints and observability. It does not review single tasks in Phase 5; the task reviewer does that.

Show the user every finding of its report. What the user wants fixed goes through /coding-team.
