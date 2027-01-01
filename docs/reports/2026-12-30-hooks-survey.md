# coding-team hooks layer — survey (2026-12-30)

Repo: `/Users/cevin/.claude/skills/coding-team`. Read-only survey; nothing edited or committed.

## 0. What was read, and what was not

Read in full: every `hooks/*.py` (21 files), `hooks/ci-orphan-detector.sh`, every `hooks/_lib/*.py` (12 files),
`scripts/deploy.sh`, `scripts/check-model-tiers.py`, `scripts/check-indexes.py`, `.github/workflows/ci.yml`,
`pyproject.toml`. From `~/.claude/settings.json` only the `hooks`, `statusLine`, `model` keys and the *names* of
hook-related env flags were extracted (via `jq`); no other env values were printed.

Not read: `hooks/tests/*` bodies (names + line counts only), `scripts/statusline-command.sh` (not in scope; one grep hit only),
the five non-repo hooks the dispatchers call (`session-capture-check.py`, `proactive-recall.py`, `mid-session-recall.py`,
`context-staleness-check.py`, `weekly-synthesis-check.py` — they live in `~/.claude/hooks/` as real files, not in this repo).

Claims marked **(unverified)** were inferred, not observed. Claims about how Claude Code treats hook output come from
the current hooks docs at https://code.claude.com/docs/en/hooks (fetched during this survey), not from a live probe.

### Side effect of the requested test run (disclosure)
`python3 -m pytest -q` is not side-effect-free on this machine. The run appended to three real, non-repo files:
- `~/.claude/security/phase-gate-overrides.log` (last line is a `pytest-of-cevin/.../test_override_log_written_when0` path, timestamp of my run)
- `~/.config/codesight-mcp/usage.log` (last lines `search-symbols test-repo dispatcher ok`, timestamp of my run)
- `/tmp/builder-self-check.log` (unverified that my run added to it; its last line is a test path)
`git status --short` in the repo is clean afterwards. This is itself a finding (§5, smell S9).

## 1. Test suite

`python3 -m pytest -q -p no:cacheprovider` from repo root:
**1687 passed, 18 skipped, 1 xfailed, 0 failed — 185.29 s wall (3:05)**; 80 s user + 53 s sys (most time is subprocess spawning).
`ruff check --no-cache .` → "No issues found".

Size: hooks + `_lib` = **11,651 lines**; `hooks/tests` = **23,655 lines** (37 files). Tests are 2.0x the code.
CI (`.github/workflows/ci.yml:60-68`) runs `hooks/tests/` minus `test_prompt_dispatcher.py`, on Python 3.11 + 3.12, plus ruff (E,F only; no mypy).

## 2. What is actually registered

`~/.claude/settings.json` registers exactly four hook commands, all `matcher: ""`:

| Event | Command | settings.json line |
|---|---|---|
| PostToolUse | `python3 ~/.claude/hooks/posttooluse-dispatcher.py` | :186 |
| PreToolUse | `python3 ~/.claude/hooks/pretooluse-dispatcher.py` | :197 |
| SessionStart | `python3 ~/.claude/hooks/session-start-dispatcher.py` | :208 |
| UserPromptSubmit | `/Users/cevin/.pyenv/versions/3.11.14/bin/python3 /Users/cevin/.claude/hooks/prompt-dispatcher.py` | :219 |

No `PostToolUseFailure`, `Stop`, `SubagentStop`, `PreCompact` or `SessionEnd` hook is registered.
`settings.json:13` sets **`GIT_SAFETY_ALLOW_COMPOUND=1`** in `env` (see finding F3).

`~/.claude/hooks/` entries are relative symlinks into this repo, except three hooks that are run straight from the
source dir and have no symlink: `clean-tree-gate.py`, `engram-pretool-inject.py`, `engram-session-start.py`.

Routing (every tool call passes through a dispatcher because the matcher is empty):

- **PreToolUse** (`pretooluse-dispatcher.py:184-285`), first-response-wins:
  - `Agent` → `paul-apply-agent-guard.py` → `codesight-hooks.py`
  - `Read` → `engram-pretool-inject.py`
  - `Edit|Write` → `clean-tree-gate.py` → `write-guard.py` → `engram-pretool-inject.py`
  - `Bash` → `git-safety-guard.py` → `rtk hook claude` (external binary at `/opt/homebrew/bin/rtk`)
  - anything else → nothing (still pays one Python start, ~0.15 s measured)
- **PostToolUse** (`posttooluse-dispatcher.py:215-225`), run-all-and-merge:
  - `Bash` → `loop-detection.py`, `lint-warning-enforcer.py`, `ci-watch-arm.py`
  - `Skill` → `coding-team-lifecycle.py`
  - `Write|Edit` → `codesight-hooks.py`, `builder-self-check.py`
  - `mcp__codesight__query` → `codesight-hooks.py`
- **SessionStart** (`session-start-dispatcher.py:76-91`): `hook-health-check.py`, `deploy-drift-check.py`,
  `ci-orphan-detector.sh`, `context-staleness-check.py`*, `weekly-synthesis-check.py`*, `engram-session-start.py` (* = not in this repo)
