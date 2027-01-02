# Second Opinion — Reference

> Loaded from `skills/second-opinion/SKILL.md`, which names the section for each step. Go back there after reading.

## Codex Command Examples

### Review: diff against the base branch

Mode 1 in SKILL.md says what `<base>` is.

```bash
REVIEW_ID=$(uuidgen | tr '[:upper:]' '[:lower:]' | head -c 8)
codex review --base <base> 2>&1 | tee /tmp/second-opinion-review-${REVIEW_ID}.txt
```

Note: `codex review` runs an opinionated review automatically — custom instructions cannot be passed with `--base`. For custom-prompted reviews, use Mode 3 (consult) with an explicit `git diff --merge-base <base>` command.

### Review: uncommitted changes
```bash
codex review --uncommitted 2>&1 | tee /tmp/second-opinion-review-${REVIEW_ID}.txt
```

### Review: plan file
```bash
REVIEW_ID=$(uuidgen | tr '[:upper:]' '[:lower:]' | head -c 8)
codex exec \
  "Review the implementation plan at <plan-file-path>. Focus on:
1. Correctness — will this plan achieve the stated goals?
2. Risks — what could go wrong? Edge cases? Data loss?
3. Missing steps — is anything forgotten?
4. Alternatives — is there a simpler or better approach?
5. Security — any security concerns?

Be specific and actionable.
End with exactly: VERDICT: APPROVED or VERDICT: REVISE" \
  < /dev/null 2>&1 | tee /tmp/second-opinion-review-${REVIEW_ID}.txt
```

#### Verification gate (used by both revision loops)

After you have applied fixes for Codex findings, in a plan or in code, the project's own checks are green before you re-dispatch to Codex. This holds before every re-dispatch, and for a one-line fix too, because those cause regressions as well. At the end is too late: a regression from one round has to be caught before the next one, which would only find again what you already broke.

1. **Find the commands.** Look for this repo's real test, lint and typecheck commands in its build manifest or CI config: `package.json` scripts, `Cargo.toml` (`cargo test`/`cargo clippy`), `go.mod` (`go test`/`go vet`), `pyproject.toml`, `Makefile`, `pom.xml`/`build.gradle`, or `.github/workflows`/`CLAUDE.md`. It may be another ecosystem than Node or Python.
2. **Baseline first.** Before you apply this round's fixes, run the commands and note what already fails.
3. **Run them again after your fixes** with the Bash tool. Read the full output.
4. **Green:** re-dispatch to Codex.
5. **A new failure that is not in the baseline:** you caused it in this round. Fix it locally and run the checks again before you re-dispatch.
6. **Red only because of failures from the baseline:** do not keep looping. Name the failing command and say which failures were there before and which are new, and re-dispatch without a green run only with the user's approval. Old failures do not excuse you from checking your own changes. If a failure looks intermittent (it passes on a clean re-run with no change), treat it as flaky: re-run once to confirm, and a green run then needs no approval.
7. **The project has no runnable test, lint or typecheck command:** say so, for example "No verification command found in the repo's build manifests or CI config — proceeding without local verification", and go on.

The baseline is about failing **checks** only. It says nothing about Codex **findings**: a finding gets an outcome however old the problem is ("Rules" in SKILL.md).

### Iterative revision (plan review only)

If Codex returns VERDICT: REVISE:
1. Read Codex's feedback
2. Revise the plan. Address each issue with real improvements
3. Pass the "Verification gate" above
4. Summarize revisions for the user
5. Re-submit using session resume:

```bash
codex exec resume ${CODEX_SESSION_ID} \
  "I've revised the plan based on your feedback. Updated plan is at <plan-file-path>.
Changes made: [list specific changes]
Please re-review. End with VERDICT: APPROVED or VERDICT: REVISE" \
  < /dev/null 2>&1 | tee /tmp/second-opinion-review-${REVIEW_ID}.txt
```

At most 2 rounds (SKILL.md, Mode 1). If `resume` fails (session expired), fall back to a fresh `codex exec` with prior context in the prompt.

### Record PAUL plan-review PASS

**When:** the target of the Mode 1 review is a PAUL plan, which means that its path ends in `-PLAN.md` (PAUL plans live under `.paul/phases/<phase>/`), and the most recent Codex verdict is `PASS` or `APPROVED`. A diff review or any other plan needs no record.

**Only for the bytes that Codex approved.** When you record, the plan on disk is byte-identical to the one Codex reviewed when it gave that verdict. If you changed anything after that, also to fix "minor findings" that came with an APPROVED verdict, have Codex review the edited plan again ("Iterative revision (plan review only)" above) and get a clean PASS or APPROVED on the final bytes first. The record holds the hash of the plan. A hash of content that Codex has not seen would vouch for unreviewed text, and `/paul:apply` relies on it.

