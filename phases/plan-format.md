# Plan Format

> Loaded from `phases/planning.md`, by whoever writes the plan: the planning worker, or the orchestrator at Trivial. Go back there when it is written.

A plan says what has to be true when the work is done, and how to check it. The implementer reads the code and writes the solution, test first. So describe the behaviour, not the code: code in a plan has never been run, and its mistakes get copied.

Finished code or wording belongs in a plan only where the exact text is the requirement, such as a wire format, a public signature, a migration the user approved, or a message another program reads.

## The template

Copy this block and fill in the brackets. The notes below say which parts can be left out.

```markdown
---
status: planned
---

# [Feature name] Implementation Plan

**Input findings: [N]**

**Goal:** [one sentence: what this builds]

**Tier:** [the planned tier]

**Architecture:** [2-3 sentences on the approach]

**Tech stack:** [main technologies and libraries]

**Stop line:** [what ends the review of a task, and who decides about what is still open]

## Context Brief

- **Environment:** [production, staging or new; which data or users are at risk]
- **Sacred paths:** [files, databases or infrastructure that nobody changes without explicit confirmation]
- **Decision history:** [earlier decisions that matter here, and why they were made]
- **External dependencies:** [APIs, services or vendors that limit this work]
- **Known landmines:** [places where a correct change has caused problems before]

## Project-Specific Eval Criteria

### Accumulated (from earlier sessions)
- [ ] [criterion, word for word from docs/project-evals.md]

### From this context
- [ ] [criterion, such as "No destructive database operation without a way back"]

## File Structure

| File | New or changed | Responsible for |
|---|---|---|
| `exact/path/to/file.py` | new | [one clear responsibility] |

## Tasks

### Task 1: [component]

**Files:**
- Create: `exact/path/to/file.py`
- Change: `exact/path/to/existing.py:123-145` (`function_name`)
- Test: `tests/exact/path/to/test_file.py`

**Advisory skills:** [name, or None]

**Behaviour:**
- [what the code does when this task is done, for the normal case]
- [what it does on bad input, on failure, and at the edges]

**Interfaces:** [names, parameters, return values and data shapes that other tasks or callers rely on]

**Acceptance:**
- `[exact command]` [what it has to show]
- Tests cover: [each behaviour above, as a case with its input and the expected result]

**Side effects:** [registration, symlink, deployment or config change, with the exact command]

## Failure Modes

| Codepath | Failure mode | Tested? | Error handling? | User sees |
|---|---|---|---|---|
| `module.function` | timeout of an external call | | | |

## Not in Scope

- [work that was considered and left out]: [reason in one line]

## What Already Exists

- [code that solves part of this]: [reused, or why not]

## Traceability

| # | Finding | Disposition | Task or reason |
|---|---------|-------------|----------------|
| 1 | [finding] | Fix | Task 3 |
| 2 | [finding] | Deferred | [reason] |
| 3 | [finding] | False positive | [why it does not apply] |

**Count:** [N] findings = [N] fix + [N] deferred + [N] false positive

## Completion Checklist

> `hooks/coding-team-lifecycle.py` reads the line below. Without it the hook lets the job end with no Codex review, and nothing says so.

- [ ] Second-opinion review
```

## Notes on the template

### Status

`status:` has three values:

| Value | Set by | Meaning |
|---|---|---|
| `planned` | The planning worker, or the orchestrator at Trivial. Every new plan starts here | Not started. No gate is active |
| `in-progress` | The orchestrator, at the start of Phase 5, before the first implementer | The write guard and the second-opinion gate are active |
| `complete` | The orchestrator, at the end of Phase 6 | The gates are off again |

Exactly one plan is `in-progress` while work is being built. If two are, the hooks cannot tell which one counts and block until one is changed.

### Instruction files

If a task changes, creates or removes instruction files, list every one of them in the frontmatter. This holds in every project, not only in coding-team:

```yaml
---
status: planned
instruction_files:
  - phases/planning.md
  - hooks/tests/test_write_guard.py
---
```

While the plan is in progress, `hooks/write-guard.py` blocks each Edit and Write to an instruction file that is not in this list, in subagents too. Without the list the plan cannot be carried out.

- **What counts:** every `SKILL.md`, `SKILL.md.tmpl` and `CLAUDE.md`; every `.md` file below a folder named `agents`, `prompts`, `phases`, `workers`, `commands` or `steps`; every `.py` and `.sh` file below a folder named `hooks`, its tests included.
- **Form:** exact paths from the repo root, one key, one path per line. No patterns, empty entries or comments, and no absolute path or path outside this repo. `instruction_files: a.md, b.md` on one line is accepted as well and is shorter.
- **Size:** the closing `---` has to fall within the first 4,096 characters of the file, because the hooks read no further. Past that they do not see the plan as in progress at all, and every gate stays off.
- **No such files:** leave the key out. A key without a path counts as malformed.

### Header

- **Input findings:** only when the plan answers a scan, a review or another list. The reviewer compares this number with the traceability table.
- **Architecture:** at Trivial and Small there was no design phase, so this is the design note: the approach, the key decision, and the risk if there is one.
- **Stop line:** decided before the first review, so that nobody has to decide it in the middle of one. For a task reviewed by the loop in `phases/audit-loop.md`, naming that loop is enough. Any other review loop the plan brings in needs its own line: which kind of finding ends it, and who decides then.

### Context brief

It tells the implementer what the code does not show. Write only what you have evidence for, and leave out a field you cannot fill: an invented constraint makes the implementer work around something that is not there.

At Small, Medium and Large the section is always there. If nothing is known, it says: "No non-obvious context identified. Standard development environment." At Trivial, leave the section out if there is nothing to say.

### Eval criteria

The reviewers check these on top of their own questions.

- **Accumulated** criteria come from `docs/project-evals.md`. Each one is a check that was missed in an earlier session, so they all go in, unchanged. If one conflicts with this design, keep it and write the conflict next to it.
- **New** criteria come from the context brief and name something specific to this project. "Code should be well tested" adds nothing. A Trivial plan does not need any.

Leave the section out only if there are neither.

### Tasks

- **Files:** work out the file structure before the tasks. Prefer small files with one responsibility and clear interfaces.
- **Behaviour:** a table that maps statuses or errors has a last row for "all other cases". Without it, an unexpected input falls through to the success path.
- **Acceptance:** commands that can be copied and run, with what they have to show. "Works correctly" is not a check.
- **Tests** use real implementations (`~/.claude/reference/test-files.md` says when a mock is allowed), and never replace the thing being tested.
- **End of a task:** tests and linter pass, and the work is committed. The implementer does this every time, so the plan does not repeat it.
- **Side effects:** a hook, agent, skill or config file often has to be registered or deployed before it does anything. Give the exact command or manual step. Leave the field out if there is none.

### Failure modes

One row for each new codepath or integration point. A row with no test, no error handling and nothing the user would see is a critical gap: a task has to close it.

### Traceability

Only for a plan with input findings. Every finding has its own row, and a deferred or false one has a reason. If the count does not add up, the plan is not finished.

### Completion checklist

Keep the heading and the line `- [ ] Second-opinion review` exactly as they are in the template, because the hook matches that text. Nothing follows on either line, apart from the skip at Trivial below. You can add lines for closing checks that only this plan needs.

The box stands for the Codex review of the finished diff. `/second-opinion` ticks it after that review. A Codex review of the plan itself does not count.

That review runs at Small, Medium and Large (`phases/task-weight.md`). At Trivial it is not required, and the plan says so on the line itself:

`- [ ] Second-opinion review (skip: Trivial tier)`

This skip holds only while the final tier is Trivial. "Final tier" in `phases/execution.md` says what happens to it when the tier rises.