- **UserPromptSubmit** (`prompt-dispatcher.py:35-41`, in-process via `runpy`): `paul-apply-review-guard.py`,
  `session-capture-check.py`*, `proactive-recall.py`*, `mid-session-recall.py`*, `ci-watch-inject.py`

## 3. Cross-cutting findings (most important first)

**F1. The "advisory" output shape is not delivered to the model, per current docs.**
`_lib/output.py:19-26` emits advisories as `{"decision":"allow","reason":...}`. The docs say: for PreToolUse the
top-level `decision`/`reason` fields are deprecated and an allow reason is "written to the debug log only"; for
PostToolUse "the only value for `decision` is `block`", and context for Claude must go in
`hookSpecificOutput.additionalContext`. Every advisory in the layer uses the dead shape:
loop-detection (`loop-detection.py:172`), lint-warning-enforcer (`lint-warning-enforcer.py:80`), write-guard identity /
path-safety / C1 / C5 advisories (`write-guard.py:1233`), git-safety-guard "VERIFICATION RAN BUT FAILED"
(`git-safety-guard.py:1352`). The one hook that uses the documented shape is `engram-pretool-inject.py:231-234`, and I
did see its context arrive on every Read in this session. Not live-probed for the advisory shape: **(unverified, doc-based)**.

**F2. PostToolUse result key mismatch makes two handlers dead in production.**
The real PostToolUse field is `tool_response` (docs; also stated in `_lib/event.py:31-35` and `loop-detection.py:146-149`).
Two hooks still gate on the old key:
- `codesight-hooks.py:202` `is_post = "tool_result" in event` → `handle_post_write` (auto-reindex) and
  `handle_post_query` (usage log) never run. Evidence: last non-test line in `~/.config/codesight-mcp/usage.log` is
  2026-06-25; `/private/tmp/claude/codesight-reindex.log` does not exist. So the PostToolUse `Write|Edit` and
  `mcp__codesight__query` routes spawn a process that does nothing.
- `git-safety-guard.py:1175` `if "tool_result" in ev:` → `_handle_post_tool_use` (`:1132-1162`) and
  `_extract_exit_code` (`:1115-1129`) are unreachable; additionally git-safety-guard is not in the PostToolUse
  dispatcher at all (`posttooluse-dispatcher.py:59`). The file's own comment admits it: "this path is DORMANT in this harness" (`git-safety-guard.py:1338-1341`).

**F3. The compound-command deny is switched off globally.**
`settings.json:13` sets `GIT_SAFETY_ALLOW_COMPOUND=1`, and `git-safety-guard.py:1044-1051` returns early on it. So
`_deny_compound_unless_blessed` (`:1018-1066`) and all of `_lib/compound_allow.py` (156 lines, 245 test lines) never block anything in production.

**F4. The verification gate checks that a test/lint command was *typed*, not that it passed.**
`git-safety-guard.py:1205-1226` records a verification command at PreToolUse time with `exit_code: None`, before it
runs. With F2, no exit code is ever recorded, so `failed_tests`/`failed_lint` (`:1331-1336`) are always empty. The
block at `:1361-1373` therefore passes after any command matching the regexes at `:49-70` within 30 minutes
(`RECENCY_WINDOW_SECONDS = 1800`, `:46`), including a failing run.

**F5. loop-detection cannot see failures.** It looks for failure words in the PostToolUse result
(`loop-detection.py:150-155`), but PostToolUse fires only "after a tool call succeeds"; a non-zero Bash exit goes to
`PostToolUseFailure`, which is not registered (docs; corroborated by `git-safety-guard.py:1338-1339`). Combined with F1,
it is inert twice over. It still fires as a false positive on *successful* output containing "error"/"failed"
(e.g. `0 failed`), harmlessly, because of F1.

**F6. write-guard advisories may silently auto-approve edits and suppress the engram injector.**
The C1 check (`_lib/graduated_checks.py:58-63, 111-119`) fires on any Edit/Write whose content contains a token like
`path`, `file`, `dir`, `root`, `src`, `open(`, `join(`, with no file-type gate. When it fires, write-guard prints
`{"decision":"allow",...}`; the dispatcher passes it through and exits (`pretooluse-dispatcher.py:237-239`), so the
engram injector does not run for that call. If Claude Code treats the deprecated top-level `allow` like `approve`,
this also bypasses the permission prompt for that edit. **(unverified — the docs list `approve`/`block` as the mapped values; `allow` is not listed.)**

**F7. builder-self-check runs ruff + mypy + pytest/jest/tsc after every edit and nobody reads the result.**
`builder-self-check.py:235-246` spawns a detached worker per Edit/Write; findings go only to `/tmp/builder-self-check.log`
(`:28`). No file in the repo reads that log (grep). The log is 1,373 lines / 112 KB with 30 "found issues" entries. Pure cost.

**F8. hook-health-check's metrics half has had no input since March.**
`check_metrics` (`hook-health-check.py:857-911`) returns `[]` when `load_recent_metrics` finds nothing (`:862-864`).
`~/.claude/metrics/` holds no `tool-usage-*.jsonl` or `agent-quality-*.jsonl` (newest is `_archive/tool-usage-2026-03-28.jsonl`);
no hook in this repo writes them. Lines `:569-911` (~340 lines: session anomalies, branch cost, PR throughput, skill
failure rates) are dead; `.pr-throughput-cache.json` was last written 2026-09-06.

