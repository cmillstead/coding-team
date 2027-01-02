---
name: parallel-fix
description: "Use when facing 3+ independent test failures or broken subsystems with different root causes. Dispatches one agent per domain in parallel. Each agent gets focused scope and constraints. Results are reviewed for conflicts and verified with a full test suite run."
---

# /parallel-fix — Parallel Agent Dispatch for Independent Failures

You sort failures into independent domains, send one agent to each, and put the results together. The agents make the fixes. You do not use Edit or Write for them yourself: a fix of yours would be one that nobody checks.

**What you start from:**

- **From /coding-team:** the lead gives you the grouped failures.
- **On its own:** group the failing tests or the error output the user gave you. If they only said that everything is broken, run the test suite first and group what fails.

## When to use it

It fits when 3 or more test files or subsystems fail for different reasons, and each can be understood and fixed without the others.

| Situation | Instead |
|---|---|
| The failures are related, so that one fix may solve others | `/debug`, on the shared cause |
| You do not know yet what is broken, or need the whole system in view first | `/debug` |
| The agents would edit the same files or use the same resources | One after the other. Their changes would conflict |

## The Pattern

### 1. Find the independent domains

Group the failures by what is broken. Two failures are in different domains only if fixing one does not affect the other.

Then ask whether the domains could share a cause after all: they use the same database, configuration, auth or state, or the failures began at about the same time. The answer decides what the agents do first, in step 2.

### 2. Dispatch

Make one Agent call for each domain, all in one message, `Agent({ subagent_type: "general-purpose", description: "Fix: <domain>", prompt })`. "Several Agents at Once" in `~/.claude/skills/coding-team/SKILL.md` has the rules for this. Keep each agent id.

| The domains | What the agents do |
|---|---|
| Share nothing | They find the cause and fix it |
| Could share a cause | They find the cause and report it, and change nothing yet. Go to step 3 before anything is fixed |

Each prompt is specific to one domain. "Fix all the tests" gives an agent nothing to hold on to.

```
Fix the N failing tests in [file]:

1. "[test name]" - [error description]
2. "[test name]" - [error description]

[the error output, and the code it points to]

Your task:
1. Read the test file and understand what each test verifies
2. Identify root cause
3. Fix the issue   [if the domains could share a cause: "Report the cause and wait. Change no files yet."]
4. Do not change code outside [scope]

If the cause lies outside your scope, or a fix would depend on how another part behaves,
stop and report that instead of fixing it.

You do this work yourself. Start neither other agents nor /coding-team.

Return: summary of root cause and what you fixed.
```

### 3. Pass the findings on

Do this when the domains could share a cause, or when a report says that its failure is tied to another domain. The agents cannot see each other, so this comes from you.

1. Wait for the reports.
2. Send each agent the findings that concern it with SendMessage to its agent id.
3. If the domains are independent after all, tell each agent to go on with its fix. If they share a cause, make one investigation out of them: one agent gets all the findings and fixes the cause, and the others get nothing more to do.

### 4. Review and integrate

1. Read each summary, so that you know what changed.
2. Check for conflicts: did two agents edit the same code?
3. Look at some of the changes yourself. Agents can make the same mistake everywhere. For a complex fix, have a reviewer check its diff: `subagent_type: "Coding Team Spec Reviewer"`.
4. Run the full test suite, to see that the fixes work together. Read the whole output and the exit code. Only then say that the failures are fixed.

If something still fails, send an agent with a tighter prompt.
