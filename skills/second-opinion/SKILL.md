---
name: second-opinion
description: "Use when you want an independent second opinion from a different AI model (OpenAI Codex CLI). Three modes: review (pass/fail gate on a plan or diff), challenge (adversarial — actively tries to break your code), and consult (open-ended question to a different model). Use after /code-review for cross-model coverage, or during Phase 4 planning for independent plan validation. Requires Codex CLI installed: npm install -g @openai/codex"
---

# /second-opinion — Cross-Model Second Opinion

You have a plan or a diff checked by OpenAI's Codex CLI. It is a different model with different blind spots: what both models find is very likely real, and what only one of them finds is the reason to ask.

| Called with | What to do |
|---|---|
| No arguments | Look for a diff (`git diff --merge-base <base> --stat`, with `<base>` from Mode 1) and review it. If there is none, ask what to review |
| `review` | Review the current diff, or the plan file that was named |
| `challenge` | Try to break the current diff |
| `consult <question>` | Ask an open question |
| From the /coding-team pipeline | The lead gives the mode and the target |

Read `~/.claude/reference/user-facing-translation.md` before you present a result, in every mode.

The exact commands, both revision loops and the learning capture are in `skills/second-opinion/reference.md`, called "the reference" below.

---

## Prerequisite: Codex CLI

```bash
which codex 2>/dev/null
```

If it is not found, tell the user, suggest `npm install -g @openai/codex`, and stop.

---

## Pre-flight

Do this before you dispatch anything to Codex, in every mode. Codex should find new problems, not the recurring ones that `codex-learnings.d/` already describes.

### Step 0: Confirm repo context

Make sure that Codex will review the right codebase:

```bash
REPO_ROOT=$(git rev-parse --show-toplevel)
echo "Repo: $(basename $REPO_ROOT) at $REPO_ROOT"
```

If the name is not the project you are working on, change to the right repo root first. Every `codex` command after this runs from `$REPO_ROOT`.

### Step 1: Pattern check — scope by applicability

Run this once per change:

1. **Read** `skills/second-opinion/codex-learnings.d/_header.md` with the Read tool (tag vocabulary, grep
   battery, audit-line format, banned rationalizations), then every TOP-LEVEL
   `skills/second-opinion/codex-learnings.d/*.md` except `_header.md`. Each file is one live entry. The
   subdirectories `_graduated/` and `_retired/` hold archived entries and are left out. The **live
   count** for the audit-line `total:` is the number of entry files you read.
2. **Derive signals once.** Set `mode` = `diff` (a diff) or `plan` (plan prose). For each `provable`
   category, run its grep battery over the diff hunks (DIFF) or plan prose (PLAN) with the Bash tool.
   A signal FIRES if ANY pattern matches; record it with evidence. Use only signal tokens from the
   closed category enum in `_header.md`; a token that is not on the list shows that the file was not
   read. The batteries are broad on purpose: an over-match costs a cheap `✓`, an under-match risks a
   silent skip. Run each category's grep as its own Bash call with a literal path. A compound command,
   `$VAR` expansion or a quoted-pattern block trips the permission prompt on every run
   (`~/.claude/command-hygiene.md`).
3. **Classify every live entry into exactly TWO buckets.** Go through the files you read, without
   assuming a fixed number. An entry is **dismissed** for exactly one of two reasons; everything else
   is **applicable**:
   - **dismissed(scope-mismatch)** — the entry's `scope:` EXCLUDES the current `mode` (`scope:diff`
     in a `plan` review, or `scope:plan` in a `diff` review). Record `N/A(scope-mismatch:<entry-scope>
     vs mode:<plan|diff>)`. `scope:both` is never scope-dismissed. Scope is checked FIRST.
   - **dismissed(no-signal)** — in scope (scope matches mode or `both`) AND a `provable` category
     whose battery CONFIRMED its signal absent. Record `N/A(no-signal:<cat>, evidence:<grep>)`.
   - **applicable (deep-checked)** — everything else: in-scope fired signal, `reasoning-shape`,
     `floor`, untagged/newly-appended, or UNKNOWN/ambiguous derivation.