**F9. deploy-drift-check cannot detect drift and has not run since 2026-12-27.**
Deployed hooks are symlinks to source, so the byte comparison at `deploy-drift-check.py:46` always matches. Its
once-only marker `/tmp/deploy-drift-checked` (`:16`, `:97-98`) is not session-scoped: mtime is Dec 27 10:46, so the
check (including the stdlib-collision scan, the one part that could fire) has been skipped on every session since.
The docstring says "Runs once per session" (`:9`); the code runs once per `/tmp` lifetime.

**F10. deploy.sh and deploy-drift-check disagree about three hooks.**
`deploy-drift-check.py:18-26` says `clean-tree-gate.py`, `engram-pretool-inject.py`, `engram-session-start.py` are
"intentionally NOT deployed … deploying them (via deploy.sh) would break their run-from-source contract".
`deploy.sh:34-37` symlinks every `hooks/*.py` with no exclusion. Running deploy.sh would create the three links.
(A symlink would not actually break them, since the dispatchers resolve `Path(__file__).resolve()`; the comment is stronger than the code.)

**F11. Fail-open is the rule everywhere except two guards.**
Both tool dispatchers swallow a missing/crashing/timing-out handler and exit 0
(`pretooluse-dispatcher.py:119-136, 293-300`; `posttooluse-dispatcher.py:93-110`). So if `write-guard.py` or
`git-safety-guard.py` is missing or exceeds 30 s, the guard is silently absent. Only those two block on their own
crash (`write-guard.py:1239-1254`, `git-safety-guard.py:1425-1439`). `paul-apply-agent-guard.py:141-142` and
`paul-apply-review-guard.py:67-68` have no top-level handler; an exception there exits 1, which the dispatcher treats as a response and passes through with exit 1 (`pretooluse-dispatcher.py:191-192`).

**F12. Per-call cost.** Measured Python start for a no-op dispatcher: 0.15-0.16 s. Every tool call of any kind
pays that twice (pre + post). Bash: dispatcher + git-safety-guard + rtk before; dispatcher + 3 handlers after (6
Python starts + 1 binary). Edit/Write: dispatcher + clean-tree-gate + write-guard + engram injector before; dispatcher
+ codesight (no-op) + builder-self-check (+ detached ruff/mypy/pytest) after — 7 Python starts, each guard also
shelling out to `git rev-parse`. Read: dispatcher + engram injector; the first touch of each file calls
`engram pretool-context` with a 2 s timeout (`engram-pretool-inject.py:67`). The delivery log
(`~/.claude/logs/engram-delivery.jsonl`, 9,668 lines) shows 1,187 injections, 983 below-floor, 750 empty, **766
`engram-error`** (timeouts/failures, each up to 2 s of dead wait), 5,779 dedup skips. Injection hit rate on first touch: 1,187 / 3,686 = 32%.

**F13. No model names or tiers are hard-coded in the hooks.** `grep -Ei 'opus|sonnet|haiku|fable|claude-…|\[1m\]'`
over `hooks/` finds nothing but state-file prefixes. The only model-tier logic is `scripts/check-model-tiers.py`, which
is deliberately tier-agnostic (`:78-81`) and forbids any `model:` key in `agents/*.md` / `phases/*.md`. What *is*
model-era-specific is the set of thresholds in §6.

## 4. Per-hook inventory

Kinds: (a) hard safety boundary, (b) compensation for a model behaviour quirk, (c) context injection, (d) bookkeeping/observability.
"Lines" = code / tests.

### Dispatchers (plumbing)

| File | Lines | Notes |
|---|---|---|
| `pretooluse-dispatcher.py` | 300 / 641 | Registered `settings.json:197`. Runs on every tool call. Subprocess per handler, 30 s timeout (5 s engram, 10 s rtk). `_run_handler` and the skip/disable scaffolding are copy-pasted in `posttooluse-dispatcher.py:62-110`. |
| `posttooluse-dispatcher.py` | 242 / 577 | Registered `:186`. Merges handler output into the dead `allow`+reason shape (`:193-194`), see F1. |
| `prompt-dispatcher.py` | 133 / 678 | Registered `:219`. Five absolute `/Users/cevin/...` paths (`:36-40`); three point at non-repo hooks. No timeout at dispatcher level (`:15`). CI excludes its test file (`ci.yml:61-68`) citing `~/src/engram/.base/hooks`, which no longer matches `HOOK_PATHS`. |
| `session-start-dispatcher.py` | 195 / 157 | Registered `:208`. Per-check timeouts 15+10+30+10+10+10 = 85 s worst case (`:79-90`). `_PYENV_SHIM` (`:64`) is unused. Comment numbering skips 4-5 (`:78-88`), residue of removed checks. Exists partly to unwrap the wrong JSON shape its own children emit (`:94-121`). |

### PreToolUse handlers

**`git-safety-guard.py`** — 1,439 / 3,648 (+ `_lib/git.py` 806, `_lib/compound_allow.py` 156 / 245, `_lib/state.py` 51; `test_lib.py` 992 shared). Reachable via `pretooluse-dispatcher.py:262-265`. Sub-checks, in order:

