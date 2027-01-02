# Memory Nudge

> Loaded from `phases/completion-reference.md`, after the decision log. Go back to the records step in `phases/completion.md` when it is done.

Save what this session learned, so that the next one does not have to find it out again. There are three outputs: facts about this project, patterns that hold across projects, and an episode in the vault.

Run this at final tier Small, Medium and Large. Skip it at Trivial, where there is nothing to learn from, unless the user asks for it ("run memory nudge", "save session learnings").

Write without asking first. These files are easy to change, and step 4 shows the user what was written.

## 1. Facts about this project

Look for what the session found out about the codebase: schema shapes, auth patterns, API contracts, module boundaries, configuration quirks, performance.

Read `docs/team-memory.md` in the worktree that has the feature branch checked out, and add what is not there yet. If the file does not exist, create it with the Write tool:

````markdown
# Team Memory

> Auto-maintained by coding-team. Reviewed by human.
> Max 10 entries per section. When full, oldest entries rotate to docs/team-memory-archive.md.

## Codebase Facts
- [fact]: [context/evidence] (discovered YYYY-MM-DD)

## Known Landmines
- [landmine]: [why it's dangerous] (discovered YYYY-MM-DD)

## Project Patterns
- [pattern]: [when it applies] (discovered YYYY-MM-DD)
````

**A section holds at most 10 entries.** To add one to a full section, first move its oldest entry to `docs/team-memory-archive.md`, with `[archived YYYY-MM-DD]` in front. Move it and do not delete it: an old fact can matter again.

## 2. Patterns across projects

Look at "Recurring patterns" in the completion summary. A pattern belongs here if it appeared in 2 or more sessions, or clearly holds everywhere, such as "migration PRs always need schema DDL verification". What is specific to this project belongs in step 1.

Read `~/.claude/skills/coding-team/memory/patterns.md` and add what is not there yet. If the file does not exist, create it:

````markdown
---
name: Cross-project recurring patterns
description: Patterns discovered across multiple projects that inform future design and review — auto-maintained by completion phase
type: feedback
---

# Recurring Patterns

- [pattern]: [evidence from N projects] (first seen YYYY-MM-DD)
````

## 3. The episode in the vault

Write it to `~/Documents/obsidian-vault/AI/context/patterns/episodes/YYYY-MM-DD-<feature-slug>.md`:

````markdown
# Episode: <Feature Name> (YYYY-MM-DD)
> Part of [[coding-team-episodes]]

**Project:** <project name>
**Branch:** `<branch>`
**Scope:** <1-2 sentence description of what was built/fixed>

## What Happened
- <key event 1 — what was attempted, what was found>
- <key event 2>
- <key event 3>

## Decisions Made
- <decision>: <rationale>

## Patterns Discovered
- <pattern>: <when it applies>

## What Would Help Next Time
- <improvement or thing to check earlier>

## Related
- [[<previous related episode if any>]]
````

Describe the pattern behind what happened, not only its surface. Later sessions find an episode by searching for a similar situation, and the details will be different then.

- Hard to find again: "Fixed bug in edges.explanation route"
- Easy to find: "Code referenced database schema columns that didn't exist yet — discovered when route handler queried a column added in a migration that hadn't been applied"

## 4. Show what was written

Print this, with the real paths, so that the user can change or delete an entry:

```
## Memory Nudge

**Codebase facts** (docs/team-memory.md):
- [fact 1]

**Cross-project patterns** (<path>):
- [pattern 1], or "None"

**Episode** (<path>):
- [title and a one-line summary]
```
