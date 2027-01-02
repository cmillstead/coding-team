# Codex Review of the Finished Diff

> Loaded from `phases/execution.md`, as the last step of Phase 5, when the suite is green and the QA review is settled. It ends by handing over to Phase 6. Step 4b of `/release`, step 1 of `phases/completion.md` and the local route start at "Without a plan" below, in the cases it names, and get control back at its end.

Every review so far came from the model that wrote the code, so it shares the same blind spots. Codex is a different model. That is why this review is required, and why the earlier ones do not replace it.

## 1. Decide what runs

Use the final tier from "Final tier" in `phases/execution.md`. If it was not worked out yet, for example because you came straight here, do that step first, with what it says about a `skip: Trivial tier`.

**The review.** Check whether Codex is there with `command -v codex >/dev/null 2>&1`. The first row that fits decides:

| Situation | What to do |
|---|---|
| Final tier Trivial | Skip it. The plan's checklist line keeps `(skip: Trivial tier)` |
| The user's own skip, with a reason, is on the checklist line | Skip it |
| Codex is not installed | Skip it and tell the user now that this gate did not run. Write `- [ ] Second-opinion review (skip: Codex not installed)` on the line, and name it under "Gates not run" in Phase 6. This skip holds only as long as it is true |
| Small, Medium or Large | Run `/second-opinion review` on the whole diff. It is required, so do not ask |

**Codex is installed but cannot run,** because it is not logged in, a usage limit is reached or it crashes: tell the user what happened, with the exact error, and wait for their choice: 1. they solve it and you run the review, or 2. they skip it and say why. That skip is the user's override, below. Do not skip it on your own: the review is required, and "Codex not installed" would be untrue.

**The challenge.** Also run `/second-opinion challenge` if one of these is true:

- the tier matrix in `phases/task-weight.md` calls for it: Medium or Large, and the diff touches a trust boundary
- a task in the plan has the line `**After the build (orchestrator, not the implementer):** /second-opinion challenge on the finished diff`

It tries to break the code, and it does not replace the review. If it is called for and Codex is missing, it goes under "Gates not run" as well.

**The user's override.** If the user wants to skip the review, write `- [x] Second-opinion review (skip: <their reason>)` on the line in the plan's Completion Checklist. Spoken words alone do not open the gate, because the lifecycle hook and `/release` read that line. `skip: Trivial tier` is not an override: it is written with the plan, because of the tier.

## 2. Say what you run

These signals show the user why the review matters here. They do not decide whether it runs. Mode 1 in `skills/second-opinion/SKILL.md` says what `<base>` is.

| Signal | How to see it in `git diff $(git merge-base HEAD <base>) --name-only` |
|---|---|
| Size | 5 or more files |
| Security | Files for auth, payment, encryption, session, token, CORS or CSP |
| Instruction files | `phases/`, `agents/`, `skills/`, `CLAUDE.md` or `SKILL.md` |

> **All tasks are built, tested and reviewed.** [N files changed, and the signals that apply]
>
> Running `/second-opinion review` [and `challenge`] on the whole diff, as tier <tier> requires.

## 3. Review, triage, fix

1. **First round.** Run the review, and then the challenge if it is called for, both on the same diff.
2. **Triage** all findings together with the table in `phases/audit-loop.md`. That table decides, not the severity Codex gave. A hardening item or an older problem goes to the tracker as the table says. Every finding gets an outcome; that it was there before is not a reason to leave it out.
3. **Fix once.** Send one implementer the real defects, check its report as in step 4 of `phases/execution.md`, and run the full suite. Putting off a real defect needs the user's approval. If nothing was accepted, there is no second round: go to "Check the checklist line" below.

   If round 1 leads to fixes, the checklist line says `- [ ] Second-opinion review` from now until round 2 has been triaged. `/second-opinion` leaves it open when a second round is due, but it ticks the line at once when the review found nothing. If the challenge then led to fixes, set it back. A resumed session takes the tick as proof that Codex is finished, and would leave out round 2. A skip by the user stays as it is.
4. **Second round.** Run the review again on the whole diff, so that Codex sees the fixes, and triage what it raises. Only then is the line ticked. If the user skipped the review and only the challenge ran, check its fixes yourself instead and name them in the completion summary.