| # | Sub-check | Where | Blocks/warns | Kind | Status |
|---|---|---|---|---|---|
| 0 | nvm bootstrap deny | `:1073-1091, 1187-1197` | Blocks `source nvm.sh` / `nvm use`; tells the model to use `/Users/cevin/.nvm/versions/node/v20.19.6/bin/node` (`:1193`) | (b) | Live. Hard-coded node version and user path. The docstring at `:1081` says node "is already on PATH"; the block message at `:1191-1192` says it "may not be on PATH" — they contradict. |
| — | Verification tracking | `:1205-1226` | Records test/lint commands to `/tmp/claude-verification-<hash>.json` | (d) | Live, but records attempts only (F4). |
| 1 | Secret / broad add | `:1229-1262` | Blocks `git add -A/--all/.` and adds of `.env`, `*.key`, `*.pem`, `credentials*` etc. | (a) | Live. `is_broad_add`/`extract_file_paths` (`_lib/git.py:760-806`) use the *old* first-`git`-token scan, not `git_invocations`; `git add -u`, `git add *`, `git add dir/`, `git commit -a` are not caught. `:1229` only looks at the first git subcommand (`extract_git_command`), so `git status && git add -A` skips this check. |
| 2 | Protected branch | `:1272-1289` | Blocks commit/push/merge on `main`/`master`; blocks when the target dir is ambiguous | (a) | Live. This is the strongest, best-engineered part (`_lib/git.py:652-727`). Note: `pull`, `rebase`, `reset --hard`, `push --force`, `branch -D` are not gated here, although `~/.claude/CLAUDE.md` says a `git pull`/merge on main is blocked — `pull` is not in the gated set (`:395`). |
| 2.5 | Codex digest sync | `:659-971, 1294-1299` | Blocks a commit when `skills/second-opinion/codex-learnings-digest.md` is stale | (d) | Live but repo-specific: ~310 lines that only apply in a repo containing `skills/second-opinion/scripts/build-digest.py`. Belongs in that repo's CI, not a global Bash guard. Fails open on everything except exit code 3. |
| 3 | Verification checklist | `:1302-1373` | Blocks commit/push unless a test and a lint command were typed in the last 30 min; skips docs-only repos/commits and submodule-pointer commits | (b) | Live but weak (F4). The "failed" advisory branch (`:1342-1353`) is dormant. |
| 3b | Commit prefix | `:1376-1411` | Blocks commits whose message lacks `feat:/fix:/test:/docs:/refactor:/chore:` | (b)/(d) | Live. Only reached when the repo has project infrastructure and the commit is not docs-only, so docs commits are never prefix-checked. Message extracted by regex (`:449-492`); `-m` with `$(...)`/unusual quoting → "UNPARSEABLE" block. ~230 lines (`:98-334`) serve a single hard-coded repo, `/Users/cevin/src/local-lora-pipeline` (`:110`). |
| 4 | Compound deny | `:1018-1066, 1417` | Would block multi-statement Bash | (b) | **Off** (F3). |

Other: `STALE_SECONDS` (`:45`) is unused. `MAX_VERIFICATIONS = 500` (`:47`). Whole file blocks on its own crash.

**`write-guard.py`** — 1,254 / 3,300 (+ `_lib/active_plan.py` 773 / 1,181, `_lib/graduated_checks.py` 218 / 633, `_lib/c5_detect.py` 750 / 1,158). Reachable via `pretooluse-dispatcher.py:236-239`. Sub-checks:

