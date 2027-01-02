---
name: release
description: "Use when a finished branch should ship, with or without the coding-team pipeline: 'ship it', 'create a PR', 'release this', 'merge', 'land it', 'merge and clean up'. Syncs with the base branch, runs tests and linter, checks the second-opinion gate, reviews the diff, pushes, creates the PR and watches CI. Merges only when you say so. Does NOT version bump or update CHANGELOG."
---

# /release — Ship a Finished Branch

You take a finished feature branch to a pull request with green CI, and merge it when the user says so. This is the way to ship any branch, whether the pipeline built it or not.

## Where to start

| Situation | Start at |
|---|---|
| The user says "merge", "land it" or "merge and clean up", and `gh pr view --json number,state -q '.number'` finds a PR for this branch | Step 7, then step 8 |
| Everything else | Step 1. If a plan is `in-progress`, step 0 first |

Before step 1, the branch has to be ready:

- **It is a feature branch.** On main or master, create one first. Nothing is pushed to those directly.
- **Everything is committed.** Otherwise part of the work stays behind.
- **The tests pass.** If you know that one fails, fix that first.

## Workflow

0. **Stop agents that are still running** if you come straight from Phase 5, with a plan `in-progress`. "Agent Teardown" in `phases/completion.md` says how. When the release is done, go back to that file: it saves the records and closes the plan.

1. **Detect base branch:**
   ```bash
   BASE=$(gh pr view --json baseRefName -q .baseRefName 2>/dev/null || gh repo view --json defaultBranchRef -q .defaultBranchRef.name 2>/dev/null || echo "main")
   ```

2. **Sync base branch:**
   ```bash
   git fetch origin "$BASE"
   git merge "origin/$BASE" --no-edit
   ```
   If there are merge conflicts, stop and report them. Do not force a resolution: which side is right is often the user's decision.

3. **Run the full test suite** with the project's own test command. If tests fail, stop and report. A PR is never created with failing tests.

4. **Run the linter** with the project's own lint command. Fix what is trivial to fix, run it again, and go on when it is clean.

4b. **Second-opinion gate (active plan only):**
    Detect the active plan file (the unique plan in `docs/plans/` whose YAML frontmatter declares `status: in-progress`). The frontmatter must start at byte 0 (after an optional UTF-8 BOM), matching the hook's Python helper.
    ```bash
    MAIN_ROOT=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null | sed 's|/.git$||')
    ACTIVE_PLAN=
    AMBIGUOUS=0
    if [ -n "$MAIN_ROOT" ] && [ -d "$MAIN_ROOT/docs/plans" ]; then
        in_progress_count=0
        for plan in "$MAIN_ROOT/docs/plans"/*.md; do
            [ -r "$plan" ] || continue
            # YAML frontmatter must start at byte 0 (or after BOM); awk reads only that block
            # Use sprintf %c for BOM (portable: BSD awk regex does not interpret \xNN escapes)
            if awk '
                BEGIN{n=0; bom=sprintf("%c%c%c", 239, 187, 191)}
                NR==1 {
                    if (substr($0, 1, 3) == bom) $0 = substr($0, 4)
                    if ($0 !~ /^---[[:space:]]*$/) exit 1
                    n=1
                    next
                }
                n==1 && /^---[[:space:]]*$/ {exit}
                n==1 && /^status:[[:space:]]*in-progress[[:space:]]*$/ {found=1}
                END {exit !found}
            ' "$plan" 2>/dev/null; then
                in_progress_count=$((in_progress_count + 1))
                ACTIVE_PLAN="$plan"
            fi
        done
        if [ "$in_progress_count" -gt 1 ]; then
            AMBIGUOUS=1
            ACTIVE_PLAN=
        fi
    fi
    ```
    - **`AMBIGUOUS=1`:** stop and print "BLOCKED: multiple plans claim `status: in-progress` in docs/plans/. Resolve by marking stale plans `status: complete` before retrying /release."
    - **`ACTIVE_PLAN` is empty:** no plan is running, so this step does not apply. Go on with step 5.
    - **`ACTIVE_PLAN` is set:** look at the line in its Completion Checklist:
      ```bash
      grep -E '^- \[[ x]\] Second-opinion review' "$ACTIVE_PLAN"
      ```

      | The line | What to do |
      |---|---|
      | There is none, as in older plans | The gate is settled. Go on with step 5 |
      | It is one of the entries that settle "The Codex gate" in step 1 of `phases/completion.md` | The gate is settled. Go on with step 5 |
      | Anything else, also a `skip:` that no longer holds | Print: "Second-opinion gate not completed. Active plan: $ACTIVE_PLAN. Running `/second-opinion review` now." Then run it. The gate is required, so do not ask |

      Check a skip against the facts, not against its wording. `skip: Trivial tier` counts only if the final tier is still Trivial ("Final tier" in `phases/execution.md`), and `skip: Codex not installed` only if Codex is still not installed.

      After the review:
      - **PASS:** the line is now `- [x]`. `/second-opinion` ticks it; do it yourself if it is still open. Go on with step 5.
      - **FAIL:** stop and report the findings. Nothing is pushed while the gate is open.
      - **Codex is missing or cannot run:** section 1 of `phases/post-execution-review.md` says what to do.

