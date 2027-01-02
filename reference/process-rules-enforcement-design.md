# Process Rules: The Reasons

> Referred to by `phases/planning.md`, `phases/execution.md` and `phases/audit-loop.md`, which say what to do. Read this when you need to know why, or how to write a decision memo.

The rules come from the verification work of M2.0 in the local-lora-pipeline project. Nine reviews on paper found the same kind of flaw, "works if someone remembers to declare it", in nine places one after the other. Each review caught what would have been a critical defect, at about a tenth of the cost of a full code review. Four of the nine would not have been needed with these rules. They move the catch forward, into planning and triage. The full story is in the vault note `by-construction-over-policing`.

## The six rules

1. **Inventory before estimate.** A plan calls work "mechanical", "small" or "broad" only with a list of the places it touches, from a grep or AST search, linked in the plan. Without the list the word is a guess. *What happened without it: a "mechanical move" grew to three times its size, because nobody had listed the places first.*

2. **Prototype the falsifier.** When a plan or spec says "the test or guard shall verify X", a throwaway try on the real codebase first shows that the check can be computed. Only then is the rule frozen. Otherwise a rule that cannot be built gets frozen and cited, and taking it back is expensive. *What happened without it: a frozen source-scan rule caught 2 of N sites when it was finally run, and it took two models to prove that it was undecidable.*

3. **Hunt the generator.** When a second finding has the same shape as an earlier one in a different place, stop fixing single cases. Name the class that produces them, then look for every instance of it. This is the earlier counterpart of the review rule to sweep for the pattern and not just fix the list. *What happened without it: "declare it yourself" was fixed six times in six places before anyone named it.*

4. **Set the stop line in advance.** Before any review loop starts, write down which kind of finding ends it and what happens then: who decides, and what goes to them. This holds for the harness's own loops, the plan review and `phases/audit-loop.md`, as well as for custom ones. Decide it before the first pass, and keep to it when it is reached. *This one has already worked: both stop lines that were set were reached, and they ended loops that would have drifted on.*

5. **Paper before code for structural components.** Enforcement layers, walls, gates and trust boundaries get a design sheet, reviewed by a different model, before anyone builds them. Ordinary features do not. A component is structural if its job is to constrain other code.

6. **Construction over policing.** Prefer removing the possibility (a private module, a deleted API, one owner per directory, keys instead of paths) to detecting the violation. A falsifier has to be decidable, so a test contains no judgement calls such as "safe or unsafe file". If a test needs judgement, change the layout of the code until it does not.

**Purpose over letter** tells you how to read all six. When a frozen rule turns out to be impossible to build, find out what it is for, reach that by other mechanical means, and log the change. Do not waive the rule, and do not act as if its wording still held.

## When two models agree

This is advice on how far to trust a finding. It is not one of the six rules, and no phase file has it as a gate. A structural finding that two models agree on is treated as real. One that only a single model raised is verified before anyone acts on it.

## Decision memo

When a finding, a deferral or a question of scope needs a ruling from the user, or from an advisor or architect session, write the question as a file in the repo. The message that asks for the ruling is one line that points to the file. A paraphrase in chat loses detail, and the person who decides should read the original. The memo has:

- **Options:** the real choices, each in plain words.
- **Recommendation:** which one, and why, in one or two sentences.
- **Verified evidence:** checked against the actual code, not from memory, with file and line.
- **What was already ruled:** the earlier decisions this builds on, so that they are not argued again.

## Why Trivial changes are exempt

The check "The plan carries its gates" in `phases/execution.md` and the planning rules apply to every change except a Trivial one: one file, 20 lines or fewer, and no risk signal (`phases/task-weight.md`). At that size and risk, an inventory, a trial of the check and a stop line cost more than they bring. This was decided on purpose; it is not a gap.

## Related

- `by-construction-over-policing` (vault): the story behind these rules.
- `structural-theses-stay-in-cross-model-review` (vault): the sibling rule about a trial first, already among the patterns. Rule 2 is its counterpart for planning.
