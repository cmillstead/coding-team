# Resuming a Session

> Loaded from `SKILL.md`, Step 1, when the user wants to go on with work that has begun, also when a handoff or a summary says where it stands. A request that fits a more specific row of the routing table there, such as PR feedback or a bug, goes by that row instead. Step 5 says where to go on, in place of the routing table there. If there is no plan or spec for it, go back to `SKILL.md`, Step 3.

You remember nothing of the earlier session. What it did is in the repo, so look there. A summary or a handoff tells you where to look; it is not proof. Do not guess file names.

## 1. Pull requests left with failing CI

First see how long the work has been lying still:

```bash
HOURS_SINCE=$(( ($(date +%s) - $(git log -1 --format="%ct" HEAD)) / 3600 ))
```

At 24 hours or less the work is recent, so skip this step and say so in one line. Otherwise look for pull requests that were left behind:

```bash
gh pr list --state open --author @me --json number,title,headRefName,statusCheckRollup 2>/dev/null | jq -r '.[] | select(.statusCheckRollup != null) | select([.statusCheckRollup[].conclusion // empty] | any(. == "FAILURE")) | "#\(.number) [\(.headRefName)]: \(.title)"'
```

If there are any, ask:

> **Open pull requests with failing CI:**
> - [list each]
>
> 1. Close them and delete their branches
> 2. Fix them first
> 3. Leave them as they are

- **1:** for each of them, follow the order in the last section of `phases/ci-fix-protocol.md`, with the number from the list as the `$PR_NUM` in its commands: first `git push origin <branch>` with the branch in the brackets, which is usually not the one you are on, then close. Closing deletes the local branch too, and commits that were never pushed would go with it. If the branch does not exist locally, there is nothing to push
- **2:** before the original task, for each of them: with a clean tree, check out its branch (the one in the brackets), because the CI protocol works on the pull request of the current branch. Then look into the failure with `phases/ci-fix-protocol.md`. If the tree is not clean, first ask the user what to do with the open work. Do not stash it silently, because step 3 looks for it with `git status`. After the last of these pull requests, go back to the branch you were on before, and only then go on with the original task
- **3:** go on with what the user asked for

If there are none, or `gh` is not available, say so in one line and go on.

## 2. Find the plan

Plans are in the **main repo**, not in a worktree:

```bash
MAIN_ROOT=$(git rev-parse --path-format=absolute --git-common-dir | sed 's/\/.git$//')
grep -m 1 -H '^# ' "$MAIN_ROOT"/docs/plans/*.md
grep -m 1 -H '^status:' "$MAIN_ROOT"/docs/plans/*.md
```

The first `grep` gives the title of each file, however long the frontmatter above it is. Files that end in `-design.md` are specs, the others are plans. A plan with `status: in-progress` is the likely one. Match by what the plan is about, not by its file name. If more than one fits, show the user a numbered list and ask.

If the plan is not there, or is not `complete`, look on the branches too. In a repo that tracks plans, a newer version may be on the feature branch, and then that one counts. This lists the changes to plans that are on a branch and not in the main checkout, newest first:

```bash
git -C "$MAIN_ROOT" log --branches --remotes --not HEAD --source --oneline --name-only -- docs/plans/
```

If the plan of this feature is listed, read it on the branch of its first entry: `git -C "$MAIN_ROOT" show <branch>:<path>`. Otherwise the file in the main checkout counts, also when it has changes that are not committed.

Then read the whole plan. If it is empty, cut off, or has no `## Tasks` section, tell the user what is wrong with it and ask how to go on.

Give implementers the full path of anything in `docs/plans/`: from a worktree they cannot see it.

## 3. Find out what is built

1. Find the branch and the worktree of the feature: `git worktree list --porcelain` and `git branch --all`. The current checkout may be a different one. `gh pr list --state all --head <branch>` shows whether it has a pull request and whether that is merged.
2. Match commits to tasks, by the name of the task in the message and by the files the task lists. Note the last task that has commits.
3. Look at `git status` in every worktree. "Check the report" in `phases/execution.md` says which paths were dirty before the work began. Anything else is unfinished work: keep it, and give it to the implementer together with the task it belongs to.
4. Run the test suite.

## 4. Find out which checks are done

A commit shows that something was built. It does not show that it was reviewed. "The plan" here and in step 5 is the version that counts by step 2. This is what proves a check:

