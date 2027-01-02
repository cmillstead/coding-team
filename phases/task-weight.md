# Task Weight Ladder

> Loaded from `SKILL.md`, Step 0. Every gate that depends on the tier refers to this file.

The tier says how much process a task gets: Trivial, Small, Medium or Large. This is the only place that says how the tier is worked out and which gates run at it. A gate uses the tier and has no risk rules of its own; otherwise the same change would count as risky in one place and harmless in the next.

## 1. Work out the tier

**Tier = max(size tier, risk tier).**

1. Find the size tier in the table, from the number of files and lines.
2. Go through the risk signals below. If one applies, the risk tier is Medium, or Large if the change is also architectural.
3. Take the higher of the two. If you are unsure, take the higher one as well.

| Size tier | Definition (size only) |
|---|---|
| **Trivial** | 1 file, ≤20 lines, fully specified, no architectural decision |
| **Small** | ≤3 files, no new deps/schema/security surface |
| **Medium** | 4-10 files |
| **Large** | 10+ files OR architectural change |

### Risk signals

Risk overrides size: a change of one line that carries a risk signal is Medium at least, never Trivial or Small.

**Judge by what the change does, not by what the file is called.** The file names below are hints that help you spot a risk. They do not define it, and a name that matches none of them rules nothing out: a small authorization change in `utils.py`, a crypto change in `handler.ts` and a permission check in `middleware.go` are all Medium at least. If you are unsure whether a change has one of these effects, treat it as if it does.

| Signal | The change | Hints |
|---|---|---|
| **Security or trust boundary** | Alters authentication, authorization, session or token handling, cryptography, the handling of secrets or credentials, a permission or access check, CORS, CSP or CSRF policy, or an input trust boundary (parsing, validating or deserializing untrusted input) | `auth, session, token, crypto, encrypt, permission, secret, credential, csrf, cors, csp, middleware, guard, validate` |
| **Payment, billing or financial** | Alters payment capture, billing, charges, refunds, invoicing, pricing, or any other path that moves money or keeps financial records | |
| **Data deletion or destructive data** | Does a bulk delete, `DROP` or `TRUNCATE`, a cascade delete, an irreversible mutation, or anything else to data that cannot be undone | |
| **Public contract** | Changes an exported or public signature, an API route or endpoint, a CLI flag, a wire, JSON or protobuf format, or another contract that consumers see | |
| **Schema or data** | Any DDL, schema, migration or index change | `migrations/, schema, alembic/, prisma/` |
| **Dependency** | Adds a dependency or changes its version | `package.json, pyproject.toml, Cargo.toml, go.mod, Gemfile, requirements.txt` |
| **Instruction file** | Any edit to `phases/*.md`, `SKILL.md`, `agents/*.md`, `CLAUDE.md` or `hooks/*`. One line there can change every later run | |

Work on coding-team itself is therefore always Medium or Large. Trivial and Small are for harmless changes to source, tests and docs in other repos.

The list covers, on purpose, every kind of change that another part of the harness treats as high-stakes: "Security-sensitive tasks" in `phases/planning.md`, the signals in `phases/planning-next-steps.md` and in section 2 of `phases/post-execution-review.md`, "Ask First" in `~/.claude/CLAUDE.md`, and the checks in `hooks/write-guard.py`. None of them counts for less here.

## 2. Which gates run

| Gate | Trivial | Small | Medium | Large |
|---|---|---|---|---|
| Phase 1 dialogue (full Q→approach→approval) | SKIP | SKIP | RUN | RUN |
| Phase 2 design team | SKIP | SKIP (inline design note) | RUN | RUN |
| Phase 3 spec-doc reviewer | SKIP | SKIP | RUN | RUN |
| Phase 4 plan-doc reviewer | SKIP | RUN | RUN | RUN |
| Plan Codex `review` gate | SKIP | SKIP | RUN (required) | RUN (required) |
| QA reviewer (`ct-qa-reviewer`), with the documentation check | SKIP | RUN | RUN | RUN |
| Post-exec Codex `review` | SKIP | RUN (required) | RUN (required) | RUN (required) |
| Full-suite re-runs (Phase 6 entry + pre-push) | 1 run total | standard | standard | standard |
| Wiki article | SKIP | SKIP unless patterns | RUN | RUN |
| Decision-log prompt | SKIP | RUN | RUN | RUN |
| Completion summary file | SKIP | RUN | RUN | RUN |
| Codex `challenge` | SKIP (name in report) | SKIP (name in report) | RUN if trust-boundary | RUN if trust-boundary |

The review of each task of a plan is not in the table, because it runs at every tier (`phases/audit-loop.md`).

**A gate is skipped only because the tier says so.** A SKIP in the table is as binding as a RUN. "It is a simple change" without a tier is not a reason to skip anything. There are four other cases:

- **The user brings a finished spec or plan.** It replaces the phases before the entry point that the routing table in `SKILL.md` gives. Every gate from there on runs by tier. A plan also needs its own reviews; Step 1 in `SKILL.md` and "Before the first task" in `phases/execution.md` see to that.
- **The user skips a gate,** or **Codex is not installed.** The phase files say what to do then.
- **The local route** (the routing table in `SKILL.md`). It has no plan and no tasks, so Phase 4, Phase 5 with its edit table, and the review of each task do not apply. All gates on the finished work run by tier, with one exception: at final tier Trivial or Small, your own reading of the whole diff, new files included, takes the place of the task review and of QA. Look for weakened tests, unrelated edits and outdated docs as well, for a changed behaviour without a test that can fail, and for mocks in tests: the local model runs with the hooks off, so the guard against mocks did not see its edits.

  If the final tier is Medium or above, the work is owed one fresh review after all, by `Coding Team Spec Reviewer` (`phases/audit-loop.md`, from step 3). Its brief says that there is no implementer's report. Then the gates on the finished diff run: QA, Codex, and `challenge` where it applies. Design, the plan review and Codex on the plan are not made up for.

**Codex `challenge`** runs at Medium and Large when the diff touches a trust boundary, which means that it carries one of the first three risk signals: security or trust boundary, payment, or data deletion. Each of those makes a change Medium at least, so nothing that needs a challenge can end up in the two SKIP columns. Whether it runs is decided here, so do not ask the user. When it is skipped at Trivial or Small, the completion report names it with its command, `/second-opinion challenge` ("Gates not run" in `phases/completion.md`).

## 3. Planned tier and final tier

The tier from planning is a floor. Work grows while it is built, and a risk can first show up in the code, so the finished diff may need gates that the plan did not.

Work the tier out a second time after the last task and before the QA review, which is the first gate that depends on it. Use the same size table and the same risk signals, now on the real diff:

**final tier = max(planned tier, tier of the actual diff)**

Some phase files call it the effective tier. It is the same thing.

It only ever moves up: a diff that grew gets the gates of its real size, and a risk that was planned stays. Judge the risk by reading what the diff does, not by searching for file names. "Final tier" in `phases/execution.md` has the commands. Do this once, so that every later gate works with the same answer.

| Gate | Uses |
|---|---|
| Dialogue, design team, spec reviewer, plan reviewer, Codex on the plan | Planned tier. There is no diff yet |
| QA reviewer, Codex on the finished diff, everything in Phase 6 | Final tier |

When you have the planned tier, go back to `SKILL.md` and go on with Step 1.
