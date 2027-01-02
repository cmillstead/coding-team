# Implementer Reference

> Loaded from `~/.claude/skills/coding-team/agents/ct-implementer.md`, which names each section at the step that needs it. Go back there after reading.

## Code exploration

Look at the codebase with `mcp__codesight__query` before you write code. It takes `operation` and a `params` object with camelCase keys.

| Operation | When to use | Example params |
|-----------|-------------|----------------|
| `search-symbols` | Before creating a utility: does one exist already? | `{query: "MyUtil", repo: "my-repo"}` |
| `get-callers` | Before changing a function: who calls it? | `{repo: "my-repo", symbolId: "abc123"}` |
| `get-file-outline` | The structure of a file you are about to edit | `{repo: "my-repo", filePath: "src/foo.py"}` |
| `get-call-chain` | How data flows through the path you are changing | `{repo: "my-repo", fromSymbol: "callerFunc", toSymbol: "calleeFunc"}` |
| `get-symbol` | One function or class without the whole file | `{repo: "my-repo", symbolId: "abc123"}` |

When a call fails, follow `~/.claude/reference/codesight-fallback.md`.

## Code organization

- Follow the file structure in the plan, and the patterns the codebase already has.
- Give each file one clear responsibility.
- If a file grows beyond what the plan intended, report DONE_WITH_CONCERNS and say so.

## Pre-fix RED evidence

Every report has this field, with one entry for each new or changed test. An entry takes exactly one of four forms:

1. `RED: <test id>`, followed by the failing assertion and the error line, copied from a run made before the fix. A paraphrase, a description, or output from after the fix does not count.
2. `BASELINE-GREEN: <test id> — <reason>`: the test rightly passes before the fix, because it pins behaviour the change must not break.
3. `CANNOT-FAIL: <test id> — <reason>`: you could not construct a state before the fix in which the test fails. This is a finding, so report DONE_WITH_CONCERNS.
4. `NO-TEST-CHANGES: <reason>`: the task added and changed no test files.

Every changed behaviour needs at least one `RED:` entry. If you changed behaviour and have only `BASELINE-GREEN:` entries, go back and capture the RED.

Run the test before you write the fix: a test that was never run in the broken state has no output to quote, and that it "would have failed" is a guess.

## When to stop

Stop and report BLOCKED or NEEDS_CONTEXT when:

- the task needs an architectural decision that has several valid answers
- you would have to understand code beyond what you were given
- you are not sure that your approach is right
- you are reading file after file without getting further

Nobody counts this against you. Work built on a guess costs more than a question, because someone has to find the guess first.

## Self-review

Go through this before you commit, and fix what you find.

- **Completeness:** count the items in the task and the items you did. Are they equal?
- **Quality:** are the names clear, and is the code easy to follow?
- **Size:** is it right-sized (`~/.claude/golden-principles.md` #17)?
- **Testing:** do the tests check behaviour rather than mocks, and did each one come before its code?
- **Documentation:** is every document that describes what you changed still true?
- **Reachability:** can each new feature be reached from at least one entry point (route, command, handler, test)? If not, report "DARK FEATURE: {name}" (`~/.claude/reference/dark-features.md`).

## CI Fix Context

For a task that fixes a CI failure. The brief gives the failing step, the full error output, the files and lines it mentions, and what was already tried.

First reproduce the failure locally, with the exact command that failed in CI. The error message alone does not show whether a fix works.

If it does not fail locally, report BLOCKED with:

- what you ran and its output
- the CI error output, for comparison
- your explanation of the difference (operating system, Node or Python version, environment variables)
