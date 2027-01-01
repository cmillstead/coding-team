# Planning Reference: Looking at the Codebase

> Loaded from `phases/planning.md`, by the planning worker, before it divides the work into tasks. Go back there when you know the code.

A plan names files, functions and commands. Look each of them up, because a name from memory sends the implementer to something that does not exist.

Operations of `mcp__codesight__query`:

| Operation | What it tells you |
|---|---|
| `get-file-tree` | The layout of the repo, and where new code belongs |
| `get-repo-outline` | The key symbols across the codebase |
| `get-key-symbols` | Which symbols matter most to the architecture |
| `search-symbols` | Whether a utility exists already that a task can reuse |
| `get-dependencies` | Whether a change risks a circular dependency |
| `get-type-hierarchy` | What a change to a base class affects |
| `analyze-complexity` | Which files to split: those with a cyclomatic complexity above 15 |
| `get-diagram` | A diagram of the architecture, for the plan |

When a call fails, follow `~/.claude/reference/codesight-fallback.md`. The codebase still gets looked at, with Glob, Grep and Read.

On GitHub:

| Command | What it tells you |
|---|---|
| `gh search issues`, or `gh issue list --search` | Related issues, often with requirements or edge cases that the spec leaves out |
| `gh search prs`, or `gh pr list --search` | Whether this was tried before, and how it went |
