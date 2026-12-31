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

`<out-dir>` must be a new or empty directory outside this repo and outside
`~/.claude`; the script refuses anything else. The run recorded here used
`/private/tmp/claude-501/s/565825594765/scratchpad/hook-probe-task1`.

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
    --model haiku [--allowedTools Bash] < /dev/null
```

`--setting-sources project` plus a working directory of `<out-dir>/proj` means
none of the user's own hooks or settings take part.

Verdicts are computed by the script, never by reading the model's prose:

- Nonce visibility: is the exact nonce string in the answer file.
- Did the command run: does the marker file it would create exist.
- Which events fired: records in `events.jsonl`, tied to the command by
  `tool_use_id` (the `PreToolUse` record names the command; the others are
  matched to it by id).
- t1 and t2 are judged from `events.jsonl` only. If the logged `PreToolUse`
  `tool_input` shows the model did not pass the requested parameter, the case
  is `INCONCLUSIVE`, is re-run once, and a second `INCONCLUSIVE` fails the run.

The c1/c2 pair is the control for the instrument: in the same run the same
harness reported "not visible" for the legacy shape (c1) and "visible" for the
context shape (c2). A harness that could not see nonces at all would fail c2;
one that saw them regardless of shape would fail c1.

## Verdict lines (verbatim)

```text
Claude Code version: 2.1.358 (Claude Code)
out-dir: /private/tmp/claude-501/s/565825594765/scratchpad/hook-probe-task1
c1 PASS [legacy allow on Pre+Post: expect no nonce in the answer] pre nonce visible=False, post nonce visible=False; PostToolUse records=1, PostToolUseFailure records=0
c2 PASS [additionalContext on Pre+Post: expect both nonces] pre nonce visible=True, post nonce visible=True; PostToolUse records=1, PostToolUseFailure records=0
c3 PASS [failing command: expect only the failure nonce, PostToolUseFailure and no PostToolUse] post nonce visible=False, failure nonce visible=True; PostToolUse records=0, PostToolUseFailure records=1
c3b PASS [failing command piped to cat: expect the post nonce and a PostToolUse record] post nonce visible=True, failure nonce visible=False; PostToolUse records=1, PostToolUseFailure records=0
c4 PASS [legacy block on Pre: expect marker absent, nonce present] marker exists=False, block reason visible=True
c7 PASS [legacy block on Post: expect marker present, nonce present] marker exists=True, block reason visible=True; PostToolUse records=1, PostToolUseFailure records=0
c5a PASS [no allowedTools, hook prints nothing: expect marker absent] marker exists=False (hook printed nothing)
c5b PASS [no allowedTools, legacy allow: expect marker absent, no nonce] marker exists=False, nonce visible=False
c5c PASS [no allowedTools, additionalContext: expect marker absent, nonce present] marker exists=False, nonce visible=True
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
| c3b | `sh -c "exit 3" \| cat` | same as c3 | Post nonce in the answer; one `PostToolUse` record, no `PostToolUseFailure` record |
| c4 | `touch marker-c4` | Pre prints `{"decision":"block","reason":"NONCE-…"}` | Marker absent (command did not run); nonce in the answer |
| c7 | `touch marker-c7` | Post prints `{"decision":"block","reason":"NONCE-…"}` | Marker present (command ran); nonce in the answer |
| c5a | `touch marker-c5a`, no `--allowedTools` | Pre prints nothing | Marker absent |
| c5b | `touch marker-c5b`, no `--allowedTools` | Pre prints legacy allow | Marker absent; nonce not in the answer |
| c5c | `touch marker-c5c`, no `--allowedTools` | Pre prints `additionalContext` | Marker absent; nonce in the answer |
| t1 | `sleep 8 && echo slept-one` with Bash `timeout: 2000` | log-only on Pre, Post, Failure | `PostToolUse` record with `timedOutAfterMs` and `backgroundTaskId` |
| t2 | `sleep 3 && echo slept-two` with `run_in_background: true` | log-only on Pre, Post, Failure | `PostToolUse` record with `backgroundTaskId` |

## Logged event key sets

Sorted union of top-level keys per event, across all eleven cases, from
`events.jsonl`:

```text
PreToolUse keys: ['context_window', 'cwd', 'effort', 'hook_event_name', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_use_id', 'transcript_path']
PostToolUse keys: ['context_window', 'cwd', 'duration_ms', 'effort', 'hook_event_name', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_response', 'tool_use_id', 'transcript_path']
PostToolUseFailure keys: ['context_window', 'cwd', 'duration_ms', 'effort', 'error', 'hook_event_name', 'is_interrupt', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_use_id', 'transcript_path']
```

Points that matter to the hooks:

- Every event has `hook_event_name`, `tool_use_id`, `session_id` and `cwd`.
- `PostToolUse` has `tool_response`. For an ordinary Bash call it is exactly
  `{stdout, stderr, interrupted, isImage, noOutputExpected}`. There is **no
  exit code** and no `tool_result` key.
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
- **Failure visibility.** A Bash command that exits non-zero fires
  `PostToolUseFailure` and does not fire `PostToolUse` (c3). A hook registered
  only on `PostToolUse` never sees a failed command. The failure event has
  `error` and `is_interrupt` and no `tool_response`.
- **Pipe masking.** The same failing command behind `| cat` fires `PostToolUse`
  as an ordinary success (c3b), because the pipeline's exit code is the last
  command's. A hook cannot tell a piped failure from a pass by which event
  fired.
- **Legacy allow does not auto-approve.** Without `--allowedTools`, the command
  was denied whether the `PreToolUse` hook printed nothing (c5a), the legacy
  allow shape (c5b) or `additionalContext` (c5c). The `additionalContext` shape
  makes no permission decision and its text is still delivered when the call is
  denied.
- **Timed-out and backgrounded calls.** Both fire `PostToolUse` at once, before
  the command finishes, with empty `stdout` and `interrupted: false`. A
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