| # | Sub-check | Where | Blocks/warns | Kind | Status |
|---|---|---|---|---|---|
| 1 | Phase-5 instruction-file gate | `:352-611` | While a `docs/plans/*.md` has `status: in-progress`, blocks edits to `SKILL.md`, `CLAUDE.md`, `agents|prompts|phases|workers|commands|steps/*.md`, `hooks/*.py|sh` unless the plan lists them in `instruction_files:` | (b) | Live. Its own comment calls it "PROCESS DISCIPLINE, not an adversarial security boundary" (`active_plan.py:434-449`). It cannot tell orchestrator from subagent (`:212-221`), so it is not actually enforcing "delegate" — it enforces "declare in the plan". ~1,000 lines incl. the plan cache for this one rule. Override env `WRITE_GUARD_ALLOW_INSTRUCTION_EDIT`. |
| 1b | PAUL phase staircase | `:961-1104` | Blocks `.paul/phases/<x>/DISCOVERY|GROUND|NN-NN-PLAN.md` writes when the upstream artifact is missing/stale | (b) | Live. Override `WRITE_GUARD_ALLOW_PHASE_SKIP`, logged to `~/.claude/security/phase-gate-overrides.log` — 1,221 lines, polluted by the test suite (S9), so the log is not usable as an audit trail. |
| 2 | Migration immutability | `:614-722` | Blocks edits to a committed migration file | (a) | Live. `MIGRATION_FILE_PATTERN` + dir names `migrations|versions|migrate` (`:617-626`): any committed file named `NN_x` or `NN-x` under any dir called `versions` or `migrate` is blocked. Fails closed if git is absent. Cites `rules-on-demand/migration-files.md` (exists). |
| 3 | No-mocks | `:725-822` | Blocks test-file content containing `mock.patch`, `MagicMock`, `monkeypatch`, `jest.mock`, `sinon.*` etc. unless `# mock-ok:` | (b) | Live. Regex over the new text only. `monkeypatch` is blocked even for env-var use. `is_test_file` (`:751-764`) matches `test[s]?[/_]` anywhere in the path, so any file under a dir like `latest_/` or `contest/x` matches (substring). |
| 4 | SKILL.md 200-line cap | `:907-958` | Blocks a `~/.claude/skills/*/SKILL.md` over 200 lines | (b) | Live. `SKILL_MD_MAX_LINES = 200` (`:910`). The pattern (`:911`) requires `.claude/skills/` in the path, so the cap does not apply to a checkout or worktree of this repo outside `~/.claude`. |
| 5 | Identity framing | `:825-904` | Advisory when an agent/SKILL file's new text does not start "You are…" | (b) | Not delivered (F1). On an Edit it tests only `new_string`, so almost every partial edit of an agent file "lacks identity framing" — a false positive nobody sees. |
| 6 | Path safety (C17) | `:1107-1160` | Advisory on `.startswith(` on a path var in `.py` | (b) | Not delivered (F1). |
| 7 | C1 path trust | `graduated_checks.py:85-125` | Advisory on any content containing path-ish tokens | (b) | Not delivered (F1); side effects in F6. |
| 8 | C5 test hermeticity | `graduated_checks.py:149-191`, `c5_detect.py` | Advisory when a Python/Rust test opens a real DB/URL/model | (b) | Not delivered (F1). 750 lines of hand-written Rust lexing (raw strings, block comments, attribute spans) whose only output is an advisory that does not reach the model. Signatures are project-specific (`AxonService::open`, `CandleEmbedder::new`, `c5_detect.py:47-51`). |

Whole file blocks on its own crash (`:1239-1254`); memory notes record this wedging sessions.

**`clean-tree-gate.py`** — 849 / 1,569. Reachable via `pretooluse-dispatcher.py:79, 230-233` (source-dir path, not a symlink). Fires on Edit/Write of a direct child of `docs/plans/`. On `→ in-progress` it snapshots dirty paths across all worktrees to a `/tmp` sidecar; on `in-progress → complete` it blocks if any worktree has new uncommitted paths. Kind (b): compensates for the orchestrator declaring a run complete with uncommitted work. No override; fails open on every uncertainty, including a missing baseline (`:804-806`) — so a plan created directly as `in-progress` by a tool other than Edit/Write, or after `/tmp` is cleared, is never gated. Every Edit/Write pays one `git rev-parse` here before the path check (`:778-782`). Only sees Edit/Write: a `sed -i`/`python` flip of the status line bypasses it.

**`engram-pretool-inject.py`** — 326 / 515. Reachable via `pretooluse-dispatcher.py:85, 208-216, 248-256`. Kind (c). Injects up to 5 knowledge-graph node *titles + ids* per file, once per file per session. `SCORE_FLOOR = 0.45`, `MAX_ITEMS = 5`, `INJECT_TIMEOUT_S = 2.0`, `MAX_TITLE_CHARS = 200` (`:65-81`). Observed in this session: 2-6 lines of context on nearly every Read, mostly handoff/project-note titles at 0.45-0.67 — titles only, so the model must make a second call to use any of it. The file's own comment says real hits and noise sit ~0.03 apart around the floor (`:60-64`). Correct output shape, sanitised and fenced. Cost in F12.

**`paul-apply-agent-guard.py`** — 142 / 205 (+ `_lib/paul_review.py` 130 / 258+82). Reachable via `pretooluse-dispatcher.py:189-192`. Blocks an Agent dispatch whose prompt mentions a `.paul/phases/*-PLAN.md` within 120 chars (`INTENT_WINDOW`, `:64`) of an execution verb, unless a sibling `.review.json` records a Codex PASS for the current plan hash. Kind (b) (process gate: cross-model plan review). Regex over prose (`EXEC_INTENT_RE` `:45-50` includes bare `apply`), bypassed by the phrase `override-plan-review` anywhere in the prompt (`:113`) or `PAUL_APPLY_GATE_DISABLE=1`. The PASS artifact is a JSON file the model itself can write (`paul_review_record.py`), so this is an honour-system gate.

**`codesight-hooks.py`** (PreToolUse/Agent part) — 217 / 294 total. Reachable via `pretooluse-dispatcher.py:196-199`. Kind (c). Appends to every Agent prompt: a "MANDATORY SEARCH RULES … DO NOT use Grep" paragraph when cwd is under `~/src/` (`:20-28, 56-68`), and a "CODE STANDARDS" paragraph when the prompt contains any of 20 words such as `write`, `test`, `code`, `plan`, `api`, `fix` (`:38-49`, substring match — "api" matches "capital", "plan" matches "explanation"). I received the CODE STANDARDS paragraph on this read-only survey prompt. ~90 tokens per subagent dispatch. Emits `permissionDecision: allow` with `updatedInput` (`_lib/output.py:72-78`), i.e. every Agent call it touches is auto-approved.

### PostToolUse handlers

