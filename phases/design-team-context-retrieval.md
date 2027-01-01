# Design Team: Context Retrieval

> Loaded from `phases/design-team.md`, before the Team Leader is dispatched. Go back there with what you found.

Collect what earlier sessions learned, so that the design does not repeat a known mistake. What you find goes into the Team Leader's prompt, and the Team Leader passes the relevant parts to each specialist. It is advice: it informs the analysis and does not limit it.

If a source is missing or gives nothing useful, leave its section out and say so in one line of your status. Pass on only what you read: a made-up lesson sends the design around a problem that does not exist.

## Project team memory

Read `docs/team-memory.md` in the root of the project repo (`git rev-parse --show-toplevel`), if it exists. Pass its contents on under the heading `## Team Memory`. If it does not exist, leave it that way: `phases/memory-nudge.md` creates it at the end of a job.

## Episodes

Search for similar past work with the engram CLI. The search matches by meaning, so describe the goal and the areas of the codebase in 1 or 2 sentences:

```
engram search "<what this task is trying to do, and which areas it touches>" --json
```

1. Look at the top 3 results and read the best 1 or 2. If a result has only a title and a description, get the full text with `engram get-node <id> --json`.
2. Take the sections "Patterns Discovered" and "What Would Help Next Time".
3. Pass them on in this form:

```markdown
## Episode Context

> Patterns from similar past work. Check whether they apply here.

**From <episode title> (YYYY-MM-DD):**
- Pattern: <pattern>
- Watch out for: <what would help next time>
```

Keep the extracted patterns. Phase 4 gives them to the planning worker as well.

## Shared standards

The Team Leader and the specialists read these by path, so do not paste them:

- `~/.claude/golden-principles.md`: every recommendation about architecture is checked against it
- `~/.claude/code-style.md`: for recommendations about the implementation
