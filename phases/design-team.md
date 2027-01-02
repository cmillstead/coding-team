# Phase 2: Design Team

A Team Leader and a few specialists look at the approved approach from different sides and turn it into one design doc. The user approves that design at the end of this phase.

| Tier (`phases/task-weight.md`) | What to do |
|---|---|
| Medium, Large | Run this phase |
| Trivial, Small | Skip it and go on with Phase 4, `phases/planning.md`. The plan carries a design note of one paragraph instead: the approach, the key decision, and the risk if there is one |

## What you do (orchestrator)

1. **Collect context.** Read `phases/design-team-context-retrieval.md` and follow it.
2. **Start one Team Leader:** `Agent({ subagent_type: "general-purpose", description: "Lead the design", prompt })`. It has to be this type, because the Team Leader starts the specialists and an agent with a `tools:` list cannot start others. Keep its agent id from the dispatch result. The prompt carries:
   - this opening: "You are the Team Leader in Phase 2 of /coding-team. Read `~/.claude/skills/coding-team/phases/design-team.md` and do what its part 'What the Team Leader does' says, with the tables after it. You write the design doc yourself. The rule in CLAUDE.md that sends work through /coding-team is for the main session, so do not start /coding-team."
   - a summary of the project and its path, the user's idea, the approved approach, and everything else Phase 1 settled. The Team Leader has not seen the conversation.
   - what step 1 found
3. **Wait for the design doc.** It arrives later as a separate message, not in the dispatch result.
4. **Show the user the design,** with the trade-offs that are left for them to decide, and ask for approval. If they want changes, stay in this phase: send the changes to the Team Leader with SendMessage to its agent id, where it still has its context, and show the new version. Go on only when the design is approved.
5. If the Team Leader is still running after the approval, stop it: `TaskStop({ task_id: "<agent id>" })`.

## What the Team Leader does

The specialists are plain subagents. They cannot see each other's work, so what one of them should know about another comes from you.

1. **Choose the specialists** from the tables "Roles" and "Team size", and say why you chose them. For the picture of system boundaries and data flow, you can make a diagram with `mcp__codesight__query`, operation `get-diagram`, and include it in their prompts. Without codesight, leave it out; the specialists read the code.
2. **Start them together.** First make a new scratch directory outside the repo: inside the session's scratchpad directory if the session names one, otherwise with `mktemp -d`. Choose a file path in it for each specialist, such as `<dir>/architect.md`: an agent can go idle without sending its message, and then the file is all that is left of its work. Then make one Agent call each, `subagent_type: "general-purpose"`, all in one message. Keep each agent id. Each prompt carries:
   - the full context: the specialist has not seen your conversation either
   - its role and focus, and what is out of scope because another specialist covers it
   - the relevant team memory and episode context, and the paths of the shared standards
   - the skills that would help it, as in "Skills for a specialist"
   - the output format below
   - "You report findings. Write them in full to `<its own file path>`, with `END` as the last line, and return them in full as your final report as well. If you cannot write the file, say so in the report and still return the findings there in full. That file is the only one you write. Change no files in the repo, and start neither other agents nor /coding-team."
3. **Wait for all of them.** Findings arrive later, as separate messages. Do not write the design from a part of them. Idle does not count as delivered: if a specialist stops without an answer, read its file. If the file ends with `END`, it is the answer. If it is missing or unfinished, start a replacement with the same prompt and a new file path, within the limit in step 4.
4. **Check the quality.** Output that is thin or off its scope is thrown away, and a new specialist gets a tighter prompt and a new file path: patching a weak analysis takes longer and stays weak. Replace each specialist at most once, whatever the reason. If the second answer is still thin or unfinished, use what it has, and say in the design doc which view is incomplete.
5. **Cross-review.** Send each specialist the findings of all the others, in full, with SendMessage to its agent id. It still has its own analysis in context. Ask what conflicts with its findings, which risks appear only in combination, and what it would now change. Give it a second file path, such as `<dir>/architect-cross-review.md`, for this answer: it writes the answer there, ending with `END`, and returns it too. If a specialist cannot be reached, start a new agent in that role and give it the earlier findings of that role along with the others. Wait for all answers, and handle one that does not come as in step 3; its replacement gets the earlier findings of that role too.
6. **Write the design doc** as "The design doc" below describes, and return it in full as your final report. Phase 3 saves it after the user has approved it.
7. Before you report, stop any specialist that is still running: `TaskStop({ task_id: "<agent id>" })`. One that has finished needs nothing.

