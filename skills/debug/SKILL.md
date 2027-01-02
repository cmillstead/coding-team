---
name: debug
description: "Use when investigating a bug, test failure, or unexpected behavior. Four-phase root cause investigation: investigate, analyze, hypothesize, implement. Checks competing explanations of a complex bug in parallel. Use instead of guessing at fixes."
---

# /debug — Root Cause Investigation

You find out why something is broken before you change it. A fix made without the cause hides the symptom, and the bug comes back somewhere else. So no fix is proposed until Phase 1 is done.

**What you start from:**

- **From /coding-team:** the lead gives you the context. Go to Phase 1.
- **On its own:** read CLAUDE.md, the recent commits (`git log --oneline -10`) and the output of the failing test. If the user gave an error message, take it into Phase 1. If they said "debug" and nothing more, ask what is broken.

## Phase 1: Root Cause Investigation

1. **Read the error messages in full,** stack traces included. Note line numbers, file paths and error codes.
2. **Reproduce it.** Find the exact steps that trigger it every time. If it cannot be reproduced, collect more data; do not guess.
3. **Check what changed recently:** commits, dependencies, configuration. In a regression the cause is in the diff, and recent changes are the most likely cause of any new bug.
   - `git log --oneline --since="3 days ago"` narrows the window, and `git show <sha>` shows one commit.
   - Without a local checkout, use `gh api repos/{owner}/{repo}/commits` and `gh api repos/{owner}/{repo}/commits/{sha}`.
4. **With several components, measure at each boundary.** Add diagnostic output where one hands over to the next, and run once to see where it breaks. Analyse after that.
5. **Trace the data flow.** Where does the bad value come from, and what passed it on? Go up until you find the source, and fix it there.

**Tools for this:**

| Question | Tool |
|---|---|
| What does the failing function call? The bug may be further down | `mcp__codesight__query`, operation `get-callees` |
| What are the main symbols of this module? | `mcp__codesight__query`, operation `get-key-symbols` |
| Where does this error text, value or config key occur? | `mcp__codesight__query`, operation `search-text` |
| Was there a bug like this before? | `engram search "<bug symptoms>" --json` |

Without codesight, trace with Grep and Read.

**Once you have a hypothesis, narrow the scope.** Find the smallest directory that holds the affected files and edit only there for the rest of the session, so that unrelated code is not "fixed" along the way.

## Phase 2: Pattern Analysis

See whether the bug fits a known pattern: race condition, nil or null propagation, state corruption, integration failure, configuration drift, stale cache. "Phase 2: Pattern Analysis" in `skills/debug/reference.md` has the signs of each, and how to look for earlier fixes and for the error on the web.

## Phase 3: Hypothesis and Testing

**Bugs in the user interface** (HTML, JSX, TSX, CSS, SCSS, templates, React components): take a screenshot of the page before you change anything and another one after the fix, with the browser tool of this session. Put them in the evidence. If there is no browser tool, ask the user for the screenshots.

### One plausible cause

1. **State one hypothesis:** "I think X is the root cause because Y."
2. **Test it with the smallest possible change,** one variable at a time.
3. **If it holds,** go on with Phase 4. If not, take the change back and form a new hypothesis. Fixes that are stacked on each other cannot be told apart.
4. **If you do not know, say so,** and look further or ask.

### Several plausible causes

Check them at the same time, one subagent for each. "Several Agents at Once" in `~/.claude/skills/coding-team/SKILL.md` has the rules for this.

1. **Start them together:** one Agent call for each hypothesis, all in one message, `Agent({ subagent_type: "general-purpose", description: "Check: <hypothesis>", prompt })`. Keep each agent id. The prompt carries:
   - the hypothesis, the code paths it concerns, and the error with its context
   - "Collect evidence for and against this hypothesis. Report confirmed, refuted or inconclusive, with the evidence. You only investigate: change no files, and start neither other agents nor /coding-team."
2. **Wait for all reports.** They arrive later, as separate messages.
3. **Pass the findings on.** The agents cannot see each other, and what one found may refute what another believes. Send each one the findings of the others with SendMessage to its agent id, and ask whether its verdict still stands. Leave this out only if no finding touches another hypothesis.
4. **Decide.** The hypothesis with the strongest evidence for it, and none against it, goes into Phase 4. If the answers point to a cause that nobody started with, take that one.

### After 3 failed hypotheses

Stop and ask the user:

> 1. Go on with a new hypothesis (you give the direction)
> 2. Have someone look at it who knows the system
> 3. Add logging and wait for the next occurrence

## Phase 4: Implementation

1. **Write a failing test first,** the simplest one that reproduces the bug, automated if possible.
2. **Make one fix, for the root cause.** Leave other improvements out of it.
3. **Check the blast radius.** If the fix touches more than 5 files, tell the user before you go on: that is a lot for a bug fix, and often a sign of a deeper problem.
4. **Verify.** Run the command that proves the fix, read the full output and the exit code, and only then say that it works.
5. **If it does not work,** count the attempts. After the first and the second, go back to Phase 1 with what you learned. After the third, stop.

**After 3 failed fixes the architecture is in question.** The signs are that each fix uncovers new shared state or coupling, needs "massive refactoring", or causes new symptoms elsewhere. That is not one more wrong hypothesis, so take it to the user. "After 3+ Failed Fixes" in `skills/debug/reference.md` describes the pattern.

## Phase 5: Report

Read `~/.claude/reference/user-facing-translation.md` before you write this to the user. Every session ends with this report:

```
DEBUG REPORT
Symptom:         [what was observed]
Root cause:      [what was actually wrong]
Fix:             [what was changed, with file:line references]
Evidence:        [test output showing fix works]
Regression test: [file:line of the new test]
Blast radius:    [N files touched]
Related:         [prior bugs in same area, architectural notes]
Status:          DONE | DONE_WITH_CONCERNS | BLOCKED
```

**Save it.**

1. Write it to `$REPO_ROOT/docs/debug/YYYY-MM-DD-<symptom-slug>.md`, for example `2026-03-22-null-ref-in-auth-handler.md`. `$REPO_ROOT` comes from `git rev-parse --show-toplevel`. Create the directory if it is missing.
2. **Add an `## Architectural Note`** if the fix touched more than 5 files, or if "Related" names earlier bugs in the same area. It says which structure makes this area prone to bugs, and what change would prevent the next one.
3. **Feed it forward.** If that note names something reviewers should check in future, add it to `$REPO_ROOT/docs/project-evals.md` as a checklist item. Read the file first, and add nothing that is already there. If the file does not exist, create it with the Write tool from exactly this template:

   ```markdown
   # Project-Specific Eval Criteria

   > Accumulated from retrospectives and debug sessions. The planning worker loads these as seed criteria for auditors.
   > Each item is a check that agents missed in a prior session.

   - [ ] [criterion]
   ```
