---
name: retrospective
description: "Per-feature retrospective within the coding-team pipeline. Analyzes this feature's commit history, audit findings, and shipping patterns. Produces a structured retro with what went well, what to improve, and recurring patterns."
---

# /retrospective — Engineering Retrospective

You look back at how a feature was built: commit patterns, test health, review findings, and where the time went. The result is a retro file, and checks that later work is measured against.

## When to Use

- After Phase 6, for what was just shipped. Small features have lessons too.
- After a difficult debug session, to keep what it taught.

## Workflow

1. **Gather data:**
   ```bash
   # Recent commits on this branch
   git log main..HEAD --oneline --stat

   # Commit frequency pattern
   git log main..HEAD --format="%ai" | cut -d' ' -f1 | sort | uniq -c

   # Files most frequently changed
   git log main..HEAD --name-only --format="" | sort | uniq -c | sort -rn | head -20
   ```

2. **Analyze patterns.** Look at the process, not at people.
   - **Commit hygiene:** is each commit about one thing, with a message that says what?
   - **Test coverage:** did every feature commit include tests? Do some commits only repair tests?
   - **Review findings:** if there is a completion summary (`docs/retros/YYYY-MM-DD-<feature-slug>-completion.md`), take the recurring patterns from it.
   - **Rework:** how many fix and fixup commits are there? Many of them point to gaps in the plan.
   - **Velocity:** how many tasks were finished per session, and where did the time go?

3. **Write the retro** in this form. The numbers come from what `git log` shows; leave out what it does not show.

```
## Retrospective: <feature name>

### What went well
- [specific positive observations with evidence]

### What to improve
- [specific actionable improvements]

### Recurring patterns
- [patterns from review findings that appeared across multiple tasks]

### Metrics
- Commits: N total (N feature, N fix, N test, N docs)
- Files changed: N
- Rework ratio: N fix commits / N total commits
- Test commits: N / N feature commits

### Action items
- [ ] [concrete next step]
```

4. **Save it.**
   - `$REPO_ROOT` comes from `git rev-parse --show-toplevel`. Create the directory with Bash if it is missing: `mkdir -p "$REPO_ROOT/docs/retros/"`.
   - Write the retro to `$REPO_ROOT/docs/retros/YYYY-MM-DD-<feature-slug>.md` with the Write tool, with today's date and the feature name in kebab-case.
   - If there is a completion summary from Phase 6, add it at the end as a `### Completion Summary` section with the Edit tool. The retro above it stays as it is.

5. **Feed it forward.** Go through "What to improve" and "Recurring patterns". Each item that is a check agents should have made while building or reviewing, such as "missed null check pattern" or "forgot to update schema after migration", goes into `$REPO_ROOT/docs/project-evals.md` as a checklist item.
   - Read the file first. An item that is already there, also in other words, is not added again.
   - Add only what an agent can check mechanically. "Write better tests" is not such an item.
   - If the file does not exist, create it with the Write tool from exactly this template:

     ```markdown
     # Project-Specific Eval Criteria

     > Accumulated from retrospectives and debug sessions. The planning worker loads these as seed criteria for auditors.
     > Each item is a check that agents missed in a prior session.

     - [ ] [criterion]
     ```

6. **Ask about decisions:** "Were any architectural or design decisions made during this feature that should be recorded? If yes, I'll save them as decision logs." Leave the question out if Phase 6 has just asked it for this feature.
   - Write each decision the user names to `$REPO_ROOT/memory/decisions/YYYY-MM-DD-<slug>.md` with the Write tool, in the format of "Decision log" in `phases/completion-reference.md`.
   - Record only what the user names. If they name none, you are done.