**How:** run the recorder exactly once, after the final PASS. Do not run it after a REVISE round.

```bash
python3 ~/.claude/skills/coding-team/hooks/_lib/paul_review_record.py \
  --plan "<ABS_PLAN_PATH>" \
  --reviewer codex \
  --rounds <N> \
  --session "<id>" \
  --detail "<one line>"
```

- `<ABS_PLAN_PATH>` — the absolute path of the plan file reviewed.
- `<N>` — the number of Codex rounds this review actually took (1 if it passed on the first dispatch).
- `<id>` — the current session/review id (e.g. `${REVIEW_ID}`).
- `--detail` — a one-line summary of the verdict.

The recorder computes the hash itself and writes `<plan-basename>.review.json` next to the plan. Exit 0 = success. Always use the script; do not write the hash or the file by hand.

**Why:** `/paul:apply` (via `hooks/paul-apply-review-guard.py`) applies a plan only if this `<plan>-PLAN.review.json` is there with a PASS. If the step is forgotten, the plan stays blocked; a bad plan never gets through because of it.

This record and the checklist line of a coding-team plan in `docs/plans/` are two different gates. A review may need one of them, both or neither ("When the review is finished" in SKILL.md).

### Iterative revision (diff / code-fix review)

When a diff/code review (`codex review --base <base>`, `codex review --uncommitted`, or a `codex exec` diff review) returns findings you intend to fix and re-review:
1. Read Codex's findings.
2. Apply fixes to the diff.
3. Pass the "Verification gate" above. This loop introduces regressions more often than any other.
4. Summarize the fixes you made in response to the findings (so the re-review has visibility into what changed).
5. Re-dispatch the diff review: `codex review --base <base>` (or `--uncommitted`), or `codex exec` with the updated `git diff --merge-base <base>`. Capture output as usual.

At most 2 rounds (SKILL.md, Mode 1, which also says what happens to findings that are still open).

### Challenge: adversarial review
```bash
REVIEW_ID=$(uuidgen | tr '[:upper:]' '[:lower:]' | head -c 8)
# Challenge escalates reasoning effort to xhigh; the global default stays high (~/.codex/config.toml).
codex exec \
  -c model_reasoning_effort=xhigh \
  "You are an adversarial code reviewer. Your job is to BREAK this code.

Run 'git diff --merge-base <base>' to see what this branch changes, then read the surrounding codebase for context.

For each changed file, try to construct:
1. Inputs that cause crashes, panics, or unhandled exceptions
2. Sequences of operations that corrupt state
3. Race conditions under concurrent access
4. Payloads that bypass validation or escape sanitization
5. Edge cases the tests don't cover

For each attack vector you find, provide:
- The exact input or sequence
- What breaks
- Severity (P1 critical / P2 high / P3 medium)

Be specific. Show the attack, not just describe the category." \
  < /dev/null 2>&1 | tee /tmp/second-opinion-challenge-${REVIEW_ID}.txt
```

### Consult: open-ended question
```bash
REVIEW_ID=$(uuidgen | tr '[:upper:]' '[:lower:]' | head -c 8)
codex exec \
  "<user's question>

Read the codebase for context. Give a specific, actionable answer." \
  < /dev/null 2>&1 | tee /tmp/second-opinion-consult-${REVIEW_ID}.txt
```

For follow-ups: `codex exec resume ${CODEX_SESSION_ID} "FOLLOW-UP QUESTION" < /dev/null`

## Mode 2: Challenge (adversarial)

Codex tries to break your code, with the prompt under "Challenge: adversarial review" above: inputs that crash it, sequences that corrupt state, race conditions, ways around validation, untested edge cases.

Present the results grouped by severity. P1 findings block, and P2 findings are addressed before you go on. In a pipeline run, the triage table in `phases/audit-loop.md` decides instead.

### Cleanup
```bash
rm -f /tmp/second-opinion-challenge-${REVIEW_ID}.txt
```

## Mode 3: Consult (open-ended)

Ask Codex an open question about the codebase, with the prompt under "Consult: open-ended question" above. For follow-ups, use `codex exec resume ${CODEX_SESSION_ID} "FOLLOW-UP QUESTION" < /dev/null`, so that Codex keeps the conversation.

### Cleanup
```bash
rm -f /tmp/second-opinion-consult-${REVIEW_ID}.txt
```

## Cross-Model Analysis

When both Claude and Codex have reviewed the same code, show how their findings compare:

```
## Cross-Model Analysis

### Consensus (both models agree)
- [finding] — high confidence, fix these first

### Codex-only
- [finding] — different training may have caught something Claude missed. Investigate.

### Claude-only
- [finding] — Codex didn't flag this. Could be a Claude-specific concern or a Codex blind spot. Evaluate.

### Disagreements
- [topic] — Claude says X, Codex says Y. [Your assessment of who's right and why.]
```

