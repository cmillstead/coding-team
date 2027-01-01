# Decision Log and Memory

> Loaded from `phases/completion.md`, at its records step, at final tier Small, Medium and Large. Go back there when both parts are done.

## Decision log

Records live in one place: `memory/decisions/` in the project repo. Resumed sessions look for them there.

Ask the user:

> Were any architectural or design decisions made during this feature? (e.g., "chose X over Y because Z", "this API uses polling not webhooks because...", "we keep the old table for backward compat until...")
>
> If yes, I'll write a decision record to `memory/decisions/`.

Write each decision the user gives you to `memory/decisions/YYYY-MM-DD-<slug>.md` with the Write tool:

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

Record only what the user names. The log holds what people know about their reasons, and a decision you inferred would look just as certain. If there is none, go on.

## Memory

Read `phases/memory-nudge.md` and follow it.