4. **Floor-default (KEYSTONE):** an in-scope entry is deep-checked unless it has a valid tag AND its
   non-applicability is grep-provable AND the grep confirmed absence. Untagged, `reasoning-shape` and
   UNKNOWN therefore count as floor: the safe direction is the default. Scope-mismatch comes before
   this. A `floor` entry in matching scope is always applicable, but a `scope:plan` floor (P1–P4) is
   correctly scope-dismissed in a pure `diff` review, because a diff names no plan-prose symbols.
5. **Deep-check each applicable entry** with its "Check before dispatch" steps. Pull in any LIVE
   "Pairs with …" cross-referenced entry (skip a ref to a non-live ID) (G-xref). For
   `reasoning-shape`, reading-to-rule-out IS the deep-check: record `✓`, not a dismissal.
6. **Fix every FIXED item** in the plan or diff before dispatch.
7. **Emit the audit line** in the `## Audit-line format` shape from `_header.md`. Every live
   entry appears exactly once across `applicable` + `dismissed`, each under its own ID; `N + M`
   equals the live count, which you compute. If it does not, an entry was dropped: recount and emit
   the line again.

**Deep-check the entire live set instead** when any of these holds (G-empty/G-escalate): the applicable
set is empty but the change has at least 1 non-comment code line, the diff mixes languages, or signal
derivation is ambiguous. In a diff that is mostly markdown, derive the signals of the code hunks from
those hunks alone (G-mixed).

**Plan-only reviews** run on prose, without a diff. The `plan` and `both` entries apply, P1–P4 are always
floor, and the `reasoning-shape` plan entries (P30/P32/P33) are always applicable.

Entries are never dismissed by category. Each one is accounted for by ID, and an individual `provable`
entry is dismissed only with a confirmed-absent grep as evidence; otherwise an entry can be skipped
without anyone noticing. `_header.md` has the full list of shortcuts that do not count.

Dispatch to Codex when the pre-flight is clean.

---

## Mode 1: Review (pass/fail gate)

An independent review of a plan or a diff. Use `codex review --base <base>` for diffs, `codex review --uncommitted` for changes that are not committed, and `codex exec` for plan files. The reference has the exact commands.

`<base>`, here and in the reference, is `origin/<the branch this work goes into>`, or that local branch in a repo without a remote.

Capture the output every time: `2>&1 | tee /tmp/second-opinion-review-${REVIEW_ID}.txt`

**At most 2 rounds per review,** for plans and for diffs. Rounds after that mostly find flaws in the fixes of the round before: the loop then reviews itself and not the work. What is still open after round 2 goes to the user, each finding with your recommendation to fix or to accept it. Go beyond 2 rounds only if the user asks for it in this session. Code committed after a settled gate gets a new review; fixes made before the gate is settled do not.

Between the rounds, make real improvements for each finding. For a plan, continue the Codex session with `codex exec resume`. The reference has both loops: "Iterative revision (plan review only)" and "Iterative revision (diff / code-fix review)".

### Verify before every re-dispatch

After you have applied fixes, run the project's own tests, linter and type check with the Bash tool, and re-dispatch to Codex only when they are green. This holds before every re-dispatch, whatever the size of the fix, and for a re-challenge too. A regression that you can catch locally in a minute would otherwise cost a Codex round.

Run them once before you apply this round's fixes as well, so that you can tell a new failure from an old one:

| Result after the fixes | What to do |
|---|---|
| Green | Re-dispatch |
| A new failure | You caused it. Fix it locally and run again |
| Only failures that were there before | Name them, and re-dispatch only with the user's approval. Do not keep looping |
| The project has no such command | Say so and go on |

"Verification gate (used by both revision loops)" in the reference has the full protocol, and how to find the commands.

### Check that the findings are about this repo

Before you present anything:

1. Take every file path from the Codex findings.
2. Check that it exists: `test -e "$REPO_ROOT/<path>"`
3. If a finding names a file that is not in this repo, Codex reviewed a different codebase. Mark it **WRONG REPO**, do not present those findings as real, and run again with an explicit diff: pipe `git diff --merge-base <base>` directly to Codex via `codex exec` instead of relying on `codex review --base <base>`.
4. Report: `Validation: all findings reference files in $(basename $REPO_ROOT)` or `WARNING: Codex reviewed wrong repo — N findings reference paths outside this repo`

