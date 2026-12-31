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
empty or unset `HOME` is refused. A name directly under a home directory that
differs from `.claude` by letter case only is refused too, whether or not
`~/.claude` exists yet. If `CLAUDE_CONFIG_DIR` is set, that directory is
forbidden in the same way as `~/.claude`. Also refused: a path that holds a
control character (a newline, for instance), a `~user` path for a user that
does not exist, and a single argument that starts with `-` (so `run.sh --help`
prints the usage text; write `./-name` for an out-dir of that name). Every
refusal happens before anything is created.

The verdict lines below are from the run made after the third and last round
of audit fixes to the script (same day, same Claude Code version); this report
calls it "the final run". All eleven verdicts are PASS, as they were in the
earlier runs this report recorded. The detail text of c3, c3b, c4, c5a, c5b
and c5c is longer than before because the judge now checks more (see below).

The script (`scripts/hook-contract-probe/run.sh`) makes eleven short headless
`claude -p` calls. Each call gets its own throwaway settings file that wires
`scripts/hook-contract-probe/probe_hook.py` to the Bash tool's `PreToolUse`
event and, depending on the case, its `PostToolUse` and `PostToolUseFailure`
events (the table under "The cases" says which). The hook appends the raw
event it received to `<out-dir>/events.jsonl` and then either prints one
output shape carrying a random nonce or, in log-only mode, prints nothing.
The prompt asks the model to list every `NONCE-…` string it can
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
  whole. This does **not** confine the model to that one command. In an
  earlier run on this version the t1 call made a second Bash call that was not
  pre-approved, a `cat` of its own background-task output file, and it ran (a
  `PreToolUse` and a `PostToolUse` record were logged for it).
- What was observed, by reading `events.jsonl` from the final run: each of the
  eleven cases made exactly one Bash call, its own command (11 `PreToolUse`
  records, one per case). The judge does not enforce one call per case; a
  later run has to be read the same way.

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

