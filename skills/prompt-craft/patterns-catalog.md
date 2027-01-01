# Prompt-Craft Patterns Catalog

> Loaded from `skills/prompt-craft/SKILL.md` (Create step 6 and Audit) and from `skills/prompt-craft/language-rules.md` rule 9.

Blocks and checks for problems that several agents share. Use them when writing or auditing agent definitions (`agents/*.md`), phase files (`phases/*.md`) and skills (`skills/*/SKILL.md`). How to word anything else is in `~/.claude/skills/coding-team/skills/prompt-craft/language-rules.md`.

---

## 1. Enumerated Item Completion

**When:** An agent works through a list: findings, files to change, tests to write.

**Problem:** Agents have processed about half of a list and then reported DONE.

**Template:**
```
Process all N items listed below, each one individually. In your report, give:
- Items assigned: N
- Items completed: [count]
- Items skipped: [count, with the reason for each]

The orchestrator compares your count with the assignment, because a list that is half done looks the same as a finished one until someone counts.
```

**Example:** `agents/ct-implementer.md`, section "Enumerated Item Completion".

---

## 2. A Limit Comes With an Alternative

**When:** You state something that must not happen.

**Problem:** A limit on its own leaves the agent stuck, or has it invent a workaround that may be worse.

**Template:**
```
Do not [action], because [reason]. Instead, [what to do].
```

**Example:** `reference/finding-integrity.md`, section "When You Cannot Complete the Review (BLOCKED)": do not guess or return an empty report; report BLOCKED and say what you need.

---

## 3. Finding Integrity Block

**When:** A read-only agent reviews work.

**Problem:** Reviewers have left out defects because they were there before the change.

**Template:**
```
Read `~/.claude/reference/finding-integrity.md` before you start.
```

That file holds the rule: report every defect, and label whether this task introduced it. Its age does not decide whether it is reported.

**Example:** `agents/ct-spec-reviewer.md`, section "Your brief".

---

## 4. MCP Resilience Block

**When:** An agent has MCP tools (codesight, engram).

**Problem:** Agents have retried failed MCP tools without end and crashed the session.

**Template:**
```
If a [server] call fails with a connection error, a timeout or an API error, retry it once. If it fails again, treat the tool as unavailable for the rest of the session and use [fallback tools] for the same check.
```

**Example:** `reference/mcp-resilience.md` for all MCP tools, and `reference/codesight-fallback.md` for codesight.

---

## 5. The Whole List Is in Scope

**When:** An agent is asked to fix or plan a list of findings, scan results or audit items.

**Problem:** Agents have proposed only the critical items, and the rest were dropped without anyone deciding that.

**Template:**
```
Your work covers every finding in the list, at every severity. Severity sets the order, P1 first. Give each finding an outcome: fixed, deferred by the user, or false positive with the reason. Only the user can take a finding out of scope, because one that is quietly left out is not looked at again.
```

**Example:** `agents/ct-harness-engineer.md`, section "Completionist Identity".

---

## 6. Cross-Agent Propagation Checklist

**When:** After writing or changing any agent prompt.

**Problem:** A fix in one agent does not reach the others that face the same problem (Case 16).

**Check:**
1. Does another agent (`agents/*.md`) face the same problem?
2. If so, does it have the same protection?
3. Look at least at these: MCP resilience, finding integrity, enumerated completion, the `tools:` list.

**Example:** Case 16: the fix in `agents/ct-implementer.md` for defects dismissed as "pre-existing" had to be made in every reviewer as well.

---

## 7. How Long a File May Be

**When:** Deciding whether text belongs in a file or in an on-demand file next to it.

**Limits that are enforced:** `hooks/write-guard.py` blocks a SKILL.md longer than its `SKILL_MD_MAX_LINES`. `hooks/tests/test_agent_smoke.py` fails an agent file longer than its `MAX_LINES`.

**Below those limits:** length is a cost, because every loaded line takes context. Move a section out when only some runs need it, and name the new file at the step that needs it.

**Example:** `agents/reference/implementer-reference.md` holds what `agents/ct-implementer.md` needs only in some tasks.

---

## 8. Keep Required Items Together

**When:** Auditing an agent prompt or skill file.

**Problem:** Required items in a separate "Additional" or "Advisory" section are treated as optional (Case 9).

**Look for:**
- Sections named "Additional", "Optional", "Advisory" or "Nice to Have"
- Required items placed after the main protocol, under their own heading
- Tool lists split into "Primary" and "Secondary"

**Fix:** Put everything that is required in the same block.

**Example:** Case 9: tools in a separate "Additional Tools" section were never used.

---

## 9. The Role Line

**When:** Writing the opening of an agent prompt.

**Problem:** An agent that does not know where its work ends drifts into the next role: a reviewer starts fixing.

**Template:**
```
You are the [role] on the coding team. You [main responsibility]. [Where the work ends, and who takes over there.]
```

A limit on what the agent can do belongs in its `tools:` list. An agent cannot call a tool that the list leaves out.

**Example:** the opening paragraph of `agents/ct-spec-reviewer.md`.
