# Decision Log and Memory

> Loaded from `phases/completion.md`, at its records step, at final tier Small, Medium and Large. Go back there when both parts are done.

## Decision log

Records live in one place: `memory/decisions/`, in the worktree that has the feature branch checked out. They reach the base branch with the merge, and resumed sessions look for them there.

The user was asked about decisions together with the four options, in step 3 of `phases/completion.md`. Do not ask again. If the answer names none, go on with "Memory" below.

Write each decision the user gave you to `memory/decisions/YYYY-MM-DD-<slug>.md` with the Write tool:

```markdown
---
name: [decision title]
description: [one-line summary]
type: project
---

## Context
[What situation prompted this decision]

## Decision
[What was chosen]

## Alternatives Considered
- [Alternative] — rejected because [reason]

## Constraints
[Organizational, technical, or relationship factors]

## Consequences
[What would break if reversed without understanding why]
```

Record only what the user names. The log holds what people know about their reasons, and a decision you inferred would look just as certain.

## Memory

Read `phases/memory-nudge.md` and follow it.
