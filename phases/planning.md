# Phase 4: Planning

You prepare the input, a planning worker writes the plan, and a reviewer reads it once. Codex then reviews it, depending on the tier.

| Planned tier (`phases/task-weight.md`) | What to do |
|---|---|
| Small, Medium, Large | Start with "Before you dispatch" below |
| Trivial | Write the plan yourself, as the next section says. There is no planning worker and no review of the plan |

## At Trivial: write the plan yourself (orchestrator)

The change is one file, 20 lines or fewer, and fully specified, so there is nothing for a worker to work out. It still needs a plan file, because Phase 5 arms it and the gates at the end read it.

1. Look at the place that changes, so that the path and the line are right. If you find a risk signal, or more than the tier allows, set the tier again and take the other row.
2. Copy the template in `phases/plan-format.md`, with one task, and save it with `status: planned` to `docs/plans/YYYY-MM-DD-<feature>.md` in the **main repo root**. Its notes say what can be left out at Trivial. Goal, tier, the Architecture line (it is the design note here), stop line, the task and the Completion Checklist stay.
3. Write the checklist line as `- [ ] Second-opinion review (skip: Trivial tier)`.
4. Go on with the hand-over at the end of this file. The sections in between are for the other tiers.

## Before you dispatch (orchestrator)

### Count the inputs

Do this when the plan answers a scan, a review or any other list of issues. Do it yourself: a worker that counts its own input can leave something out without anyone noticing.

1. Read the source and count every separate finding.
2. Number them, each with its id and a one-line summary.
3. Put the count and the list in the worker's prompt:

```
**Input findings: [N]**
[numbered list]

The plan accounts for all [N]. Each one has a row in the traceability table: Fix with the
task, Deferred with the reason, or False positive with the explanation. The reviewer
compares the rows with [N].
```

### Dispatch the planning worker

`Agent({ subagent_type: "general-purpose", description: "Write the plan", prompt })`. Keep the agent id. The prompt carries:

- this opening: "You are the planning worker in Phase 4 of /coding-team. Read `~/.claude/skills/coding-team/phases/planning.md` and do what its part 'What the planning worker does' says. You write the plan yourself. The rule in CLAUDE.md that sends work through /coding-team is for the main session, so do not start /coding-team."
- the path of the spec. If the user gave a complete spec only in the chat, put its full text in the prompt: the worker has not seen the conversation. If there is no spec, as is usual at Small, give the user's request and the approach instead.
- the project context, the planned tier, and the path to save the plan to: `docs/plans/YYYY-MM-DD-<feature>.md` in the **main repo root**, not in a worktree. Resumed sessions and the hooks look for plans only there.
- the findings, if there are any
- the episode patterns from Phase 2, if there were any. If something is missing, say so in your status and do not fill it in.

The worker reads the shared standards by path, so do not paste them.

## What the planning worker does

You combine the views of an architect and a senior coder. Your result is a plan that an implementer can build from without asking.

### 1. Read

- `~/.claude/golden-principles.md`, for choices of scope and architecture
- `~/.claude/code-style.md`, for names and interfaces
- `docs/team-memory.md` in the project, if it exists. Check the plan against its known landmines.
- `docs/project-evals.md` in the project, if it exists. All its criteria go into the plan unchanged. Do not create it; `/retrospective` and `/debug` do that.

### 2. Question the scope

- Which existing code solves part of this already? Reuse it rather than build it again.
- What is the smallest set of changes that reaches the goal? Name what could wait.
- If the plan touches 8 or more files, or adds 2 or more new classes or services, ask whether fewer parts would do.

### 3. Look at the code

Use the operations in `~/.claude/skills/coding-team/phases/planning-reference.md`. Do this before you divide the work into tasks.

### 4. Write the plan

Use the template in `~/.claude/skills/coding-team/phases/plan-format.md`, with its notes. Save the plan to the path in your prompt, with `status: planned`. Only the orchestrator changes the status later.

**Advisory skills.** Each task has the line `**Advisory skills:**` after its files. The first row that fits decides; without one, write `None`.

