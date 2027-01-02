# Writing Rules for Instruction Files

> Loaded from `skills/prompt-craft/SKILL.md`, by Create step 4, Diagnose and Audit. Return there after reading.

This is the only home of the writing rules. They are also what `PROMPT_CRAFT_ADVISORY` on a task means. Where another file words one of them differently, this file is right.

In short: say what is wanted and why, once. State a real limit once, exactly, with its reason.

## 1. Put the wanted behaviour first

In a conditional, name the normal path first and the exception second. The first path reads as the default.

```markdown
# The exception reads as the default
If the change is Trivial, skip the QA review. Otherwise, run it.

# The wanted path reads as the default
Run the QA review on the whole diff. Skip it only at tier Trivial (`phases/task-weight.md`).
```

## 2. Name tools exactly

Write the tool's own name and the parameters that matter. "Dispatch a worker" leaves the choice of tool to the reader.

```markdown
# Leaves the tool open
Get someone to review the diff.

# Names it
Send the diff to a reviewer with the Agent tool: Agent({ subagent_type: "Coding Team Spec Reviewer", prompt }).
```

Check that the tool exists in a session before you name it. An instruction that depends on a tool that does not exist cannot be followed, and nothing reports the failure. `Agent`, `SendMessage`, `Bash`, `Read`, `Edit` and `Write` exist.

## 3. State a real limit once, exactly, with its reason

A real limit is something that must not happen: lost work, a skipped gate, a leaked secret. Say exactly what it covers, why, and what to do instead. For everything else, say what to do and leave the prohibition out.

```markdown
# Loud, and still unclear about what is allowed
NEVER retry a failed tool! You MUST NOT keep retrying. This is CRITICAL.

# Exact, with the reason and the alternative
Retry a failed codesight call once. If it fails again, use Grep and Read for the rest of the session: a server that is down stays down, and endless retries have crashed sessions.
```

Capitals, "MUST" and "CRITICAL" do not make a limit clearer. Keep the limit when you drop the shouting. One that appears in several places gets one home, and the other places point to it.

## 4. Give the number that was decided

Where a threshold was decided, write it: "at most 2 rounds", "20 lines or fewer". Where none was, describe the condition in words. An invented number looks like a decision somebody made.

## 5. One plain line on the role

Say what the agent does and where its work ends. One or two sentences are enough. A list of roles it does not have adds length, not clarity.

```markdown
You review one finished task. You report what you find; someone else decides what is fixed and fixes it.
```

## 6. Give the reason for the rule

A reader who knows why a rule exists can apply it to a case the rule does not mention. Do not list imagined excuses and argue with them: give the reason, and if there are real exceptions, name them exactly.

```markdown
# Argues with an excuse
Known rationalization: "this edit is too small for /coding-team". That thought is the signal to use it.

# Gives the reason
Use /coding-team for a one-line change to an instruction file too: one line there changes how every agent behaves.
```

## 7. Use a table for routing

When a decision has a fixed set of inputs and outcomes, such as a failure type and the action for it, use a table. Each case can then be found without reading the others.

## 8. Put what matters first, and load detail when it is needed

Put the rules that apply every time at the top. Move what is needed only in rare situations to its own file, and name that file at the step that needs it. Every loaded line costs context, whether or not it is used.

## 9. Reuse a block that exists

For a problem that several agents share, such as a failed MCP tool or a list that has to be finished, use the block in `~/.claude/skills/coding-team/skills/prompt-craft/patterns-catalog.md`. Agents that share a problem then follow the same rule.