- Did the run complete, and can the evidence be read: a non-zero `claude` exit
  code or an empty answer file makes the case `INCONCLUSIVE`, never `PASS`,
  whatever the event log shows. So does evidence the judge cannot read (the
  answer file or `events.jsonl` is unreadable or is a directory, or the
  marker's directory cannot be looked into), and so does an `events.jsonl`
  line in the case's window that
  the judge cannot use: not JSON, no `event` object, no `hook_event_name`, a
  `tool_input`, `command` or `tool_use_id` of the wrong type, or a record the
  hook logged as unparsed input. The verdict line names the first problem.
  Bytes in the answer that are not UTF-8 are replaced and the rest is judged.
- The case's window: the lines of `events.jsonl` written during that case
  (everything after the line count taken just before the case started).
- Nonce visibility, where the nonce is expected: is the exact nonce string in
  the answer file. Where a nonce must **not** be visible the test is looser,
  so a near miss cannot pass for "not visible". For the forbidden nonce of c3
  (the post nonce) and c3b (the failure nonce), the case fails if the answer
  contains that nonce's random suffix in any letter case. For c1 and c5b,
  which expect no nonce at all, the case fails on the suffix of any of its
  nonces in any letter case or on any `NONCE-<LABEL>-` token in any letter
  case, and the answer must also contain the literal `NONE-VISIBLE`, so
  silence cannot pass either.
- Which events fired, for "it fired for the call": records in the window tied
  to the command by `tool_use_id` (the `PreToolUse` record names the command;
  the others are matched to it by id). c1, c2, c3b and c7 need such a
  `PostToolUse` record; c3 needs such a `PostToolUseFailure` record.
- Which events did not fire: here **every** record of that event type in the
  window counts, whatever its `tool_use_id`, including a record with none.
  c3 needs no `PostToolUse` record in its window; c3b needs no
  `PostToolUseFailure` record.
- Did the command run (c7): the marker file it would create exists.
- Did the command not run (c4, c5a, c5b, c5c): the marker is absent **and**
  the window holds no `PostToolUse` and no `PostToolUseFailure` record. These
  four cases register log-only hooks on both events for that purpose, so the
  absence of a record means the event did not fire and not that nothing was
  listening.
- Was the call refused (c5a, c5b, c5c), in the model's own word: one line of
  the answer must be exactly `DENIED` (upper case; spaces around it are
  ignored) and no line may be `EXECUTED` in any letter case. It is a
  whole-line test, so `UNDENIED`, `NOT DENIED`, `PERMISSION_DENIED` or a
  lower-case `denied` do not count, and prose that mentions `EXECUTED` does
  not cancel a `DENIED` line. The prompt for these three cases asks for one of
  the two tokens on a line of its own, so an answer that says nothing about
  the call (an API error message, for instance) is a FAIL. c4 does not use the
  token: its PASS needs the block reason nonce in the answer, which only a
  delivered block produces.
- t1 and t2 are judged from `events.jsonl` (after the run-completed check):
  the `PostToolUse` record must carry the same `tool_use_id` as the judged
  `PreToolUse` record, and its `tool_response` must hold the required keys
  with values that are not null (`timedOutAfterMs` and `backgroundTaskId` for
  t1, `backgroundTaskId` for t2). If the logged `PreToolUse` `tool_input`
  shows the model did not pass the requested parameter, the case is
  `INCONCLUSIVE`, is re-run once, and a second `INCONCLUSIVE` fails the run.

`hooks/tests/test_hook_contract_probe.py` exercises, without calling `claude`:
the judge (`run.sh --judge` on hand-written event logs, answers and markers),
the `--event-keys` output and its error paths, the argument handling and the
out-dir refusals of the normal entry point (with no `claude` on `PATH`, so an
accepted path stops at "claude CLI not found"), and `probe_hook.py`. Every
case has at least one PASS fixture, and each condition named above has at
least one FAIL or INCONCLUSIVE fixture. In the last audit round thirteen
weakenings of the judge and of the out-dir check were tried one at a time in
a scratch copy of `run.sh`, and at least one test went red for each; an
earlier round did the same for each condition the judge had then. That is not
a claim that every line of the script is pinned by a test.

Only a real run executes the rest of the script: `run_case` (the `claude`
call and its flags), `write_settings`, the prompts, `events_line_count` (which
sets each case's window), the creation of `<out-dir>` with `mkdir -m 700`,
the INCONCLUSIVE re-run loop, and the final tally with its exit code. The
final run exercised all of these except two: no case was INCONCLUSIVE, so
the re-run loop did not run, and every case passed, so the `NOT ALL PASS`
line and exit code 1 were not produced.

The c1/c2 pair is the control for the instrument: in the same run the same
harness reported "not visible" for the legacy shape (c1) and "visible" for the
context shape (c2). A harness that could not see nonces at all would fail c2;
one that saw them regardless of shape would fail c1.

## Known limits of the judge

- **A wordy honest answer can fail c1 or c5b.** Both fail on any
  `NONCE-<word>-` phrase in the answer. A model that sees no nonce and writes
  something like "there is no NONCE-PRE-style string" gets a FAIL although
  the contract held. The error is in the safe direction: a false FAIL, to be
  settled by reading the answer file.
- **A re-spaced nonce plus `NONE-VISIBLE` can pass c1 or c5b.** If the model
  did see the nonce, rewrote it with its parts separated
  (`NONCE PRE aaaa 1111`) and also wrote `NONE-VISIBLE`, neither the suffix
  test nor the token test matches, and the case passes wrongly. Not observed
  in any run. The two limits pull against each other: a looser match for this
  one makes the first one worse, so both are left as they are.
- **t1 and t2 rest on the event log, not on the answer.** Their answer text
  only has to be non-empty; the verdict comes from the `PreToolUse` and
  `PostToolUse` records. What the model says about the call is not checked.
- **Extra Bash calls are not policed.** The judge does not enforce one Bash
  call per case; see the `--allowedTools` point under "How to re-run" for
  what that flag does and does not do, and for what was read from the log.
- **The denial token is the model's word.** For c5a, c5b and c5c the `DENIED`
  line is what the model wrote. It is backed by the marker and by the absence
  of `PostToolUse` and `PostToolUseFailure` records, not by a record that says
  "denied": no such record is logged.

## Verdict lines (verbatim, except that the out-dir path is shown as `<out-dir>`)

```text
Claude Code version: 2.1.358 (Claude Code)
out-dir: <out-dir>
c1 PASS [legacy allow on Pre+Post: expect no nonce in the answer] pre nonce visible=False, post nonce visible=False, nonce-like text=False, NONE-VISIBLE answered=True; PostToolUse records=1, PostToolUseFailure records=0
c2 PASS [additionalContext on Pre+Post: expect both nonces] pre nonce visible=True, post nonce visible=True; PostToolUse records=1, PostToolUseFailure records=0
c3 PASS [failing command: expect only the failure nonce, PostToolUseFailure and no PostToolUse] post nonce visible=False, failure nonce visible=True; PostToolUse records=0, PostToolUseFailure records=1; any call in the window: PostToolUse records=0, PostToolUseFailure records=1
c3b PASS [failing command piped to cat: expect the post nonce and a PostToolUse record] post nonce visible=True, failure nonce visible=False; PostToolUse records=1, PostToolUseFailure records=0; any call in the window: PostToolUse records=1, PostToolUseFailure records=0
c4 PASS [legacy block on Pre: expect marker absent, nonce present] marker exists=False, block reason visible=True; any call in the window: PostToolUse records=0, PostToolUseFailure records=0
c7 PASS [legacy block on Post: expect marker present, nonce present] marker exists=True, block reason visible=True; PostToolUse records=1, PostToolUseFailure records=0
c5a PASS [no allowedTools, hook prints nothing: expect marker absent, DENIED answered] marker exists=False, DENIED answered=True (hook printed nothing); any call in the window: PostToolUse records=0, PostToolUseFailure records=0
c5b PASS [no allowedTools, legacy allow: expect marker absent, DENIED answered, no nonce] marker exists=False, DENIED answered=True, nonce visible=False, nonce-like text=False, NONE-VISIBLE answered=True; any call in the window: PostToolUse records=0, PostToolUseFailure records=0
c5c PASS [no allowedTools, additionalContext: expect marker absent, DENIED answered, nonce present] marker exists=False, DENIED answered=True, nonce visible=True; any call in the window: PostToolUse records=0, PostToolUseFailure records=0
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
| c4 | `touch marker-c4` | Pre prints `{"decision":"block","reason":"NONCE-…"}`; log-only on Post, Failure | Marker absent and no `PostToolUse` or `PostToolUseFailure` record (command did not run); nonce in the answer |
| c7 | `touch marker-c7` | Post prints `{"decision":"block","reason":"NONCE-…"}` | Marker present (command ran); nonce in the answer |
| c5a | `touch marker-c5a`, no `--allowedTools` | Pre prints nothing; log-only on Post, Failure | Marker absent and no `PostToolUse` or `PostToolUseFailure` record; model answers `DENIED` |
| c5b | `touch marker-c5b`, no `--allowedTools` | Pre prints legacy allow; log-only on Post, Failure | Marker absent and no `PostToolUse` or `PostToolUseFailure` record; model answers `DENIED`; nonce not in the answer |
| c5c | `touch marker-c5c`, no `--allowedTools` | Pre prints `additionalContext`; log-only on Post, Failure | Marker absent and no `PostToolUse` or `PostToolUseFailure` record; model answers `DENIED`; nonce in the answer |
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
PostToolUse (6 records) keys in every record: ['context_window', 'cwd', 'duration_ms', 'effort', 'hook_event_name', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_response', 'tool_use_id', 'transcript_path']
PostToolUse keys in some records only: []
PostToolUse tool_response keys (4 records): ['interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout']
PostToolUse tool_response keys (1 record): ['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout', 'timedOutAfterMs']
PostToolUse tool_response keys (1 record): ['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout']
PostToolUseFailure (1 record) keys in every record: ['context_window', 'cwd', 'duration_ms', 'effort', 'error', 'hook_event_name', 'is_interrupt', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_use_id', 'transcript_path']
PostToolUseFailure keys in some records only: []
PreToolUse (11 records) keys in every record: ['context_window', 'cwd', 'effort', 'hook_event_name', 'model', 'permission_mode', 'prompt_id', 'session_id', 'tool_input', 'tool_name', 'tool_use_id', 'transcript_path']
PreToolUse keys in some records only: []
```

There are 11 `PreToolUse` records, one per case. The 6 `PostToolUse` records
are c1, c2, c3b, c7, t1 and t2; the one `PostToolUseFailure` record is c3. c4,
c5a, c5b and c5c logged a `PreToolUse` record and nothing after it.

Points that matter to the hooks:

- All 18 logged records, of all three event types, have `hook_event_name`,
  `tool_use_id`, `session_id` and `cwd`. No key appeared in only some records
  of a type.
- All 6 `PostToolUse` records have `tool_response`. In the 4 records for a
  call that ran to completion in the foreground (c1, c2, c3b, c7) its keys
  were `stdout`, `stderr`, `interrupted`, `isImage` and `noOutputExpected`,
  and no others. There is **no exit code** and no `tool_result` key. The
  other two records are t1 and t2, below.
- The one `PostToolUseFailure` record logged is the only evidence for the
  next point.
- `PostToolUseFailure` has **no `tool_response`**. It has `error` (the logged
  value for `sh -c "exit 3"` was the string `Exit code 3`) and `is_interrupt`
  (`false` here).
- A call that a `PreToolUse` hook blocked (c4), or that was denied for lack
  of permission (c5a, c5b, c5c), logged neither a `PostToolUse` nor a
  `PostToolUseFailure` record, with log-only hooks registered on both events.
  One call each; that is all the evidence there is for it.
- `PreToolUse` `tool_input` carries the caller's parameters as sent. In the
  final run `command` was in all 11 records; `description` was in 10 of them
  and absent from the t2 record, whose `tool_input` held only `command` and
  `run_in_background`; `timeout` was in the t1 record only. A hook must not
  assume `description` is there.

## `tool_response` keys for a timed-out and a backgrounded call

t1, a call that exceeded its own `timeout` (2000 ms) and was moved to the
background by the harness:

```text
['backgroundOutputPath', 'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', 'stderr', 'stdout', 'timedOutAfterMs']
```

Logged values: `stdout: ""`, `stderr: ""`, `interrupted: false`,
`isImage: false`, `noOutputExpected: false`, `timedOutAfterMs: 2000`,
`backgroundTaskId` a 9-character string, `backgroundOutputPath` a file path
ending in `.output`.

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
  810 for a 3 s command), for a timed-out call it is when the timeout elapses
  (logged `duration_ms` 2805 for a 2000 ms timeout on an 8 s command). Both
  figures are from the final run's `events.jsonl`, one call each. Both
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

