# Phase 1: Dialogue

You find out what the user wants and agree with them on an approach. The user approves the approach at the end of this phase, and the design at the end of Phase 2. No other step on the way to execution asks for approval.

| Tier (`phases/task-weight.md`) | What to do |
|---|---|
| Medium, Large | Run the steps below, then Phase 2 |
| Trivial, Small, with the approach fully specified | Skip this phase and Phase 2. Go on with Phase 4, `phases/planning.md`. The request already settles what you would ask |
| Trivial, Small, with something left open | Ask only what is missing, propose an approach and get it approved. Then go on with Phase 4, `phases/planning.md` |

## Steps

1. **Read the project context:** CLAUDE.md, the relevant files and docs, and recent commits. At Trivial and Small, read only what your question needs.
2. **Check the scope.** If the request describes several independent subsystems, say so now and help to divide it. Each part then gets its own design, plan and execution.
3. **Ask what is unclear, one question at a time.** Offer numbered choices where you can, and an open question where you cannot.
4. **If the next questions are about something visual,** such as a layout or a diagram, first offer to show a sketch. Make the offer a message of its own.
5. **Propose approaches,** with their trade-offs and your recommendation.
   - At Medium and Large, propose 2 or 3. One is the smallest that works: fewest files, smallest diff. One is the best architecture in the long run. For a complex feature, also sketch where this leads: today, after this plan, and ideally in 12 months.
   - At Trivial and Small, one is enough if only one makes sense. Do not invent alternatives.
6. **Get the user's approval of one approach.** The Team Leader of Phase 2 starts only after that, because the design team builds on the approach.

If the user rejects every approach or says "never mind", stay out of Phase 2. Ask whether they want to look in another direction or end the task.

## When the user has approved an approach

Print this, with the lines in brackets only where they fit:

> **Approach approved.** Continuing with Phase 2: a design team works it out, and you review the design.
>
> [Changes prompts or skills: the team includes a Prompt/Skill Specialist. You can also ask for `/prompt-craft audit` on the existing ones.]
>
> [Comes from review feedback: `/review-feedback` checks the feedback against the code first.]

Then go straight on. The approval you just got covers Phase 2, so do not repeat what was approved and do not wait for a word to proceed.

Read `phases/design-team.md` now and start with its first step. If the tier table at the top sends this task to Phase 4, go there instead, and name Phase 4 in the message above.