| The task changes | Write | What it means for the implementer |
|---|---|---|
| `phases/*.md`, `agents/*.md`, `skills/*/SKILL.md`, `SKILL.md`, `CLAUDE.md`, `memory/*.md` | `PROMPT_CRAFT_ADVISORY` | Follow `~/.claude/skills/coding-team/skills/prompt-craft/language-rules.md`. Put only the name in the task, not the rules |
| Only test files (`tests/**`, `*_test.*`, `test_*.*`) | `/tdd` | Follow its cycle: failing test, code, tidy up |

**Security-sensitive tasks.** If a task changes code for authentication, payment, encryption or data deletion, add this line to it, whatever its advisory skills are: `**After the build (orchestrator, not the implementer):** /second-opinion challenge on the finished diff`. The orchestrator runs it once all tasks are built, as `phases/task-weight.md` says. The implementer does not run it.

**What certain plans also need.** The reasons are in `~/.claude/skills/coding-team/reference/process-rules-enforcement-design.md`. Only a Trivial change is exempt: one file, 20 lines or fewer, and no risk signal (`phases/task-weight.md`).

| If the plan | It also has |
|---|---|
| Calls the work mechanical, small or broad | The list of places it touches, from a search of the code, with the search command. Without the list, make no claim about size |
| Says that a test or guard will verify something | Proof that the check can run: try it on the real code before the plan relies on it, and give the command and its result |
| Adds something whose job is to constrain other code, such as a gate, a guard or a trust boundary | A design sheet that a different model has reviewed before anyone builds it. Ask the orchestrator for that review in your report |
| Designs how a rule is enforced | First choice: make the mistake impossible (a private module, a removed API, one owner per folder, keys instead of paths). Detecting it is the second. A test for it needs no judgement calls |
| Brings in a review loop | The stop line in the header, before the first review |

### 5. Check your own plan

- Could an implementer build each task without asking? Look for steps that assume something the plan does not say.
- Is every reference exact: `src/config.rs:14`, not "the config file"?
- Does every behaviour have a test that is named in its task?
- Is a security effect left unaddressed?
- Is there a critical gap in the failure modes table?
- Do the input findings equal fix plus deferred plus false positive?
- Does `instruction_files:` list every instruction file in the tasks?
- Is the line `- [ ] Second-opinion review` in the Completion Checklist?
- If the plan has a build step, do the output file names match the exports in `package.json`?

Fix what you find. Then report the path of the plan, the counts, and anything you could not settle.

## Review the plan (orchestrator)

At Small, Medium and Large, the plan gets one review and one fix. A second round mostly finds flaws in the first round's fixes. At Trivial, go straight to the hand-over at the end.

1. **If the worker asked for a cross-model review of a design sheet,** run `/second-opinion consult` on it first.
2. **Dispatch one reviewer,** `subagent_type: "Coding Team Plan Doc Reviewer"` (`agents/ct-plan-doc-reviewer.md`). The brief carries the path of the plan, the path of the spec, the working directory and the project-specific criteria. If there is no spec file, say so and give the spec from the chat, or the user's request and the approach, as what was agreed; otherwise the reviewer reports BLOCKED. Give a blocked reviewer what it is missing and send it again. That is not a second review.
3. **Check each finding against the plan.** One that is false gets its reason in writing. So does one you would defer, and it counts as still open in step 5.
4. **Fix once.** Send the accepted findings to the planning worker with SendMessage to its agent id, where it still has its context. If that worker is gone, because this is a new session or the user brought the plan, dispatch a new planning worker with the path of the plan, the spec and the accepted findings, and tell it to fix only those. Then check yourself that each one is settled and that the counts still add up.
5. **What is still open goes to the user,** with your recommendation for each item. That is a question about those items, not about going on.
6. **Record the review.** Add the "Review status table" from the reviewer's report to the plan, above the Completion Checklist. A later session that is asked to build this plan looks for it.

Now read `phases/planning-next-steps.md` and follow it. It runs the Codex review by tier and hands over to Phase 5.