| Hook | Lines | What it does | Kind | Status |
|---|---|---|---|---|
| `loop-detection.py` | 187 / 198 | After 3 same-pattern "failures" in 5 min (`MAX_RETRIES = 3` `:19`, `300` `:167`), emits "You are a recovery strategist…" | (b) | Inert (F1 + F5). |
| `lint-warning-enforcer.py` | 94 / 184 | On lint/build output containing warning patterns, emits "You are a zero-warning engineer…" | (b) | Runs, output not delivered (F1). `\bW\d{4}\b` and `\d+ warnings?` match "0 warnings". |
| `ci-watch-arm.py` | 553 / 963 (shared with watcher+inject) | On `git push`, `gh pr create`, `gh pr merge`, spawns a detached watcher | (d) | Live. Runs on every Bash call; exits early unless a trigger matches. Second hand-rolled shell/gh/push-refspec parser (`:76-357`) alongside `_lib/git.py`. |
| `ci-watcher.py` | 367 | Detached; polls `gh` every 15 s for up to 20 min (`POLL_INTERVAL`, `WATCH_CAP` `:45-46`), max 8 concurrent (`ci-watch-arm.py:63`); on a non-green run fires a macOS notification and writes a marker | (d) | Live (not a hook; spawned). `~/.claude/ci-watch/{armed,failures}` exist and are empty now. hook-health-check still probes it with `{}` every session. |
| `coding-team-lifecycle.py` | 149 / 507 | After `Skill(coding-team)` runs, blocks if the in-progress plan has an unchecked `- [ ] Second-opinion review` | (b) | Live, correct shape (`decision: block` is the one PostToolUse value honoured). Timing is odd: it fires when `/coding-team` is *invoked*, i.e. on re-entry to an existing run, not at completion. Uses process-cwd plan lookup (`:104`), which `active_plan.py:36-38` itself warns about. Checkbox is model-editable; `skip:` text satisfies it (`:66-67`). |
| `codesight-hooks.py` (post parts) | — | Auto-reindex on write; usage log on query | (d) | Dead (F2). |
| `builder-self-check.py` | 303 / 225 | Detached ruff/mypy/tsc/pytest per edited file → `/tmp` log | (d) | Runs; output unread (F7). `_is_test_file` (`:63-70`) duplicates `write-guard.py:751-764` with different semantics (basename vs full path). |

### UserPromptSubmit handlers (in this repo)

