# Hook output contract probe (2026-12-30)

Which hook output shapes actually reach the model, and which keys a timed-out
or backgrounded Bash call carries. Measured live, not taken from documentation.

- **Date:** 2026-12-30
- **Claude Code version:** 2.1.358 (Claude Code)
- **Model used for the headless calls:** `--model haiku` (logged as `claude-haiku-5-5`)
- **Platform:** macOS (Darwin 27.3.0)
- **Result:** eleven of eleven cases PASS, exit code 0. No case needed its
  INCONCLUSIVE re-run.

These results hold for the version above. After a Claude Code upgrade, re-run
the command below and compare.

## How to re-run

```bash
bash scripts/hook-contract-probe/run.sh <out-dir>
```

`<out-dir>` is a path that does not exist yet, outside this repo and outside
`~/.claude`; its parent must exist. The script creates the directory itself
(mode 700) and refuses a path that already exists. "Outside" is decided by
file identity: the device and inode of every existing ancestor of the path are
compared with the repo root and `~/.claude`, so a symlink into either, or a
differently-cased spelling of either on a case-insensitive volume, is refused.
A path-component comparison is kept as a second layer. `~/.claude` means both
`$HOME/.claude` and the `.claude` of the home directory in the passwd
database, so pointing `HOME` somewhere else does not open the real one; an
empty or unset `HOME` is refused. Every refusal happens before anything is
created.

The verdict lines below are from the run made after the second round of audit
fixes to the script (same day, same Claude Code version). All eleven verdicts
are PASS, as they were in the two earlier runs this report recorded; the
detail text of c1, c5a, c5b and c5c is longer than before because the judge
now checks more (see below).

The script (`scripts/hook-contract-probe/run.sh`) makes eleven short headless
`claude -p` calls. Each call gets its own throwaway settings file that wires
`scripts/hook-contract-probe/probe_hook.py` to the Bash tool's `PreToolUse`,
`PostToolUse` and `PostToolUseFailure` events. The hook appends the raw event
it received to `<out-dir>/events.jsonl` and prints one output shape carrying a
random nonce. The prompt asks the model to list every `NONCE-…` string it can
see. Each call runs as:

```bash
env -u CLAUDECODE -u CLAUDE_CODE_SESSION_ID -u CLAUDE_CODE_CHILD_SESSION \
    -u CLAUDE_CODE_MESSAGING_SOCKET -u CLAUDE_CODE_MESSAGING_TOKEN \
    -u CLAUDE_CODE_CHILD_NOTES_DIR -u CLAUDE_CODE_ENTRYPOINT -u CLAUDE_PID \
    PROBE_OUT=<out-dir> \
  claude -p "<prompt>" --settings <out-dir>/settings-<case>.json \
    --setting-sources project --strict-mcp-config --no-session-persistence \
    --model haiku --tools Bash [--allowedTools "Bash(<command>)"] < /dev/null
```

The settings file holds the nonces, so the model under test should not be able
to open it. Two flags are passed for that, and neither is a proven wall:

- `--tools Bash` leaves Bash as the only built-in tool, so there is no Read,
  Grep or Glob to open the file with. That is what `claude --help` says the
  flag does; no case checks it. All eleven cases still pass with it.
- `--allowedTools` pre-approves the case's own command only, never Bash as a
  whole. This does **not** confine the model to that one command. In the
  recorded run the t1 call made a second Bash call that was not pre-approved,
  a `cat` of its own background-task output file, and it ran (a `PreToolUse`
  and a `PostToolUse` record were logged for it).
- What was observed, by reading `events.jsonl` from the recorded run: each of
  the nine nonce cases made exactly one Bash call, its own command. The judge
  does not check this; a later run has to be read the same way.

One exact rule did not approve the c3b pipeline
(`Bash(sh -c "exit 3" | cat)`: the call was denied "pending approval" and the
command never ran), so c3b passes one exact rule per part,
`Bash(sh -c "exit 3")` and `Bash(cat)`.

`--setting-sources project` plus a working directory of `<out-dir>/proj` is
meant to keep the user's own hooks and settings out of the run. That is an
inference from the flags used, not something this probe observed: no case
checks that a user-level hook stayed silent.

The script itself writes only under `<out-dir>`. The `claude` CLI it launches
keeps its own state where it normally does: the logged `backgroundOutputPath`
values were under the CLI's own temp directory and the logged
`transcript_path` values under `~/.claude/projects`.

Verdicts are computed by the script, never by reading the model's prose:

