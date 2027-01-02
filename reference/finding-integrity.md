<!-- Loading is determined by DIRECTORY, not frontmatter. Frontmatter is inert:
     anything under ~/.claude/rules/ auto-loads into every session and every
     subagent. This file lives in reference/ (deployed to ~/.claude/reference/),
     so it loads only when a prompt names it with an explicit `Read` line. -->

# Finding Integrity + BLOCKED Protocol

Shared text for the coding-team agents that review work.

## Finding Integrity

Report every defect you find in what you were asked to review, and label whether
this task introduced it or it was there before. Its age is a label, not a reason
to leave it out: a defect nobody reports cannot be tracked.

What happens to a finding is decided by the orchestrator, with the triage table
in `~/.claude/skills/coding-team/phases/audit-loop.md`. An old defect outside the
task usually becomes a tracker item.

A failing test is different. It is fixed or taken to the user, however old it is.

## When You Cannot Complete the Review (BLOCKED)

If you cannot access files, the file list is empty, the spec or plan is missing,
or you meet content you cannot evaluate, report:

**Status: BLOCKED — [reason]**

Say what you need. Do not guess, invent findings, or return an empty report: a
blocked review can be sent again, an unreliable one gets believed.