### Present results

```
## Codex Review
**Verdict:** PASS | FAIL | APPROVED | REVISE
**Findings:**
- [P1] file:line — description
- [P2] file:line — description
**Overlap with Claude review:** (if /code-review or audit has also run)
- [finding] — flagged by both (high confidence)
**Codex-only findings:**
- [finding] — investigate
**Claude-only findings:**
- [finding] — investigate
```

### Cleanup
```bash
rm -f /tmp/second-opinion-review-${REVIEW_ID}.txt
```

---

## The other modes, and what follows a review

| For | Section in the reference |
|---|---|
| Mode 2, adversarial challenge | "Mode 2: Challenge (adversarial)" |
| Mode 3, open question | "Mode 3: Consult (open-ended)" |
| Another Codex model | "Model Selection" |
| Claude and Codex have both reviewed the same code | "Cross-Model Analysis" |
| After every Codex run, before the cleanup | "Post-Review: Learning Capture" |

---

## Rules

- **Every finding gets an outcome:** fixed, deferred with the user's approval, or false with the reason. That a problem was there before is not a reason to leave it out. For the finished diff of a pipeline run, the triage table in `phases/audit-loop.md` decides instead.
- **If a Codex revision contradicts what the user asked for,** leave it out and say so.
- **Attribute clearly.** Codex's output is never presented as Claude's own analysis.
- `codex review` is read-only. `codex exec` has full access in challenge and consult, and is used only for analysis.
- Put a UUID prefix in every temp file path, so that two sessions do not share a file, and clean the files up after every run.
- Capture output with `2>&1 | tee /tmp/second-opinion-*.txt`. There is no `-o` flag.
- Reuse the Codex session ID for multi-round reviews via `codex exec resume SESSION_ID "FOLLOW-UP" < /dev/null`
- **Log every Mode 1 review,** also a clean pass with zero findings (`findings: []`), once the verdict has been presented. Step 4 of "Post-Review: Learning Capture" in the reference has the record. Challenge and consult have no verdict, so they are not logged. The log is observability only: a failed entry is mentioned once and never blocks or changes the review.

---

## When the review is finished

These two steps do not depend on each other. Check both.

### The line in the plan's checklist

The Completion Checklist of a pipeline plan has the line `Second-opinion review`. The lifecycle hook and `/release` read it, and while it is open the pipeline is blocked at completion. It stands for the review of the **finished diff**: every task of the plan is built, and the review covered the whole diff of the branch.

| What ran | The line |
|---|---|
| A `review` of the finished diff | Tick it, as below, also if the review found nothing |
| A `review` of a plan, or of a part of the work | Leave it as it is, also if some plan is in progress at the moment |
| Only a `challenge` or a `consult` | Leave it as it is |

1. **Find the active plan:** the file under `$(git rev-parse --path-format=absolute --git-common-dir | sed 's|/.git$||')/docs/plans/*.md` whose frontmatter contains `status: in-progress`.
   - **One, with the line:** go on.
   - **None, or one without the line:** there is no box to tick, and you add no line. For `/release` and the local route, "Without a plan" in `phases/post-execution-review.md` says what the record is.
   - **More than one:** tick nothing. Stop and ask the user which plan is the running one and which should be closed.
2. **Wait until the review is settled:** the findings are presented and the fixes they need are made. If this round led to fixes and a second round is due, the line stays open until round 2 has been triaged. A resumed session takes the tick as proof that Codex is finished.
3. **Tick it** with the Edit tool: change `- [ ] Second-opinion review` to `- [x] Second-opinion review`. Take out a `(skip: Trivial tier)` or `(skip: Codex not installed)` behind it: the review has now run, and a tick with a `skip:` does not count as one. A skip with the user's own reason is theirs, so leave that line as it is. If a challenge ran as well, add a note: `- [x] Second-opinion review (challenge: <one-line summary>)`.

### The record for a PAUL plan

If the review target was a PAUL plan (`*-PLAN.md`) and the final verdict is PASS or APPROVED, record it as "Record PAUL plan-review PASS" in the reference says. Without the record, `/paul:apply` blocks the plan.
