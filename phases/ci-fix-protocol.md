# CI Fix Protocol

> Loaded from `phases/completion.md`, when a branch has been pushed, and from `/release`. Go back to the step that sent you here when CI is green, or when the user has decided what happens to the pull request.

## 1. Watch CI

```bash
PR_NUM=$(gh pr view --json number -q .number)
gh pr checks "$PR_NUM" --watch --fail-fast
```

When a watcher in the background finishes, read its output before you decide anything. It can report a new failure and not the one you already know.

If all checks pass, report the URL of the pull request with a short summary. You are done here.

## 2. Read the full log

```bash
gh pr checks "$PR_NUM"
gh run view --log-failed
```

Read all of it. The line that explains the failure is often far from the last one.

## 3. Classify the failure, then act

| Type | Signals | Action |
|------|----------------|--------|
| Lint or format | "eslint", "prettier", "ruff", "clippy", "black" | Run the linter locally, then step 4 |
| Type check | "tsc", "mypy", "pyright", "type error" | Run the type checker locally, then step 4 |
| Test failure | "FAILED", "AssertionError", "FAIL:", names of tests | Run that test locally, then step 4 |
| Build failure | "build failed", "compilation error", "Module not found" | Run the build locally, then step 4 |
| **Infrastructure or billing** | "billing", "minutes exceeded", "rate limit", "quota", "no hosted runner", "usage limit", "402", "spending limit" | Not a code problem. Tell the user now, with the exact error |
| **Permissions** | "permission denied", "403", "Resource not accessible", "token expired" | Not a code problem. Tell the user now, with the exact error |
| Environment or config | "not found" for an environment variable, "version", "unsupported engine" | Compare the CI config with the local environment and tell the user the difference |
| Unknown | None of the above | Show the user the full log and ask. Do not guess |

**A failure that is not about code is never "fixed" in code.** For infrastructure, billing, permissions and unknown failures, send no implementer, change nothing and do not run CI again. A code change cannot repair them, and it leaves a change nobody needed.

Read `~/.claude/reference/user-facing-translation.md` before you write to the user. Then:

> CI failed, and [changing code will not fix it | I cannot tell why].
>
> **Type:** [infrastructure / billing / permissions / unknown]
> **Full error:** [verbatim]
>
> 1. Keep the pull request open (you solve the problem, then CI runs again)
> 2. Close the pull request and delete the branch
> 3. Close the pull request and keep the branch (open it again later)

## 4. Send an implementer

For a code failure, dispatch `Coding Team Implementer`. You do not fix it yourself. The brief carries what "CI Fix Context" in `agents/ct-implementer.md` needs:

- the name of the failing step
- the error output, verbatim. A summary leaves out the detail that explains it.
- the files and lines it mentions
- what was already tried, on the second and third attempt

That it passes locally does not make the CI error wrong. The difference between the two is then what you are looking for.

## 5. Push and watch again

```bash
git push
gh pr checks "$PR_NUM" --watch --fail-fast
```

If it fails again, start again at step 2. A new failure caused by the fix counts as the next attempt.

## 6. At most 3 attempts

After 3 fix attempts that did not turn CI green, ask the user:

> CI still fails after 3 attempts to fix it.
>
> 1. Close the pull request and delete the branch
> 2. Keep the pull request open (you take it from here)
> 3. Let me try a different approach

## If the session ends while CI is red

A pull request with failing CI stays open only if the user chose that. If the session ends, CI is red and the user has not chosen to leave it open, close the pull request and delete its branch. This holds whatever the cause, and also when no question was asked yet, such as after a configuration failure or during fix attempt 1 or 2. A forgotten one keeps sending failure mails for as long as it is open.

1. Push what is committed on the branch of the pull request: `git push origin <branch>`. Name the branch (`gh pr view "$PR_NUM" --json headRefName -q .headRefName`), because a plain `git push` pushes the one you are on. The next command deletes the local branch too, and a fix that was never pushed would go with it. If the branch does not exist locally, there is nothing to push.
2. `gh pr close "$PR_NUM" --delete-branch`. The pushed commits stay with the closed pull request on GitHub, which can restore the branch.
3. Tell the user what you closed.

If the push is not possible, for example because the guard has not seen the tests pass, close the pull request without `--delete-branch`, keep the local branch, and tell the user that it has commits that are not on GitHub.

The same order holds when the user chooses to close a red pull request and delete its branch.