| Hook | Lines | What it does | Kind | Status |
|---|---|---|---|---|
| `paul-apply-review-guard.py` | 68 / 124 | Blocks a prompt starting `/paul:apply <plan>` without a Codex PASS artifact | (b) | Live **(unverified that a `decision: block` printed through the in-process dispatcher blocks the prompt — the dispatcher just concatenates stdout with other hooks' text, `prompt-dispatcher.py:94-97`; if any other hook also prints, the combined stdout is not valid JSON).** |
| `ci-watch-inject.py` | 187 | Prints pending CI-failure markers into the turn, then deletes them | (c) | Live. Runs every prompt (two `glob`s). Careful about symlinks/FIFOs/foreign files in the temp fallback. |

### SessionStart checks (in this repo)

| Hook | Lines | What it does | Kind | Status |
|---|---|---|---|---|
| `hook-health-check.py` | 1,014 / 1,414 | Runs every `~/.claude/hooks/*.py` with `{}` (≈22 Python starts, serial, 5 s each max); `bash -n` on `.sh`; codesight binary present; instruction files >200 lines; always-loaded surface >200 lines; broken skill symlinks; metrics | (d) | Structural probe live. Metrics half dead (F8). `get_external_hook_paths` (`:107-171`) scans settings for non-dispatcher hooks — there are none, and it ignores `UserPromptSubmit` (`:129`). `check_always_loaded_surface` carries a 110-line docstring for a 45-line function (`:345-457`). |
| `deploy-drift-check.py` | 139 / 270 | Byte-compares source vs deployed hooks; stdlib-name collision scan | (d) | Cannot fire for drift; skipped since Dec 27 (F9). |
| `ci-orphan-detector.sh` | 181 / 892 | `gh pr list` ×2 (10 s each) + up to 2 merged-PR lookups; reports failing PRs, stale branches >14 d, checkout parked on a merged branch | (c)/(d) | Live. Emits the wrong JSON shape that the dispatcher then unwraps (`:180`). Its recovery hint is `git checkout <base> && git pull --ff-only` (`:148`), which contradicts the CLAUDE.md return-to-base sequence (fetch refspec first). |
| `engram-session-start.py` | 130 / 259 | Two `engram` CLI calls (3 s each); prints hub titles + bucketed search titles | (c) | Live (202 injections logged). Imports the injector via `importlib` (`:28-31`). Buckets by substring `"handoff"`/`"decision"` in title (`:76-81`). |

### `_lib` dead or near-dead code

- `_lib/suppression.py` (37 lines): no hook calls `is_recently_clean`/`mark_clean`; only re-exported from `_lib/__init__.py:7`.
- `_lib/output.py:29-45` `ask()`: no caller. `allow()` is used only as the fallback inside `update_input`.
- `_lib/__init__.py` re-exports everything, so importing `_lib.event` also imports `_lib.git`, `subprocess`, `shlex` in every hook.
- `_lib/paul_review_check.py`, `paul_review_record.py`: CLIs called from skill text, not hooks (wiring test exists: `test_paul_review_wiring.py`).

### Scripts and CI

- `scripts/deploy.sh` (189): symlink deployer + registration grep. Does not deploy `commands/`. Conflicts with F10. Registration check is a substring grep of the hook basename in the dispatcher source, so a name appearing only in a comment counts as registered (`:166-180`).
- `scripts/check-model-tiers.py` (217 / 452 tests): CI-only. Fails if any `agents/*.md` or `phases/*.md` line has a `model:` key without `model-tier-ok: <reason>`. Still valid for newer models; the premise ("every agent in this roster is judgment-heavy, so the tier is omitted everywhere", `:8-9`) is a policy choice worth revisiting, since it also forbids deliberately sending cheap mechanical work to a smaller model without an inline excuse.
- `scripts/check-indexes.py` (231): CI-only cross-reference check (agents referenced, `phases/reference-files.md` paths exist, no references to pre-March dead artifacts). `DEAD_REFERENCE_PATTERNS` (`:46-57`) guards against names removed nine months ago.
- `.github/workflows/ci.yml` (68): smoke tests run twice (`:29-34`, the second only for a summary). Runs `deploy.sh` into the runner's `$HOME` before the suite.
- `pyproject.toml` (23): ruff config only; no pytest config, no mypy.

## 5. Smells

- **S1. Three separate shell parsers.** `_lib/git.py` (tokeniser, head detection, cd/pushd resolution — 806 lines), `_lib/compound_allow.py` (quote-stripping regex), `ci-watch-arm.py:76-357` (gh + push refspec grammar), plus regex extraction of commit messages (`git-safety-guard.py:449-492`) and of `cd` (`_lib/git.py:442`). The code comments record repeated bypass/false-block rounds ("TRK-048", "TRK-137", "TRK-139 own regression", "Codex P1"). `is_broad_add`/`extract_file_paths` never got the new parser.
- **S2. Duplicated logic.** Dispatcher scaffolding ×2; `TEST_FILE_PATTERNS` ×2 with different matching (`write-guard.py:751`, `builder-self-check.py:30`); `PROJECT_MARKERS` ×2 (`git-safety-guard.py:337`, `codesight-hooks.py:52`); plan post-edit reconstruction ×2 (`write-guard.py:262-305`, `clean-tree-gate.py:73-92`); test/lint regexes ×3 inside git-safety-guard (`:49-70`, `:1320-1326`, `:1331-1336` — memory note `feedback_sibling-classifier-taxonomy-drift` records these drifting).
- **S3. Dead code:** F2, F3, F5, F8, `_lib/suppression.py`, `output.ask`, `STALE_SECONDS` (`git-safety-guard.py:45`), `_PYENV_SHIM` (`session-start-dispatcher.py:64`), the `failed_tests` advisory branch.
- **S4. Wrong output shapes patched downstream** rather than at source: SessionStart checks emit PreToolUse-style JSON and the dispatcher unwraps it (`session-start-dispatcher.py:30-38, 94-121`).
- **S5. Comment weight.** Many functions carry more rationale than code (e.g. `_repo_prefix_ok` 70-line docstring / 35 lines of code, `git-safety-guard.py:191-298`; `check_always_loaded_surface`). Comments reference line numbers that have moved (`git-safety-guard.py:179` cites ":1011, :1023 and :1033"; `:1267-1268` cites "~:1330", "~:1340") and documents that do not exist in this repo (`01-02-PROBE-FINDING.md` — cited at `_lib/event.py:32`, `git-safety-guard.py:1339`, `coding-team-lifecycle.py:88-89`; lives in another repo's `.paul/` **(unverified)**). `skill-files.md` cited at `write-guard.py:902, 956` exists under `~/.claude/rules-on-demand/` **(unverified beyond a directory listing attempt that printed nothing)**.
- **S6. Personal-machine constants in a tracked repo:** `/Users/cevin/src/local-lora-pipeline` (`git-safety-guard.py:110`), node `v20.19.6` path (`:1193`), `/Users/cevin/.pyenv/...` (`session-start-dispatcher.py:64-65`), five absolute hook paths (`prompt-dispatcher.py:36-40`), `~/src/` as codesight root (`codesight-hooks.py:51`).
- **S7. `/tmp` state without cleanup:** 76 `coding-team-active-plan-cache-*.json`, 12 `engram-delivery-dedup-*.json`, 4 `claude-verification-*.json`, the builder log, the drift marker. Fixed-name files in world-writable `/tmp` (`state.py:27`, `suppression.py:12`, `builder-self-check.py:28`, `deploy-drift-check.py:16`) — only clean-tree-gate and ci-watch defend against planted files.
- **S8. Escape hatches: 14 env vars** (`CT_PRETOOLUSE_DISPATCHER_DISABLE/SKIP`, `CT_POSTTOOLUSE_…` ×2, `CT_PROMPT_…` ×2, `CT_SESSION_…` ×2, `CT_ENGRAM_INJECT_PATH`, `CT_CI_WATCH_DISABLE`, `GIT_SAFETY_ALLOW_COMPOUND`, `GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE`, `WRITE_GUARD_ALLOW_INSTRUCTION_EDIT/MIGRATION_EDIT/PHASE_SKIP`, `PAUL_APPLY_GATE_DISABLE`, plus test seams `CODING_TEAM_MAIN_ROOT`+`CODING_TEAM_TEST_SEAM`, `ACTIVE_PLAN_CACHE_FILE`, `ENGRAM_*`). `CT_ENGRAM_INJECT_PATH` and `ACTIVE_PLAN_CACHE_FILE` are test-only seams honoured in production.
- **S9. Tests write to production paths** (phase-gate override log, codesight usage log, `/tmp/builder-self-check.log`) — see §0. Two observability logs are therefore mostly test noise.
- **S10. No TODO/FIXME/XXX markers** anywhere in hooks or scripts (grep clean). Deferred work is recorded only in prose comments ("pending the verification-stamp phase", "audit finding F2 … must land only after the reductions", "TRK-210").

## 6. Hard-coded thresholds and numbers

| Value | Where | Meaning |
|---|---|---|
| `ALWAYS_LOADED_THRESHOLD = 200` | `hook-health-check.py:50` | CLAUDE.md + rules/*.md total lines; rationale "beyond ~200 lines, MANDATORY labels stop working (case study #24)" (`:37-41`) |
| `> 200` lines per instruction file | `hook-health-check.py:256` | same rationale |
| `SKILL_MD_MAX_LINES = 200` | `write-guard.py:910` | **blocking** cap, same rationale |
| `total > 200` tool calls → "compaction needed to avoid context degradation" | `hook-health-check.py:622` | dead with F8 |
| `bash_count > 30` → "likely retry loop" | `hook-health-check.py:615` | dead with F8 |
| Edit:Read `> 3`, edits `> 6`; edits `> 10` with no search; agent ratio `> 0.4` | `hook-health-check.py:604-636` | dead with F8 |
| `MAX_METRICS_FILES = 3`, `METRICS_STALENESS_DAYS = 7`, `TIMEOUT_SECONDS = 5` | `hook-health-check.py:33-35` | |
| `RECENCY_WINDOW_SECONDS = 1800`, `STALE_SECONDS = 7200` (unused), `MAX_VERIFICATIONS = 500` | `git-safety-guard.py:45-47` | |
| `MAX_RETRIES = 3`, `STALE_SECONDS = 3600`, window `300` s, keep last `20` | `loop-detection.py:19-20, 164, 167` | |
| `STALE_PLAN_AGE_DAYS = 3` | `write-guard.py:229` | |
| "orchestrator uses a ≤20-line threshold" | `write-guard.py:468, 610` | comment only; not enforced in code |
| `SCORE_FLOOR = 0.45`, `MAX_ITEMS = 5`, `INJECT_TIMEOUT_S = 2.0`, `DEDUP_MAX_ENTRIES = 1000`, `MAX_TITLE_CHARS = 200` | `engram-pretool-inject.py:65-81` | |
| `SESSION_TIMEOUT_S = 3.0`, `MAX_PER_BUCKET = 4` | `engram-session-start.py:37-39` | |
| `INTENT_WINDOW = 120`, `NEGATION_LOOKBACK = 30` | `paul-apply-agent-guard.py:60-64` | |
| `POLL_INTERVAL = 15`, `WATCH_CAP = 1200`, `GRACE_AFTER_TERMINAL = 90`, `MAX_ARMED_WATCHERS = 8`, `STALE_LOCK_SECS = 1800` | `ci-watcher.py:45-50`, `ci-watch-arm.py:62-63` | |
| `DEBOUNCE_SECONDS = 30` | `codesight-hooks.py:53` | dead with F2 |
| stale branch `14` days; `gh` timeouts 10 s / 2 s | `ci-orphan-detector.sh:19, 40, 108` | |
| cache `ttl_seconds = 5`; frontmatter read cap `4096` chars | `active_plan.py:637, 412, 499` | a long `instruction_files:` list can push the closing `---` past 4096 → parsed as no frontmatter → plan not seen as in-progress (clean-tree-gate fixed this for itself at `clean-tree-gate.py:46-50`; write-guard's path did not) |
| `MIN_JUSTIFICATION_CHARS = 8` | `check-model-tiers.py:103` | |
| node `v20.19.6` | `git-safety-guard.py:1193` | |

No model name, model tier or context-window size appears in any hook.

## 7. What each thing is guarding, in one view

- **(a) Real boundaries any model needs** (~15% of the code): protected-branch commit/push/merge block; secret/broad `git add` block; committed-migration edit block.
- **(b) Model-behaviour compensations** (the bulk): verification checklist, commit prefix, compound deny (off), nvm deny, instruction-file gate, PAUL staircase, PAUL Codex-PASS fences ×2, no-mocks, SKILL 200-line cap, identity/path/C1/C5 advisories (undelivered), loop detection (inert), lint-warning enforcer (undelivered), second-opinion checkbox gate, clean-tree completion gate.
- **(c) Context injection:** engram per-file and session briefings, codesight/style paragraphs on Agent prompts, CI-failure markers, orphan-PR/stale-branch report.
- **(d) Bookkeeping:** CI watcher, hook health probe, drift check (inert), builder self-check (unread), codesight usage log + reindex (dead), codex digest sync (repo-specific).