| Check | Proof |
|---|---|
| Review of the plan | The review table in the plan, with the row "Plan Doc Review", or the plan is `in-progress` |
| Codex on the plan | The plan is `in-progress`. It is set to that only after both reviews. The review table does not prove this one |
| Review of a task, with its fix and fix look | The **next** task has commits, because a task starts only when the one before it is closed. So the last task with commits has no proof of its own |
| Full suite and linter on the finished branch | None. Run them |
| QA review, and Codex on the finished diff | `- [x] Second-opinion review` in the plan, without a `skip:`. Codex runs after QA, so the tick proves both. If code was committed after the plan file last changed, the tick does not cover it, and both run again. "Is the tick newer than the code" below says how to compare |

A skip on that line, whoever set it, says nothing about QA.

**Is the tick newer than the code?** Compare two times, in seconds:

- **The plan.** If the version on a branch counts, the time of its last commit there: `git -C "$MAIN_ROOT" log -1 --format=%ct <branch> -- <plan>`. If the file in the checkout counts, and git tracks it and it is unmodified, the time of its last commit: `git -C <checkout with the plan> log -1 --format=%ct -- <plan>`. The file time is no use then, because switching branches renews it. Otherwise the file time: `python3 -c "import os,sys; print(int(os.path.getmtime(sys.argv[1])))" <plan>`.
- **The code.** The last commit on the feature branch that changed something other than the plan and the completion records: `git -C <worktree> log -1 --format=%ct <branch> -- . ':!<plan, from the repo root>' ':!docs/retros' ':!memory/decisions' ':!docs/team-memory*.md'`.

The tick covers the code only if the plan's time is the later one. If the two are equal, or you are in doubt, run both checks.

A handoff counts as proof only if it names the check and the commits it covered, and git shows those commits with nothing added to the task since. "Reviewed" on its own is not enough.

**A check without proof is run.** Running a review twice costs minutes. Leaving one out loses a gate, and nobody notices.

## 5. Where to go on

Take the first row that fits.

| What is on disk | Go on at |
|---|---|
| The plan is `complete` | The feature is done. Tell the user |
| The branch is merged | Tell the user. If the plan is still `in-progress`, finish steps 6 and 7 in `phases/completion.md` |
| A pull request is open, and the tick in the plan proves QA and Codex | Tell the user, and go on with "CI Fix Protocol" in `phases/completion.md` and the steps after it |
| A spec (`*-design.md`) and no plan | Step 2 in `phases/spec-review.md`, the review of the spec |
| The plan is `planned`, and no task has commits | With the review table in the plan: the first step in `phases/planning-next-steps.md`. Without it: "Review the plan" in `phases/planning.md`, then on from there |
| The plan is `in-progress`, and no task has commits | The first step in `phases/execution.md`. The plan is already armed, so do not arm it again |
| Some tasks have commits | "Review, triage, fix" in `phases/execution.md` for the last of them, then the next task |
| All tasks have commits, and nothing proves QA and Codex | "Review, triage, fix" in `phases/execution.md` for the last task, then "After the last task" from its first step |
| All tasks have commits, and the tick proves QA and Codex | The first step in `phases/completion.md` |

- If the version on a branch counts and there is work left, check out that branch in the main checkout first. The hooks read the plan there, and without it the gates are off.
- Leave out a check in this table only if step 4 gives proof for it.
- To review the last task, take its whole range: from the last commit of the task before it, or from where the branch began, to its own last commit. The implementer's report is gone, so say that in the brief.
- If tasks have commits but the plan is still `planned`, its gates were never on. Arm it first, as `phases/execution.md` describes.
- The list of items that were corrected after a fix look may be gone too. If no handoff has it, say so in the QA brief.

Before you go on, print this with the real values:

> **Resuming:** <feature name from plan title>
>
> **Branch:** `<current branch>`
> **Plan:** `<path to plan file>`
> **Phase:** <detected phase> (<phase name>)
> **Progress:** <Tasks 1-N of M complete (last commit: <short sha> <message>)> OR <No tasks started yet>
> **Checks without proof:** <what will be run again, or none>
> **Next:** <Task N+1: <task name>> OR <the review or phase step>
> **Tests:** <All passing | N failures | not yet checked>

## 6. What changed in the meantime

At 24 hours or less since the last commit on the feature branch, skip this step. Otherwise:

1. See what landed on the base branch:
   ```bash
   git fetch origin main
   git log --oneline $(git merge-base HEAD origin/main)..origin/main
   ```
2. See whether decisions were recorded there, and read the new ones:
   ```bash
   git log --diff-filter=A --name-only --format="" $(git merge-base HEAD origin/main)..origin/main -- "memory/decisions/"
   ```
3. If anything landed, tell the user, and go on without waiting for an answer:

> **Since your last session:** N commits landed on main.
> [one line on the changes that matter here, and any new decisions]
>
> If one of them affects this work, tell me. I am going on.

Now go on at the place step 5 gave you.
