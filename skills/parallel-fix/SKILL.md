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

First record `git status --porcelain`. If it shows uncommitted work, that was there before the agents, and staging a file by name in step 4 would put it into a fix commit. Ask the user before you dispatch:

1. You commit their work first, in a commit of its own. If the commit guard refuses because tests still fail, ask them to commit it themselves.
2. Everything stays uncommitted, the fixes too. The reviewer is then skipped, because it sees only commits.

Make one Agent call for each domain, all in one message, `Agent({ subagent_type: "general-purpose", description: "Fix: <domain>", prompt })`. "Several Agents at Once" in `~/.claude/skills/coding-team/SKILL.md` has the rules for this. Keep each agent id.

| The domains | What the agents do |
|---|---|
| Share nothing | They find the cause and fix it |
| Could share a cause | They find the cause and report it, and change nothing yet. Go to step 3 before anything is fixed |

Each prompt is specific to one domain. "Fix all the tests" gives an agent nothing to hold on to.

```
[first line]

1. "[test name]" - [error description]
2. "[test name]" - [error description]

[the error output, and the code it points to]

Your task:
1. Read the test file and understand what each test verifies
2. Identify root cause
3. [third step]

If the cause lies outside your scope, or a fix would depend on how another part behaves,
stop and report that instead of fixing it.

You do this work yourself. Start neither other agents nor /coding-team. Do not commit.

[last line]
```

| Part | They share nothing | They could share a cause |
|---|---|---|
| First line | Fix the N failing tests in [file]: | Find out why these N tests in [file] fail. Do not fix them yet: |
| Third step | Fix the issue. Do not change code outside [scope] | Change no files |
| Last line | Return: summary of root cause and what you fixed. | Return: the root cause with your evidence, and what a fix would have to change. |

### 3. Pass the findings on

Do this when the domains could share a cause, or when a report says that its failure is tied to another domain. The agents cannot see each other, so this comes from you.

1. Wait for the reports.
2. Send each agent the findings that concern it with SendMessage to its agent id.
3. Send the order to fix, which replaces the one in the first prompt:
   - **The domains are independent after all:** each agent fixes its own cause, changes nothing outside [scope], and returns what it fixed.
   - **They share a cause:** one agent fixes it. Send it all the findings and its new scope, which is the place where the cause lies, and say that the scope in its first prompt no longer applies. The others get nothing more to do.

### 4. Review and integrate

1. Read each summary, so that you know what changed.
2. Check for conflicts: did two agents edit the same code? Look at some of the changes yourself as well. Agents can make the same mistake everywhere.
3. Run the full test suite and the linter, to see that the fixes work together. Read the whole output and the exit codes. The commit guard wants both to have passed.
4. **You commit,** one commit for each domain, with its files staged by name. The agents share one checkout, so commits of their own would get in each other's way. On main or master, create a branch first. If the user chose in step 2 that everything stays uncommitted, skip this item and the next, and tell them that no reviewer checked the fixes.
5. For a complex fix, have a reviewer check the commit: `subagent_type: "Coding Team Spec Reviewer"`. It sees only what is committed, and it reports BLOCKED without a task text or a commit range. The brief carries the task text you gave the agent, the agent's report, the repo path, the commit range (`<commit>^..<commit>`), and a scratch path: a new, empty directory outside the repo. Send an agent to fix the real defects it finds, then run the suite and the linter and commit again.

Say that the failures are fixed only after the last full run was green.

If something still fails, send an agent with a tighter prompt.