5. **Review diff:**
   ```bash
   git diff "$BASE"...HEAD --stat
   git log "$BASE"..HEAD --oneline
   ```
   Summarize: N files changed, M commits, key changes.

6. **Push and create PR:**
   ```bash
   git push -u origin HEAD
   gh pr create --title "<title>" --body "<summary with test plan>"
   ```
   The body always has a test plan. Force-push only if the user has agreed to it, because it can overwrite commits on the remote.

7. **Wait for CI and verify:**
   ```bash
   PR_NUM=$(gh pr view --json number -q .number)
   gh pr checks "$PR_NUM" --watch --fail-fast
   ```
   - **All checks pass,** or the repo has no CI: report the PR URL and a summary, and wait. The user decides when to merge.
   - **A check fails:** follow `phases/ci-fix-protocol.md` from its step 2. It sorts out the failure, says which ones no code change can fix, sends the implementer, and watches CI again after each fix. After 3 failed attempts it asks the user what happens to the PR; do not close it on your own. Its last section has the order for closing one, so that no commit is lost.
   - Send the implementer with the Agent tool. Do not start `/coding-team` from here: it ends in a release itself, and the two would call each other.

8. **Merge, when the user says so.** Green CI alone is not a reason to merge. Merge when the user has asked for it and one of these is true: CI passed in step 7, no CI checks are configured, or the user said "merge" after seeing that CI is red.
   ```bash
   PR_NUM=$(gh pr view --json number -q .number)
   FEATURE=$(git rev-parse --abbrev-ref HEAD)
   gh pr merge "$PR_NUM" --merge --delete-branch
   ```
   Run from inside the repo, this normally switches you to `$BASE` and deletes the local feature branch as well. Confirm where gh left you, and act only if it did not clean up:
   ```bash
   git rev-parse --abbrev-ref HEAD   # expect "$BASE"
   ```
   - **On `$BASE`:** you are back. If it is behind origin, catch up with `git pull --ff-only origin "$BASE"`. The git-safety-guard allows `--ff-only` there and blocks a plain `git pull` or a merge.
   - **Not on `$BASE`,** for example because you merged with `-R` or from outside the repo, so that gh changed only the remote: fetch before the checkout, otherwise you land on a stale base. The guard does not block a fetch.
   ```bash
   git fetch origin "$BASE":"$BASE"   # fast-forward LOCAL base to the merged origin/base via a FETCH
   git checkout "$BASE"
   git branch -d "$FEATURE"           # only if the local feature branch still exists
   ```
   Report: "Merged PR #N into $BASE. Branch deleted."

   **If the change spans both the submodule and the root repo,** follow `pointer-amend-recipe.md` (next to this file, in `skills/release/`) before you push root. The pointer does not update itself: without the amend, root records a stale submodule tip.