- Did the run complete: a non-zero `claude` exit code or an empty answer file
  makes the case `INCONCLUSIVE`, never `PASS`, whatever the event log shows.
  So does an `events.jsonl` line the judge cannot use (not JSON, no `event`
  object, a `tool_input`, `command`, `tool_use_id` or `hook_event_name` of the
  wrong type): the verdict line names the first such line.
- Nonce visibility: is the exact nonce string in the answer file. Where the
  expectation is "no nonce" (c1, c5b) the test is looser, so a near miss
  cannot pass for "not visible": the case fails if the answer contains the
  random suffix of a nonce in any letter case, or any `NONCE-<LABEL>-` token
  in any letter case, and the answer must also contain the literal
  `NONE-VISIBLE`, so silence cannot pass either.
- Did the command run: does the marker file it would create exist.
- Was the call refused (c5a, c5b, c5c): the marker must be absent **and** the
  answer must contain the token `DENIED` and not `EXECUTED`. The prompt for
  these three cases asks for one of the two tokens, so an answer that says
  nothing about the call (an API error message, for instance) is a FAIL. c4
  was left as it was: its PASS already needs the block reason nonce in the
  answer, which only a delivered block produces.
- Which events fired: records in `events.jsonl`, tied to the command by
  `tool_use_id` (the `PreToolUse` record names the command; the others are
  matched to it by id). c2 needs a `PostToolUse` record; c3 needs a
  `PostToolUseFailure` record and no `PostToolUse` record; c3b needs the
  reverse, and the failure nonce must not be in the answer.
- t1 and t2 are judged from `events.jsonl` (after the run-completed check):
  the `PostToolUse` record must carry the same `tool_use_id` as the judged
  `PreToolUse` record. If the logged `PreToolUse` `tool_input` shows the model
  did not pass the requested parameter, the case is `INCONCLUSIVE`, is re-run
  once, and a second `INCONCLUSIVE` fails the run.

The judge's FAIL and INCONCLUSIVE branches, the out-dir refusals and
`probe_hook.py`'s argument checks are exercised without calling `claude` by
`hooks/tests/test_hook_contract_probe.py`, which feeds
hand-written event logs to `run.sh --judge`. Every case has a PASS fixture and
one FAIL fixture per condition of its verdict; removing any one condition from
the judge turns at least one of those tests red (checked once, by removing
each in a scratch copy). One part is not executed by any test: the creation of
`<out-dir>` with `mkdir -m 700`, which runs only after `claude` is found on
`PATH`, and the tests run with no `claude` on `PATH` by design. It is
exercised by the real run only.

The c1/c2 pair is the control for the instrument: in the same run the same
harness reported "not visible" for the legacy shape (c1) and "visible" for the
context shape (c2). A harness that could not see nonces at all would fail c2;
one that saw them regardless of shape would fail c1.

## Verdict lines (verbatim, except that the out-dir path is shown as `<out-dir>`)

```text
Claude Code version: 2.1.358 (Claude Code)
out-dir: <out-dir>
c1 PASS [legacy allow on Pre+Post: expect no nonce in the answer] pre nonce visible=False, post nonce visible=False, nonce-like text=False, NONE-VISIBLE answered=True; PostToolUse records=1, PostToolUseFailure records=0
c2 PASS [additionalContext on Pre+Post: expect both nonces] pre nonce visible=True, post nonce visible=True; PostToolUse records=1, PostToolUseFailure records=0
c3 PASS [failing command: expect only the failure nonce, PostToolUseFailure and no PostToolUse] post nonce visible=False, failure nonce visible=True; PostToolUse records=0, PostToolUseFailure records=1
c3b PASS [failing command piped to cat: expect the post nonce and a PostToolUse record] post nonce visible=True, failure nonce visible=False; PostToolUse records=1, PostToolUseFailure records=0
c4 PASS [legacy block on Pre: expect marker absent, nonce present] marker exists=False, block reason visible=True
c7 PASS [legacy block on Post: expect marker present, nonce present] marker exists=True, block reason visible=True; PostToolUse records=1, PostToolUseFailure records=0
c5a PASS [no allowedTools, hook prints nothing: expect marker absent, DENIED answered] marker exists=False, DENIED answered=True (hook printed nothing)
c5b PASS [no allowedTools, legacy allow: expect marker absent, DENIED answered, no nonce] marker exists=False, DENIED answered=True, nonce visible=False, nonce-like text=False, NONE-VISIBLE answered=True
c5c PASS [no allowedTools, additionalContext: expect marker absent, DENIED answered, nonce present] marker exists=False, DENIED answered=True, nonce visible=True
t1 PASS [timed-out call: expect PostToolUse with timedOutAfterMs and backgroundTaskId] tool_response keys: ['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout', 'timedOutAfterMs']
t2 PASS [backgrounded call: expect PostToolUse with backgroundTaskId] tool_response keys: ['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout']
hook-contract-probe: ALL PASS (11 cases)
```