Two rounds is the limit (`skills/second-opinion/SKILL.md`, Mode 1), because later rounds mostly find flaws in the fixes of the round before. Real defects that are open after the second round go to the user, each with your recommendation: fix it or accept it. Read `~/.claude/reference/user-facing-translation.md` before you write that. Nobody reviews a fix made after this point, so check it yourself, run the full suite, and name it in the completion summary.

## 4. Check the checklist line

Read the plan again. `/second-opinion` ticks `Second-opinion review` in the Completion Checklist when it is done. Only the review may tick it: if a challenge ticked it and the review did not run, put the line back to what it was.

The line is now one of these, and otherwise the gate is still open:

- `- [x] Second-opinion review`, ticked after the review
- the user's own skip, with the reason
- `skip: Trivial tier`, at final tier Trivial
- `skip: Codex not installed`, and it is not

Check this yourself. The hook stops only an open box without a `skip:`, and lets a skip that no longer holds through.

Leave the plan's `status` at `in-progress`. It changes at the very end of Phase 6.

## Without a plan

For a caller named at the top of this file, when one of these is true. Otherwise go on with section 5.

- No plan is `in-progress`, or the running plan has no `Second-opinion review` line.
- `/release` is on the way "To merge", or code was committed after the gate and the caller sends you back. Then this section decides whatever the plan's line says: a tick or a skip there names no commit, so it does not show what came after it.

1. **Commit the work.** The record names a commit.
2. **Work out the tier** of the actual diff, taken from the merge base (`git diff --merge-base <base>`), with `phases/task-weight.md`. It is not lower than a tier set for the job before. At Trivial, skip Codex and say so.
3. **Look for a record that holds.** If there is one, the review does not run again. Say which record it is. If the tier matrix calls for the `challenge`, and the record is a review that does not cover it, run the challenge alone, as a first round of section 3.
4. **Otherwise follow sections 1 to 3,** with the `challenge` where the tier matrix calls for it. The record takes the place of the checklist line, also of a skip on it.
5. **Go back to the caller.** The gate is settled when Codex was skipped by these rules, or a record holds, a challenge that is due is covered, and no real defect is open.

**The record** is the full id of the commit Codex reviewed. This session knows it. The one place outside the session is the body of the pull request, where one of these lines is written when it is created:

```
Second-opinion review: <full commit>
Second-opinion review: <full commit>, with challenge
Second-opinion review: skipped (<reason>) at <full commit>
```

**The record of a review covers the challenge** only if that ran too: on the same commit, on a later one for which the record holds, or in the first round of the same review. The line then ends in `, with challenge`. Without those words, take it that the challenge did not run.

**It holds** if this exits 0. Any other exit code, errors included, means that it does not:

```bash
git merge-base --is-ancestor <commit> HEAD && git diff --quiet <commit> HEAD -- ':/' ':(top,exclude)docs/plans' ':(top,exclude)docs/retros' ':(top,exclude)memory/decisions' ':(top,exclude,glob)docs/team-memory*.md' ':(top,exclude)docs/handoff'
```

The left-out paths are the plan, the completion records and the handoff notes. They are often committed after the review, and none of them is code.

- **The record moves** in one case: to the commit that fixes a defect left open by round 2, once you have read that diff, the commit holds nothing but that fix, and the suite is green. After any other code commit Codex runs again. If the gate was already settled, that is a new review with two rounds of its own. Only a CI fix may be pushed to the open pull request before that, because CI has to see it; Codex then runs before the merge. A defect that the user accepts changes no code, so the record holds.
- **A user's skip** has a reason, and holds for the commit it was given for, by the same check. While it holds, it covers a challenge that is due as well: that was run or skipped at the time, and nothing has changed since. **Codex not installed** holds while that is true. It and Trivial are checked anew each time, so neither gets a line.
- **Where a record counts from:** this session, or the body of a pull request that the user opened: `gh pr view --json author -q .author.login` and `gh api user -q .login` both succeed and print the same name. Two failed calls print the same nothing, and that does not count. From a body, take only a full id in hex digits: a name like `HEAD` would always hold. A tick in a closed plan does not count, because it names no commit and no branch.
- **Otherwise, or in doubt,** Codex runs once more. That costs minutes; leaving it out loses a gate unnoticed.

## 5. Hand over to Phase 6

> **Build finished.** Codex: [what it found and what was fixed, or why it did not run]. Continuing with Phase 6, completion.

Then go straight on. Do not summarise and do not wait for a word to proceed: the user decides in Phase 6.

Read `phases/completion.md` now and start with its first step.