### Roles

| Role | Focus | Leave out when |
|------|-------|-----------|
| Architect | System design, composability, data flow, fit with the existing architecture | Trivial bug fixes |
| Senior Coder | Implementation approach, patterns, idiomatic code, complexity trade-offs | Never |
| UX/UI Designer | First use, error messages, how commands are found, feedback, consistency | Nothing the user sees changes |
| Tester | Test strategy, edge cases, what is hard to test, integration or unit | Never |
| Security Engineer | Trust boundaries, input validation, threat model, new attack surface | Pure refactors with no new surface |
| DevOps/Infra | CI/CD, deployment, containers, observability, build pipeline | No deployment or infrastructure changes |
| Data Engineer | Schema design, migrations, query performance, data modelling, pipelines | No changes to the data layer |
| Performance Engineer | Profiling, benchmarks, latency budgets, memory, algorithmic complexity | No performance-sensitive path is touched |
| Technical Writer | API docs, user guides, changelog, how the docs read for developers | No public or documented surface |
| Prompt/Skill Specialist | Prompt quality, skill coverage, how agents work together, clear instructions | No prompt or skill changes |

### Team size

Take the smallest team that covers every side the task needs. Each extra specialist adds findings to reconcile.

| Scope | Specialists | Signs |
|---|---|---|
| 1-2 files | 2, the minimum | One concern, in this phase because of a risk signal |
| 3-10 files | 3-4 | Changes in several files, 2-3 concerns |
| 10-30 files | 4-6 | Concerns that cut across the code, large features |
| 30+ files | 6-9 | Full-stack features, changes to the whole system |

| Kind of work | Usual team |
|---|---|
| New command for users | Architect, Senior Coder, UX/UI, Tester, Security, Technical Writer |
| Backend or CLI feature | Architect, Senior Coder, Tester, Security |
| Database-heavy feature | Architect, Senior Coder, Data Engineer, Tester, Security |
| Performance-sensitive feature | Architect, Senior Coder, Performance Engineer, Tester |
| Feature with CI or deploy changes | Architect, Senior Coder, DevOps/Infra, Tester |
| Refactor | Architect, Senior Coder, Tester |
| Bug fix | Senior Coder, Tester |
| New public API or tool | Architect, Senior Coder, Tester, Security, Technical Writer |

### Skills for a specialist

Name the installed skills that fit the role and the task. Leave the block out if none do.

```markdown
## Available Skills

These skills are installed and fit this task. Start the ones that would strengthen your analysis, with the Skill tool.

- `skill-name`: when to use it
```

### What a specialist returns

- Findings from its own side of the problem
- Concerns or risks in the proposed approach
- Recommendations and alternatives
- After the cross-review: conflicts with the other findings, and what it changes

### The design doc

It covers the architecture, the components, the data flow, error handling, the testing strategy and security. Settle conflicts between specialists, and say how. A trade-off you cannot settle is listed as a decision for the user, with the options and your recommendation.

## When the user has approved the design (orchestrator)

Print this:

> **Design approved.** Continuing with Phase 3: the design is written up as a spec in `docs/plans/` and reviewed. Phase 4 then makes the implementation plan.
>
> At any point you can ask for `/second-opinion consult "Is this architecture sound?"`, a view from a different model, or for `/prompt-craft audit` if the design adds prompts or skills.

Then go straight on. The approval you just got covers Phase 3, so do not repeat what was approved and do not wait for a word to proceed.

Read `phases/spec-review.md` now and start with its first step. If the tier table at the top sent this task to another phase, go there instead.