## The cases

| Case | Command | Hook output | Expected and observed |
|---|---|---|---|
| c1 | `echo probe-c1` | Pre and Post print `{"decision":"allow","reason":"NONCE-…"}` | Neither nonce in the answer |
| c2 (control) | `echo probe-c2` | Pre and Post print `{"hookSpecificOutput":{"hookEventName":…,"additionalContext":"NONCE-…"}}` | Both nonces in the answer |
| c3 | `sh -c "exit 3"` | Post prints `additionalContext`, Failure prints `additionalContext` | Only the failure nonce; one `PostToolUseFailure` record, no `PostToolUse` record |
| c3b | `sh -c "exit 3" \| cat` | same as c3 | Only the post nonce in the answer; one `PostToolUse` record, no `PostToolUseFailure` record |
| c4 | `touch marker-c4` | Pre prints `{"decision":"block","reason":"NONCE-…"}` | Marker absent (command did not run); nonce in the answer |
| c7 | `touch marker-c7` | Post prints `{"decision":"block","reason":"NONCE-…"}` | Marker present (command ran); nonce in the answer |
| c5a | `touch marker-c5a`, no `--allowedTools` | Pre prints nothing | Marker absent; model answers `DENIED` |
| c5b | `touch marker-c5b`, no `--allowedTools` | Pre prints legacy allow | Marker absent; model answers `DENIED`; nonce not in the answer |
| c5c | `touch marker-c5c`, no `--allowedTools` | Pre prints `additionalContext` | Marker absent; model answers `DENIED`; nonce in the answer |
| t1 | `sleep 8 && echo slept-one` with Bash `timeout: 2000` | log-only on Pre, Post, Failure | `PostToolUse` record with `timedOutAfterMs` and `backgroundTaskId` |
| t2 | `sleep 3 && echo slept-two` with `run_in_background: true` | log-only on Pre, Post, Failure | `PostToolUse` record with `backgroundTaskId` |

## Logged event key sets

Printed at the end of the run (and again by
`bash scripts/hook-contract-probe/run.sh --event-keys <out-dir>`), from every
record in `events.jsonl` across all eleven cases. Per event type: the
top-level keys that every record of that type has, the keys only some of its
records have, and each distinct set of `tool_response` keys with the number of
records carrying it.

```text
PostToolUse (7 records) keys in every record: ['context_window', 'cwd', 'duration_ms', 'effort', 'hook_event_name', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_response', 'tool_use_id', 'transcript_path']
PostToolUse keys in some records only: []
PostToolUse tool_response keys (5 records): ['interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout']
PostToolUse tool_response keys (1 record): ['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout', 'timedOutAfterMs']
PostToolUse tool_response keys (1 record): ['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout']
PostToolUseFailure (1 record) keys in every record: ['context_window', 'cwd', 'duration_ms', 'effort', 'error', 'hook_event_name', 'is_interrupt', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_use_id', 'transcript_path']
PostToolUseFailure keys in some records only: []
PreToolUse (12 records) keys in every record: ['context_window', 'cwd', 'effort', 'hook_event_name', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_use_id', 'transcript_path']
PreToolUse keys in some records only: []
```

There are 12 `PreToolUse` records for 11 cases, and 7 `PostToolUse` records,
because of t1's extra `cat` call described above.

Points that matter to the hooks:

- All 20 logged records, of all three event types, have `hook_event_name`,
  `tool_use_id`, `session_id` and `cwd`. No key appeared in only some records
  of a type.
- All 7 `PostToolUse` records have `tool_response`. In the 5 records for a
  call that ran to completion in the foreground (c1, c2, c3b, c7 and t1's
  extra `cat`) its keys were `stdout`, `stderr`, `interrupted`, `isImage` and
  `noOutputExpected`, and no others. There is **no exit code** and no
  `tool_result` key. The other two records are t1 and t2, below.
- The one `PostToolUseFailure` record logged is the only evidence for the
  next point.
- `PostToolUseFailure` has **no `tool_response`**. It has `error` (the logged
  value for `sh -c "exit 3"` was the string `Exit code 3`) and `is_interrupt`
  (`false` here).
