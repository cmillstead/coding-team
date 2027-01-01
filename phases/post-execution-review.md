# Post-Execution Review

> Loaded by the orchestrator from `phases/execution.md` after all Phase 5 tasks are complete. After following these instructions, proceed to Phase 6 (read `phases/completion.md`).

After all tasks are executed and verified:

0. **Determine the EFFECTIVE tier.** Use the EFFECTIVE tier established at the start of the end-of-execution gate sequence (the single recompute before QA — = max(planned tier, actual-diff tier), semantic checklist from `phases/task-weight.md`, promote-only). If for any reason it was not computed (e.g. entering this phase standalone), compute it now the same way before gating: SIZE = `git diff $(git merge-base HEAD main) --name-only | wc -l` + changed-line count; RISK = re-apply the SEMANTIC risk-signal checklist in `phases/task-weight.md` to what the diff DOES (not a grep). Then treat a `skip: Trivial tier` in the plan as "Final tier" in `phases/execution.md` says.

1. Evaluate risk signals against the completed diff for the offer framing below. Run these commands:
   a. Count changed files: `git diff $(git merge-base HEAD main) --name-only | wc -l`
   b. If count is 5+, note for framing.
   c. Check for security-sensitive files: `git diff $(git merge-base HEAD main) --name-only | grep -iE "auth|payment|encrypt|session|token|cors|csp"`
   d. If any output, note for framing.
   e. Check for CC instruction files: `git diff $(git merge-base HEAD main) --name-only | grep -iE "phases/|agents/|skills/|prompts/|CLAUDE.md|SKILL.md"`
   f. If any output, note for framing.

2. Run: `command -v codex >/dev/null 2>&1` to check if Codex CLI is available.

3. **If Codex is available AND the EFFECTIVE tier is Small, Medium, or Large**: run the post-exec Codex `review` (REQUIRED). If the EFFECTIVE tier is Trivial: SKIP the review — proceed directly to step 4. Print this VERBATIM (substitute actual values), then run the review:

> ---
>
> **All tasks executed and verified.**
>
> [If risk signals fired: "This diff [changes N files / touches security-sensitive code / modifies CC instructions / etc.]."]
> [If no risk signals: "Clean diff — N files changed."]
>
> Running `/second-opinion review` on the full diff — required at EFFECTIVE tier Small, Medium, or Large.
>
> ---

   - Run `/second-opinion review` against the diff. Then continue with step 3a.
   - If the user has already overridden the gate via the plan checklist (see **User override** below), skip the review and continue with step 4. `skip: Trivial tier` is not a user override.

   3a. **After Codex review completes — findings gate.** If Codex returned ANY P1 or P2 findings:
   - List every finding with severity
   - Do NOT proceed to Phase 6. Do NOT dismiss findings as "pre-existing" or "not regressions"
   - Every finding must be: fixed (dispatch implementer), deferred (with explicit user approval), or explained as false positive (with reasoning)
   - After fixes, re-run Codex to verify. Only proceed when findings are resolved.
   - If no P1/P2 findings (only P3 or clean): continue with step 4.

   **Note:** `/second-opinion` edits the active plan file's Completion Checklist on completion (changes `- [ ] Second-opinion review` to `- [x]`). `/release` checks the same checkbox before pushing — if unchecked inside the pipeline, it stops and asks the user to run `/second-opinion` or explicitly skip via the checkbox.

4. **If Codex not available OR Codex review done with findings resolved**, print this VERBATIM:

> ---
>
> **All tasks executed and verified.**
>
> **Continuing to Phase 6** — completion.
>
> **Preview — offered again in Phase 6:**
> - `/retrospective` — engineering retrospective
> - `/doc-sync` — update docs to match shipped code
> - `/prompt-craft audit` — if this feature changed any skills or prompts
>
> **Shipping shortcut:** `/release` for automated release instead of manual Phase 6.
>
> ---

5. **Verify the gate is marked.** The Codex `review` run should already have updated the active plan file's `- [ ] Second-opinion review` line — `/second-opinion` does the edit on completion; the **User override** below is the manual route. Re-read the plan to confirm the line is now `- [x]` or contains a `skip:` that still holds: the user's override, or `skip: Trivial tier` at EFFECTIVE tier Trivial. If it isn't, fix the plan now: the lifecycle hook blocks pipeline completion on an open box, but lets a skip that no longer holds through.

The plan's frontmatter `status` field stays `in-progress` through this phase — it is flipped to `complete` by the orchestrator at the end of Phase 6 (see `phases/completion.md` "Final: mark plan complete"). Post-execution-review only manages the second-opinion checklist line, not the frontmatter status.

**User override:** If the user wants to skip second-opinion, edit the active plan file's Completion Checklist line to `- [x] Second-opinion review (skip: <reason>)`. The lifecycle hook reads this checkbox — verbal instructions alone will not bypass the gate. `skip: Trivial tier` is not an override: the planning worker writes it, not the user, and it holds only while the EFFECTIVE tier is Trivial. "Final tier" in `phases/execution.md` removes it when the tier rises.

**Final step — enter Phase 6.** Read `phases/completion.md` now and execute its first step. Do not stop to summarize and do not wait for a go-ahead phrase from the user — the block above is a status print, not a question, and a passing gate verdict is not a completion.
