---
name: prompt-craft
description: "Write or audit Claude Code SKILL.md files, CLAUDE.md instructions, and agent prompt templates: wanted behavior first, exact tool names, limits with their reasons, decided thresholds. Also diagnoses CC behavioral issues ('CC keeps doing X', 'CC ignores my instructions'). Not for general LLM API prompts (system prompts, few-shot, structured output)."
---

# /prompt-craft — Skill & Prompt Engineering

When invoked standalone:
- Create a new skill: start at **Create**
- Fix a behavioral issue ("CC keeps doing X"): start at **Diagnose**
- Improve an existing skill or prompt: start at **Audit**

When invoked from /coding-team Phase 2: the Team Leader provides scope. Read `~/.claude/skills/coding-team/skills/prompt-craft/phase2-worker.md` for the Phase 2 lens.

---

## Create — New Skill from Scratch

### 1. Clarify purpose
- What specific behavior should this skill produce?
- When should CC invoke it, and when not?
- Standalone skill or pipeline phase? Context budget?

### 2. Write frontmatter

The `description` field controls when CC invokes the skill:
- Start with "Use when...", because CC matches the request against this text
- Include trigger phrases, and the cases it is not for
- Be specific: "Use when investigating a bug or test failure", not "Use for code tasks"
- Keep it to 3 sentences or fewer

```yaml
---
name: skill-name
description: "Use when [trigger]. [What it does]. [Do not use for...]."
---
```

### 3. Write the body

Structure: **Role** (one line) → **Standalone preamble** (how to start when invoked directly rather than from the pipeline) → **Core protocol** (the steps) → **Decision points** (if/then routing) → **Limits** (what must not happen, and why) → **Verification** (how to confirm the result).

### 4. Language rules

Read `~/.claude/skills/coding-team/skills/prompt-craft/language-rules.md` and apply it. It is the only home of the writing rules.

### 5. Test the skill

Evaluate with the audit checklist (see Audit section below).

### 6. Agent template

1. Frontmatter, with a `tools:` list  2. Role line  3. What the brief contains  4. Core protocol  5. Code intelligence table  6. MCP resilience block  7. Project-specific criteria slot  8. Calibration  9. When the work cannot be completed  10. Finding integrity (agents that review)  11. Output format

List the agent's tools by name. A `ct-*` agent leaves out the Agent and Skill tools, so it cannot start the pipeline again from inside. An agent file without a `tools:` list inherits every tool.

`~/.claude/skills/coding-team/skills/prompt-craft/patterns-catalog.md` has the blocks for steps 2, 6 and 10.

---

## Diagnose — Why CC Isn't Following Instructions

When a user reports "CC keeps doing X instead of Y":

### Step 1: Identify the instruction
Find the exact line that should produce behavior Y. If it doesn't exist, the fix is adding it.

### Step 2: Check the wording

Read `~/.claude/skills/coding-team/skills/prompt-craft/language-rules.md`, then look up the symptom:

| Symptom | Fix |
|---|---|
| CC uses the wrong tool | Name the correct tool with its exact syntax; put it first in conditionals |
| CC skips a step | Make it a numbered step at the point where it is needed, say what goes wrong without it, and ask for its result in the output |
| CC does the opposite | Put the wanted behavior first and the exception second |
| CC half-follows instructions | Separate the steps from the background text; keep each reason to a clause next to its rule |
| CC follows the spirit but not the letter | Replace "consider" and "try to" with a plain instruction, and say why the exact form matters |
| CC ignores instructions late in a conversation | Shorten the skill and move detail to a file that is read at the step that needs it |
| CC writes code when it should delegate | Say in the role line who writes the code, and name the Agent tool as the way to send the work |
| CC makes exceptions to a rule | Give the reason for the rule. If there are real exceptions, name them exactly |
| CC dismisses background task output | Make reading the output a step of its own, before the step that judges it |
| CC keeps finding ways around a rule | Check that the rule is needed and its reason is stated. If it is a real limit, have a `tools:` list or an existing hook enforce it; ask the user before adding a hook |
| CC freezes after a prohibition | Say what to do instead |
| CC processes some list items but not all | State the item count at dispatch, ask for the count in the report, and have the orchestrator compare them |

### Step 3: Check competing instructions
- Does another skill or CLAUDE.md give conflicting guidance?
- Does the main SKILL.md say one thing but a phase file say another?
- Does a prompt template override the skill's instructions?

### Step 4: Propose fix

Prefer, in this order: 1. **Remove or correct a conflicting instruction** 2. **Put the wanted behavior first** 3. **Give the reason** 4. **Use a decision table** 5. **State the limit exactly**, if it is a real one 6. **Restructure the content**, which costs the most

Change the line that is there rather than adding a second, louder one.

### Step 5: Write a memory file

If recurring, create `memory/feedback-<slug>.md` with: what CC does wrong, why (root cause), how to apply (the fix as an instruction).

### Step 6: Verify the fix held
In the next session: did the agent follow the instruction? If it held, note that in the memory file. If not, try the next fix in the order of Step 4.

---

## Audit — Evaluate an Existing Skill or Prompt

Read the file completely and read `~/.claude/skills/coding-team/skills/prompt-craft/language-rules.md`, then evaluate. For the standard blocks, see `~/.claude/skills/coding-team/skills/prompt-craft/patterns-catalog.md`.

### Behavioral alignment
- [ ] Frontmatter `description` accurately describes triggers? No false positives/negatives?
- [ ] Wanted behavior stated first in every conditional?
- [ ] Tool names exact, and do the tools exist?
- [ ] Each real limit stated once, exactly, with its reason and what to do instead?
- [ ] Role given in one plain line?

### Context efficiency
- [ ] Sections that only some runs need moved to on-demand files?
- [ ] Rules that apply every time near the top?

### Clarity for CC
- [ ] Decided thresholds given as numbers, and none invented?
- [ ] Decision points have explicit routing (tables/if-then)?
- [ ] Steps easy to tell apart from background text?

### Standard blocks
- [ ] Agents that work through a list: count asked for and compared?
- [ ] Agents that review: finding integrity, and what to do when the review cannot be completed?
- [ ] Escalation paths explicit (BLOCKED, NEEDS_CONTEXT)?
- [ ] Within the line limits in `~/.claude/skills/coding-team/skills/prompt-craft/patterns-catalog.md` section 7?

### Prompt template quality (agent/prompt template files)
- [ ] Full context provided? Output format specified? Failure handling?
- [ ] `tools:` list present, and only what the agent needs?

### Report format

Read ~/.claude/reference/user-facing-translation.md before writing this report to the user.

```
AUDIT: [skill/prompt name]
PASS: [what's working well]
ISSUES: [severity] [issue]: [current text] -> [suggested fix]
CONTEXT: Current N lines, Recommended N lines (move X to on-demand)
```