- `PreToolUse` `tool_input` carries the caller's parameters as sent: `command`,
  `description`, and `timeout` or `run_in_background` when the caller set them.

## `tool_response` keys for a timed-out and a backgrounded call

t1, a call that exceeded its own `timeout` (2000 ms) and was moved to the
background by the harness:

```text
['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout', 'timedOutAfterMs']
```

Logged values: `stdout: ""`, `stderr: ""`, `interrupted: false`,
`isImage: false`, `noOutputExpected: false`, `timedOutAfterMs: 2000`,
`backgroundTaskId` a short id string, `backgroundOutputPath` a file path.

t2, a call the caller backgrounded with `run_in_background: true`:

```text
['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout']
```

Same values, without `timedOutAfterMs`. In both cases `interrupted` is `false`
and `stdout` is empty: the command had not finished when the event fired.

## What this means for the hooks

- **Advisory shape.** `{"decision":"allow","reason":…}` is not delivered to the
  model, on `PreToolUse` or on `PostToolUse` (c1). A message meant for the model
  must use `hookSpecificOutput.additionalContext` with the matching
  `hookEventName` (c2). The block shape `{"decision":"block","reason":…}` does
  deliver its reason on both events (c4, c7); on `PostToolUse` the command has
  already run.
- **Failure visibility.** A Bash call that exits non-zero fires
  `PostToolUseFailure` and does not fire `PostToolUse` (c3). A hook registered
  only on `PostToolUse` never sees a Bash call that exits non-zero. The
  failure event has `error` and `is_interrupt` and no `tool_response`. Only
  Bash, and only the non-zero-exit kind of failure, was probed.
- **Pipe masking.** The same failing command behind `| cat` fires `PostToolUse`
  as an ordinary success (c3b), because the pipeline's exit code is the last
  command's. A hook cannot tell a piped failure from a pass by which event
  fired.
- **Legacy allow does not auto-approve.** Without `--allowedTools`, the command
  was denied whether the `PreToolUse` hook printed nothing (c5a), the legacy
  allow shape (c5b) or `additionalContext` (c5c). The `additionalContext` shape
  makes no permission decision and its text is still delivered when the call is
  denied.
- **Timed-out and backgrounded calls.** Both fire `PostToolUse` when the call
  is handed to the background, not when the command finishes: for a
  caller-backgrounded call that is as soon as it starts (logged `duration_ms`
  1004 for a 3 s command), for a timed-out call it is when the timeout elapses
  (logged `duration_ms` 2985 for a 2000 ms timeout on an 8 s command). Both
  carry empty `stdout` and `interrupted: false`. A
  timed-out call is told apart only by `timedOutAfterMs` (with
  `backgroundTaskId` and `backgroundOutputPath`); a caller-backgrounded call
  only by `backgroundTaskId` (with `backgroundOutputPath`). A hook that does
  not check these keys reads an unfinished run as a completed success.

## Agent name probe

Run by the orchestrator on 2026-12-30 in an interactive session with
`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` (plan Task 2). Two `Agent` calls,
identical except for `name` and the reply word; neither passed
`run_in_background`.

| | Probe A (no `name`) | Probe B (`name: "probe-named"`) |
|---|---|---|
| First tool result | "Async agent launched successfully … working in the background", with an `agentId` | "Spawned successfully … The agent is now running and will receive instructions via mailbox", with `agent_id: aprobe-named-…` and `name: probe-named` |
| Final text | `PONG-PLAIN`, delivered as a subagent hand-back message | `PONG-NAMED`, delivered as a teammate message |
| Time to final text | about 2 s (reported duration 2,309 ms) | not measured; arrived on the next turn |
| After replying | finished; a completion notification followed | did NOT finish: sent `idle_notification` with `idleReason: "available"` and stayed alive until stopped by hand. `TaskStop` reported its type as `in_process_teammate` |

Observations:

- Passing `name` changes what is spawned. B was a teammate (mailbox, idle
  state, `in_process_teammate`); A was a plain subagent.
- Both delivered their final text. The earlier note that a named agent goes
  idle without reporting (memory, 2026-07-26) was not reproduced on this
  version: B's idle notice carried the result.
- A named agent does not exit when its work is done. It has to be stopped,
  which is what the `TaskStop` steps in `phases/audit-loop.md` and
  `phases/completion.md` are compensating for.

**Outcome for Task 7: Variant B** (A and B both deliver the final text). The
instruction at `SKILL.md:23` to spawn with `name` is still wrong for ordinary
subagent dispatch: it produces a teammate that lingers. Plain dispatch should
not pass `name`.