## Pipeline Integration Points

The matrix in `phases/task-weight.md` says at which tier each of these runs. Where it says RUN, the gate is required, so run it without asking. Where it says SKIP, do not offer it. Only the user can skip a required gate, and the phase file says how.

| Gate | Phase file |
|---|---|
| `review` of the plan, after the plan reviewer and before Phase 5 | `phases/planning-next-steps.md` |
| `review` of the finished diff, after the QA review | `phases/post-execution-review.md` |
| `challenge` of the finished diff, when it touches a trust boundary | `phases/post-execution-review.md` |

A review has at most 2 rounds here too (SKILL.md, Mode 1). If Codex is not installed or cannot run, the phase file says what to do.

## Post-Review: Learning Capture

After every Codex review (any mode), before cleanup. Steps 1–3 capture patterns, so they need findings. Step 4 logs the run and follows every Mode 1 review: on a pass with zero findings, go straight to it with `findings: []`.

1. Read `skills/second-opinion/codex-learnings.d/_header.md` and every TOP-LEVEL entry file in `codex-learnings.d/` (glob top-level `*.md`, exclude `_header.md`; `_graduated/`/`_retired/` subdirs hold ARCHIVED entries excluded from the live set) to know the live IDs.
2. For each finding Codex raised: does it match an existing pattern (any existing P## / C## entry)?
   - **Yes**: no new entry. Pre-flight should have caught it. If it didn't, check why and tighten the description in the existing entry file.
   - **No**: is this a one-off or a recurring class of mistake?
     - **One-off** (project-specific logic error): skip
     - **Recurring** (would apply to other plans/code): write a new file in `codex-learnings.d/`. Do not add it to a file that others share.
       - **Filename:** `<YYYYMMDD-HHMMSS>-<rand4>-<slug>.md`, for example `20260619-143022-a3f1-path-equality-mismatch.md`. The timestamp is the current UTC datetime. Generate `<rand4>`, do not pick it: `python3 -c "import secrets; print(secrets.token_hex(2))"`. It keeps two sessions that write in the same second apart.
       - **ID:** the canonical ID is the entry's FIRST H1 heading (`# C29`), not the filename. `build-digest.py` groups and orders by that heading.
       - **Content:** the `# P##`/`# C##` heading, the `@tags:` token (category + `provable`/`reasoning-shape` + scope), the pattern description, and the "Check before dispatch" body, all written when the file is created (see the capture footer in `_header.md`). If no existing category fits, add the new category to the enum and battery in `_header.md` in the same session.
3. Report: `Learning capture: added C15 (<name>)` or `Learning capture: no new patterns`

4. **Log the run.** Do this after every Mode 1 review that presented a `PASS|FAIL|APPROVED|REVISE`
   verdict, for a plan or a diff. Mode 2 (challenge) and Mode 3 (consult) have neither a `plan|diff`
   mode nor a verdict, so there is no valid record to write for them.

   Build one record per review, not per round, and append it with
   `~/.claude/bin/harness codex --log '<json>'`, run from `$REPO_ROOT`:
   - `mode`: `plan` (plan/prose review) or `diff` (code/diff review) — the same mode pre-flight derived.
   - `verdict`: the verdict you presented (`PASS|FAIL|APPROVED|REVISE`).
   - `preflight`: the `applicable` / `dismissed` / `fixed` ID lists from the pre-flight classification
     (Step 1), each as a JSON array of **bare entry IDs** — strip any audit-line annotation, e.g.
     store `"c01"`, not `"c01 N/A(scope-mismatch:diff vs plan)"`. Example: `["c01","p33"]`.
   - `findings`: one object per Codex finding, or `[]` when there was none:
     `{ "severity": "<P1..P4>", "class": "<id>|novel" }`. `class` is the ID of the existing entry the
     finding matched in step 2, or `novel`. The writer requires only `class` and does not check
     `severity`; give both.
   - `target` (optional): the basename of the active plan or target, or null.
   - `round` (optional) and `round_count` (optional but recommended): the number of the final round and
     the total number of rounds. For a converged review they are equal. A row without `round_count`
     is "not captured" in the accounting of frontier spend.

   **The log never blocks the review or changes its verdict.** On a non-zero exit: if stderr shows
   malformed JSON, fix the JSON and log once more. If `harness codex` is not found, or it still
   fails for another reason such as a write-path error, say so once and go on.

## Model Selection

Default: Codex CLI default model (no `-m` flag). User can override with `-m MODEL`:
- `/second-opinion review o4-mini` — cheaper, faster
- `/second-opinion challenge o3` — maximum reasoning for adversarial mode

If default returns low-quality results, suggest retrying with a stronger model.
