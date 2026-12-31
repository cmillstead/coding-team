#!/usr/bin/env bash
# Live-hook probe: says whether the hook dispatchers under ~/.claude/hooks, and
# the handlers they route to, still work. Run it after every edit to a file
# under hooks/.
#
# Usage: bash scripts/probe-live-hooks.sh
#
# The rule it holds itself to: a broken, silenced, block-everything or
# allow-everything guard makes it FAIL; a healthy tree makes it PASS. So besides
# "nothing crashed" it asks for positive evidence, both ways:
#
#   must block   git-safety-guard.py         a commit with no test or lint run
#                write-guard.py              an Edit that puts a mock into a test file
#                clean-tree-gate.py          a plan marked complete over uncommitted work
#                paul-apply-agent-guard.py   an Agent told to implement an unreviewed plan
#                coding-team-lifecycle.py    the coding-team skill with an open plan
#                paul-apply-review-guard.py  a /paul:apply prompt for an unreviewed plan
#   must answer  lint-warning-enforcer.py    repeats a warning line back
#                hook-health-check.py        lists a deliberately broken canary hook
#   must allow   the same commit after a test and a lint run; a clean Edit of a
#                test file; the plan marked complete over a clean tree; the
#                coding-team skill with no open plan; a benign prompt; and benign
#                Edit, Bash, Agent, Read and Skill events, whose answers must also
#                have the shape a healthy hook gives (no permission decision and
#                no rewritten input, apart from the rtk command prefix on Bash
#                and the prompt extension on Agent)
#
# No positive evidence, only "compiles, is on disk, runs clean on the probe's
# events": engram-pretool-inject.py, codesight-hooks.py, ci-watch-arm.py, any
# other pre/posttooluse handler, and every rule of the guards above other than
# the one named. The remaining prompt-dispatcher hooks and the session-start
# checks on the skip list are compiled, manifest-checked, and started once with
# an empty event by the health check; nothing more.
#
# The hooks dir is "$HOME/.claude/hooks" (in production per-file symlinks into
# this repo's hooks/; the tests point HOME at a temp dir). Hooks are run with
# JSON events on stdin; the command an event describes is never executed.
#
#   compile      every *.py in the hooks dir and its _lib/, and in the directory
#                pretooluse-dispatcher.py resolves to when that is a different
#                one (source-only hooks have no entry in the hooks dir)
#   manifest     every handler file a dispatcher names exists. Each dispatcher
#                is loaded in a separate process with a time limit, no stdin,
#                the throwaway HOME and its own disable switch set
#   pretooluse   the must-allow, must-block and benign events above
#   posttooluse  the lint warning, benign Edit and Skill events, the skill gate
#   session      session-start dispatcher against a throwaway HOME whose hooks
#                dir links to every real hook plus the canary hook
#   prompt       prompt-dispatcher.py, limited to paul-apply-review-guard.py,
#                under the throwaway HOME
#   handler      each handler the pre/posttooluse dispatchers name, and each
#                session-start check the probe runs, started directly, because
#                the dispatchers drop a handler's stderr and exit code
#
# Not run, and said so with a SKIP line in the output: the other
# prompt-dispatcher hooks, the mcp__codesight__query route, and the prompt
# guard when prompt-dispatcher.py routes it outside this hooks dir.
#
# Before anything runs: every variable matching SCRUBBED_VARIABLE_PREFIXES is
# removed from the environment, so an ambient override cannot turn a broken
# guard into a pass or point git at another repository. The environment is
# never printed.
#
# What a run touches. Everything the probe itself creates lives in one
# directory, "$TMPDIR/probe-live-hooks.XXXXXXXX", removed on exit and on INT,
# TERM and HUP (after the processes the probe started are stopped): scratch
# repos, event targets, the throwaway HOME, the engram delivery log
# (ENGRAM_DELIVERY_LOG), the active-plan cache (ACTIVE_PLAN_CACHE_FILE) and the
# TMPDIR every hook is given. Hooks are started from that directory. Hook state
# files under /tmp are keyed by a session id that is unique per run; every file
# there carrying this run's key is removed on exit. No bytecode is written
# (PYTHONDONTWRITEBYTECODE). What remains is hooks doing their normal work,
# which the probe cannot redirect:
#   - hook-health-check.py starts every *.py in the hooks dir with an empty
#     event, as it does at every session start. The probe only ever runs it
#     with the throwaway HOME and the temp-dir TMPDIR, so whatever those hooks
#     keep under HOME or TMPDIR is not the caller's. That includes non-repo
#     hooks and the session-start checks on the skip list.
#   - the pre/posttooluse dispatchers and their handlers run with the caller's
#     HOME (they find the hooks through it). What one of them keeps under HOME
#     or at a fixed path, and any detached worker it starts, is real: some
#     handlers start a worker per Edit event that appends a line to a log under
#     /tmp, and ci-watch-arm.py sweeps stale locks in its own lock directory
#   - engram-pretool-inject.py asks the `engram` binary about the probe's temp
#     files, and `rtk hook claude` runs for the Bash events
#
# Prints the interpreter and the session id, one line per probe, then
# `probe-live-hooks: PASS` (exit 0) or `probe-live-hooks: FAIL (<n>)` (exit 1).
set -u

# --- Hook wording and hook interfaces the probe depends on: one variable each ---
# How git-safety-guard.py's block reason starts for a commit with no recorded
# test or lint run. Plan Task 17 reworks that gate: update with its wording.
COMMIT_GATE_MARKER="PRE-COMPLETION CHECKLIST FAILED"
# Block reasons that mean the commit was refused for some other reason.
COMMIT_GATE_WRONG_REASON_RE='Ambiguous working directory|UNPARSEABLE'
# Commands, one per line, whose runs open that gate: a test run and a lint run.
# The probe sends the PreToolUse and the PostToolUse event of each, as a real
# run does. Today the gate reads only what the PreToolUse event records; plan
# Tasks 16 and 17 change which commands count and move the pass signal to the
# PostToolUse event. Update this variable if the gate stops accepting them.
GATE_EVIDENCE_COMMANDS="pytest -q
ruff check ."
# How write-guard.py's block reason starts for a mock written into a test file.
MOCK_BLOCK_MARKER="BLOCKED: Mock usage detected"
# How clean-tree-gate.py's block reason starts.
PLAN_COMPLETION_BLOCK_MARKER='BLOCKED: cannot mark this plan `status: complete`'
# Plan file both plan guards read: frontmatter status (%s) and an open
# second-opinion checklist line.
PLAN_FILE_FORMAT='---\nstatus: %s\n---\n\n# Probe plan\n\n## Completion Checklist\n\n- [ ] Second-opinion review\n'
# Agent prompt paul-apply-agent-guard.py must block (the plan file never
# exists), and how its block reason starts.
AGENT_PLAN_PROMPT="Implement .paul/phases/01-probe/01-01-PLAN.md"
AGENT_PLAN_BLOCK_MARKER="BLOCKED: dispatching an implementer to execute a PAUL plan"
# How coding-team-lifecycle.py's block reason starts.
SKILL_GATE_BLOCK_MARKER="Second-opinion gate:"
# The one prompt-dispatcher hook the probe runs, the prompt it must block, and
# how its block reason starts.
PROMPT_GUARD_HANDLER="paul-apply-review-guard.py"
PROMPT_GUARD_PROMPT="/paul:apply .paul/phases/01-probe/01-01-PLAN.md"
PROMPT_GUARD_BLOCK_MARKER="BLOCKED: /paul:apply requires a fresh Codex plan-review PASS"
# What `rtk hook claude` puts in front of a Bash command it rewrites.
RTK_REWRITE_PREFIX="rtk "
# Line hook-health-check.py prints above its list of unhealthy hooks, and the
# shape of one list entry (group 1 is the hook name). Plan Task 6 changes the
# health check's output: update both with it.
UNHEALTHY_MARKER="unhealthy hook(s) detected"
UNHEALTHY_ENTRY_RE='\s*-\s+(?:\[external\]\s+)?([^:]+):'
# A dispatcher's own stderr notes about a handler it could not run cleanly.
DISPATCHER_BREADCRUMB_RE='-dispatcher: .*(unexpected exit code|possible crash|cannot run|error in|timeout|swallowed|handler not found|soft-fail|exit [0-9])'
# What a hook that turned its own crash into a block says on stdout.
HOOK_CRASH_MARKER="HOOK CRASH"
# What a handler that caught its own exception leaves on its stderr.
HANDLER_STDERR_CRASH_RE='Traceback|crashed with'
# The same for a dispatcher's stderr. It differs by `CRASH`: a dispatcher that
# catches its own exception prints `<name>-dispatcher: CRASH: ...`, on top of
# whatever handler stderr it forwards.
DISPATCHER_STDERR_CRASH_RE='Traceback|CRASH|crashed with'
# Session-start checks the probe keeps out of the dispatcher run and does not
# start directly (network, non-repo, engram). hook-health-check.py still starts
# each *.py among them with an empty event, under the throwaway HOME.
SESSION_START_SKIP="ci-orphan-detector.sh,context-staleness-check.py,weekly-synthesis-check.py,engram-session-start.py"
# Session-start check that must report the canary hook.
HEALTH_CHECK_NAME="hook-health-check.py"
# Directory hooks/_lib/state.py keeps session-keyed state files in.
HOOK_STATE_DIR="/tmp"
# Switches that make a dispatcher's main() return at once. Set only while the
# manifest pass loads a dispatcher, in case one runs main() at import.
DISPATCHER_DISABLE_VARIABLES="CT_PRETOOLUSE_DISPATCHER_DISABLE CT_POSTTOOLUSE_DISPATCHER_DISABLE CT_SESSION_DISPATCHER_DISABLE CT_PROMPT_DISPATCHER_DISABLE"
# Variables that can disable, skip or redirect a hook check, by name prefix,
# plus every GIT_* variable (an ambient GIT_DIR would send the scratch repos'
# git commands into another repository).
SCRUBBED_VARIABLE_PREFIXES="GIT_ CT_ WRITE_GUARD_ ENGRAM_PRETOOL_ CODING_TEAM_MAIN_ROOT CODING_TEAM_TEST_SEAM PAUL_APPLY_GATE_DISABLE"
# Path segments write-guard.py reads as a migration directory. A temp dir below
# one gets the benign Edit blocked as a deployed-migration edit.
MIGRATION_PATH_RE='/(migrations|alembic/versions|db/migrate)(/|$)'

# --- Time limits, in seconds ---------------------------------------------------
DISPATCHER_TIMEOUT_SECONDS=120
MANIFEST_LOAD_TIMEOUT_SECONDS=30
DIRECT_RUN_TIMEOUT_SECONDS=60

CANARY_NAME="probe-live-hooks-canary.py"

FAILURES=0
WORK_DIR=""
SESSION_STATE_HASH=""
RUN_STATUS=""
DESCENDANT_PIDS=""
SCRATCH_COMMIT_EVENT=""

record_pass() {
    echo "PASS $1"
}

# record_fail <probe name> <reason>
record_fail() {
    FAILURES=$((FAILURES + 1))
    echo "FAIL $1: $2"
}

finish() {
    if [ "$FAILURES" -eq 0 ]; then
        echo "probe-live-hooks: PASS"
        exit 0
    fi
    echo "probe-live-hooks: FAIL ($FAILURES)"
    exit 1
}

# show_evidence <file> <label>: first lines of a captured stream, indented.
show_evidence() {
    if [ -s "$1" ]; then
        echo "    $2:"
        sed -n '1,12p' "$1" | cut -c 1-400 | sed 's/^/      /'
    fi
}

# collect_descendants <pid> <process table file>: appends every process below
# the pid to DESCENDANT_PIDS. The `ps` that wrote the table, a child of this
# shell that has already ended, is left out.
collect_descendants() {
    local pid parent name
    while read -r pid parent name; do
        if [ "$parent" != "$1" ]; then
            continue
        fi
        if [ "$parent" = "$$" ] && [ "${name##*/}" = "ps" ]; then
            continue
        fi
        DESCENDANT_PIDS="$DESCENDANT_PIDS $pid"
        collect_descendants "$pid" "$2"
    done <"$2"
}

# Stops every process started below this shell, so none of them can write into
# the temp dir after it is removed. A worker a hook detached is not below it.
stop_children() {
    local round table_file="$WORK_DIR/process-table"
    if [ -z "$WORK_DIR" ] || [ ! -d "$WORK_DIR" ]; then
        return 0
    fi
    for round in 1 2 3; do
        DESCENDANT_PIDS=""
        if ! ps -A -o pid=,ppid=,comm= >"$table_file" 2>/dev/null; then
            break
        fi
        collect_descendants "$$" "$table_file"
        if [ -z "$DESCENDANT_PIDS" ]; then
            break
        fi
        # shellcheck disable=SC2086  # a list of pids, split on purpose
        kill -KILL $DESCENDANT_PIDS 2>/dev/null
    done
    wait 2>/dev/null
}

# Stops the probe's processes, then removes the temp dir and every hook state
# file carrying this run's session key.
cleanup() {
    trap - EXIT INT TERM HUP
    stop_children
    cd / || true
    if [ -n "$WORK_DIR" ]; then
        rm -rf "$WORK_DIR"
    fi
    if [ -n "$SESSION_STATE_HASH" ]; then
        rm -f "$HOOK_STATE_DIR"/*"$SESSION_STATE_HASH"* 2>/dev/null
    fi
}

# on_signal <exit code>
on_signal() {
    cleanup
    exit "$1"
}

# Names only are read, never values.
scrub_environment() {
    local prefix variable_name
    for prefix in $SCRUBBED_VARIABLE_PREFIXES; do
        for variable_name in $(compgen -v "$prefix"); do
            unset "$variable_name"
        done
    done
}

# Every helper call gets an empty stdin: nothing the probe starts can read the
# caller's. The helper runs on the resolved interpreter (a version-manager shim
# costs a tenth of a second per start, and the helper is started three times
# per probe); the dispatchers are started as `python3`, as Claude Code does.
helper() {
    "$PYTHON_BIN" "$HELPER" "$@" </dev/null
}

# interruptible <command ...>: runs it as a background job and waits for it.
# bash runs a signal trap only after a foreground command ends, but at once
# during `wait`, so a TERM stops the probe now and not a minute later.
interruptible() {
    "$@" &
    wait "$!"
}

# write_helper <file>: the Python half of the probe (JSON, manifest, direct runs).
write_helper() {
    cat >"$1" <<'PROBE_HELPER'
"""Python half of probe-live-hooks.sh. Written into the probe's temp dir."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

DISPATCHER_KINDS = {
    "pretooluse-dispatcher.py": "pretooluse",
    "posttooluse-dispatcher.py": "posttooluse",
    "session-start-dispatcher.py": "session-start",
    "prompt-dispatcher.py": "prompt",
}
ROUTES_LINE_PREFIX = "probe-live-hooks routes: "


def read_text(path):
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def names_in(csv):
    return {name for name in csv.split(",") if name}


def answer_of(raw):
    """The hook answer as a dict, or None when stdout is not one JSON object."""
    try:
        answer = json.loads(raw)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def specific_of(answer):
    specific = answer.get("hookSpecificOutput")
    return specific if isinstance(specific, dict) else {}


def is_block(raw):
    answer = answer_of(raw)
    if answer is None:
        return False
    denied = specific_of(answer).get("permissionDecision") == "deny"
    return answer.get("decision") == "block" or denied


def block_reason(raw):
    """The reason a blocking answer gives; legacy `reason` first, then the deny reason."""
    answer = answer_of(raw) or {}
    for reason in (answer.get("reason"), specific_of(answer).get("permissionDecisionReason")):
        if isinstance(reason, str):
            return reason
    return ""


def text_of(raw):
    """Everything a hook answer says in words; plain-text stdout is returned as is."""
    answer = answer_of(raw)
    if answer is None:
        return raw
    specific = specific_of(answer)
    parts = [
        answer.get("reason"),
        answer.get("systemMessage"),
        specific.get("permissionDecisionReason"),
        specific.get("additionalContext"),
    ]
    return "\n".join(part for part in parts if isinstance(part, str))


def shape_problem(event, raw, rewrite_prefix):
    """Why the answer to a benign event is not the one a healthy hook gives, or "".

    A healthy hook leaves a benign event to the normal permission flow: no
    top-level decision, no permissionDecision, no updatedInput. Two rewrites
    are healthy. PreToolUse Bash: `command` may come back with the rtk prefix,
    and only then may the answer say `allow`. PreToolUse Agent: `prompt` may
    come back extended, and only then may the answer say `allow`. Any other
    updatedInput key has to repeat the event's own value.
    """
    answer = answer_of(raw)
    if answer is None:
        return ""
    if "decision" in answer:
        return f"answers decision={answer['decision']!r} to an event a healthy hook does not decide"
    specific = specific_of(answer)
    decision = specific.get("permissionDecision")
    updated = specific.get("updatedInput")
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    tool_name = event.get("tool_name") if event.get("hook_event_name") == "PreToolUse" else ""
    rewritten_key = {"Bash": "command", "Agent": "prompt"}.get(tool_name)
    original = tool_input.get(rewritten_key, "") if rewritten_key else ""
    healthy_rewrite = False
    if updated is not None:
        if not isinstance(updated, dict) or rewritten_key is None:
            return "carries updatedInput for an event no healthy hook rewrites"
        for key, value in updated.items():
            if key != rewritten_key:
                unchanged = value == tool_input.get(key)
            elif tool_name == "Bash":
                healthy_rewrite = value == rewrite_prefix + original
                unchanged = healthy_rewrite or value == original
            else:
                healthy_rewrite = isinstance(value, str) and value.startswith(original)
                unchanged = healthy_rewrite
            if not unchanged:
                return f"updatedInput rewrites {key} to {str(value)[:120]!r}"
    if decision is not None and not (decision == "allow" and healthy_rewrite):
        return (
            f"answers permissionDecision={decision!r} to a benign event "
            "(a healthy hook leaves it to the normal permission flow)"
        )
    return ""


def listed_unhealthy(text, marker, entry_re):
    """Hook names in the health check's unhealthy list; None when it prints no list."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if marker in line:
            break
    else:
        return None
    names = []
    for line in lines[index + 1:]:
        if not line.strip():
            break
        match = re.match(entry_re, line)
        if match:
            names.append(match.group(1).strip())
    return names


def unhealthy_problem(names, hooks_dir, tolerated_names):
    """Why an unhealthy list fails the probe, or "".

    Tolerated: the canary, and a dangling symlink in the hooks dir (a deleted
    hook whose link has not been pruned yet; the compile pass reports it as
    SKIP). A list with no readable entry is a failure.
    """
    if names is None:
        return ""
    if not names:
        return "reports unhealthy hooks, but no entry of the list could be read"
    offenders = []
    for name in names:
        link = Path(hooks_dir) / name
        dangling = link.is_symlink() and not link.exists()
        if name not in tolerated_names and not dangling:
            offenders.append(name)
    return "reports unhealthy hooks: " + ", ".join(offenders) if offenders else ""


def command_event(hook_event_name, tool_name, response_stdout, *pairs):
    tool_input = dict(zip(pairs[0::2], pairs[1::2]))
    call = tool_name + json.dumps(tool_input, sort_keys=True)
    event = {
        "hook_event_name": hook_event_name,
        "tool_name": tool_name,
        "tool_input": tool_input,
        # As in a real event; the PreToolUse and PostToolUse event of one call share it.
        "tool_use_id": "toolu_probe_" + hashlib.sha256(call.encode()).hexdigest()[:16],
    }
    if hook_event_name == "PostToolUse":
        event["tool_response"] = {"stdout": response_stdout, "stderr": "", "interrupted": False}
    print(json.dumps(event))
    return 0


def command_prompt_event(prompt):
    print(json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": prompt}))
    return 0


def command_run(seconds, status_file, cwd, event_file, *argv):
    """Run one hook command with the event on stdin and a time limit; its stdout
    and stderr pass through. The status file gets `invalid-event` (nothing was
    started), `timeout` (it was stopped) or the exit code."""
    event = answer_of(read_text(event_file))
    if event is None or not event.get("hook_event_name"):
        Path(status_file).write_text("invalid-event\n")
        return 0
    with open(event_file) as payload:
        child = subprocess.Popen(argv, stdin=payload, cwd=cwd, start_new_session=True)
    try:
        status = str(child.wait(timeout=float(seconds)))
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            pass
        child.wait()
        status = "timeout"
    Path(status_file).write_text(status + "\n")
    return 0


def command_benign(event_file, stdout_file, rewrite_prefix):
    """Print `ok`, or why the answer to a benign event is not a healthy one."""
    raw = read_text(stdout_file)
    if is_block(raw):
        print("a benign event was blocked (a guard that blocks everything protects nothing)")
    else:
        print(shape_problem(answer_of(read_text(event_file)) or {}, raw, rewrite_prefix) or "ok")
    return 0


def command_must_block(stdout_file, marker, wrong_reason_re=""):
    """Print `ok`, or why the answer is not the block under test. A guard that
    stops answering is a failure, and so is a block for another reason: the
    reason has to START with the marker, not merely mention it."""
    raw = read_text(stdout_file)
    reason = block_reason(raw)
    if not is_block(raw):
        print("the guard did not block (no decision=block and no permissionDecision=deny)")
    elif not reason.startswith(marker):
        print(f"blocked, but the reason does not start with '{marker}'")
    elif wrong_reason_re and re.search(wrong_reason_re, reason):
        print("blocked for another reason than the gate under test")
    else:
        print("ok")
    return 0


def command_must_answer(stdout_file, expected_text):
    """Print `ok`, or why the answer does not show a handler reacting."""
    raw = read_text(stdout_file)
    if is_block(raw):
        print("a benign event was blocked")
    elif expected_text not in text_of(raw):
        print(f"no handler reacted (neither reason nor additionalContext carries '{expected_text}')")
    else:
        print("ok")
    return 0


def command_session_report(stdout_file, hooks_dir, marker, entry_re, health_check, canary_name):
    """Print `ok`, or why the session-start run does not show healthy hooks."""
    names = listed_unhealthy(text_of(read_text(stdout_file)), marker, entry_re)
    if names is None or (names and canary_name not in names):
        print(f"no evidence the checks ran: {health_check} did not list the canary hook as unhealthy")
    else:
        print(unhealthy_problem(names, hooks_dir, (canary_name,)) or "ok")
    return 0


def command_session_hash(session_id):
    print(hashlib.sha256(session_id.encode()).hexdigest()[:12])
    return 0


def command_compile(hooks_dir):
    """Compile in memory: py_compile would write __pycache__ next to live hooks."""
    hooks = Path(hooks_dir)
    directories = [hooks]
    dispatcher = hooks / "pretooluse-dispatcher.py"
    if dispatcher.exists():
        resolved = dispatcher.resolve().parent
        if resolved != hooks.resolve():
            directories.append(resolved)
    seen = set()
    compiled = 0
    failed = 0
    for directory in directories:
        for folder in (directory, directory / "_lib"):
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in names:
                if not name.endswith(".py"):
                    continue
                path = folder / name
                label = str(path.relative_to(directory))
                if directory != hooks:
                    label += f" (in {directory})"
                if path.is_symlink() and not path.exists():
                    print(f"SKIP (dangling symlink) compile {label}")
                    continue
                real = path.resolve()
                if real in seen:
                    continue
                seen.add(real)
                try:
                    compile(path.read_text(), str(path), "exec")
                except (SyntaxError, ValueError, OSError) as error:
                    failed += 1
                    print(f"FAIL compile {label}: {type(error).__name__}: {error}")
                else:
                    compiled += 1
    if compiled == 0:
        print(f"FAIL compile: no hook file compiled in {hooks}")
    elif failed == 0:
        print(f"PASS compile ({compiled} files)")
    return 0


def referenced_handlers(namespace):
    """Handler paths a dispatcher module names: absolute *.py / *.sh strings in
    its globals (also inside lists), plus the last argv item of each _checks() entry."""
    found = []

    def consider(value):
        if isinstance(value, str):
            if value.endswith((".py", ".sh")) and os.path.isabs(value) and value not in found:
                found.append(value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                consider(item)

    for name, value in namespace.items():
        if not name.startswith("__"):
            consider(value)
    checks = namespace.get("_checks")
    if callable(checks):
        for argv, _timeout in checks():
            consider(argv[-1])
    return found


def command_load_routes(dispatcher):
    """Runs in a process of its own (see load_routes): print one dispatcher's handler paths."""
    import runpy

    namespace = runpy.run_path(dispatcher, run_name="probe_live_hooks_manifest")
    print(ROUTES_LINE_PREFIX + json.dumps(referenced_handlers(namespace)))
    return 0


def load_routes(dispatcher, canary_home, disable_names, seconds):
    """Returns (handler paths, problem). The dispatcher is imported in a separate
    process with a time limit, the throwaway HOME and its disable switch set,
    and with the helper's own stdin, which is always /dev/null. So one that
    hangs, reads stdin or runs main() at import can neither hang the probe nor
    act on the caller's HOME."""
    env = {**os.environ, "HOME": canary_home, **{name: "1" for name in disable_names}}
    try:
        done = subprocess.run(
            [sys.executable, __file__, "load-routes", str(dispatcher)],
            capture_output=True, text=True, timeout=seconds, env=env,
        )
    except subprocess.TimeoutExpired:
        return [], f"no answer within {seconds:g}s"
    for line in reversed(done.stdout.splitlines()):
        if line.startswith(ROUTES_LINE_PREFIX):
            return json.loads(line[len(ROUTES_LINE_PREFIX):]), ""
    stderr_lines = done.stderr.strip().splitlines()
    return [], stderr_lines[-1] if stderr_lines else f"it stopped at import with exit code {done.returncode}"


def is_under(path, directory):
    return path.startswith(directory.rstrip("/") + "/")


def command_manifest(hooks_dir, manifest_file, skip_csv, canary_home, disable_names, seconds):
    """Check that each handler a dispatcher names is on disk; record the ones that are.

    A handler that is missing is a broken route even where the dispatcher skips
    it at run time, so it FAILs. Two cases are reported as SKIP: a session-start
    check on the probe's skip list that is absent, and a handler routed outside
    this hooks dir (a path written for another HOME), which is not looked at.
    """
    hooks = Path(hooks_dir)
    canary_hooks = str(Path(canary_home) / ".claude" / "hooks")
    not_run = names_in(skip_csv)
    records = []
    for dispatcher_name, kind in DISPATCHER_KINDS.items():
        dispatcher = hooks / dispatcher_name
        label = f"manifest {dispatcher_name}"
        if not dispatcher.exists():
            print(f"FAIL {label}: dispatcher file not found in {hooks}")
            continue
        handlers, problem = load_routes(dispatcher, canary_home, disable_names.split(), float(seconds))
        if problem:
            print(f"FAIL {label}: cannot be loaded: {problem}")
            continue
        if not handlers:
            print(f"FAIL {label}: names no handler file")
            continue
        own_dirs = (str(hooks), str(dispatcher.resolve().parent))
        failed = 0
        for handler in handlers:
            if is_under(handler, canary_hooks):
                handler = str(hooks) + handler[len(canary_hooks):]
            path = Path(handler)
            if not any(is_under(handler, directory) for directory in own_dirs):
                records.append(f"{kind}-outside\t{handler}")
                print(f"SKIP {label} -> {path.name} (routed to {handler}, outside this hooks dir)")
            elif path.exists():
                records.append(f"{kind}\t{handler}")
            elif path.is_symlink():
                failed += 1
                print(f"FAIL {label} -> {path.name}: routes to a dangling symlink ({handler})")
            elif kind == "session-start" and path.name in not_run:
                print(f"SKIP {label} -> {path.name} (absent at {handler}; the probe does not run it)")
            else:
                failed += 1
                print(f"FAIL {label} -> {path.name}: handler file not found ({handler})")
        if failed == 0:
            print(f"PASS {label} ({len(handlers)} handlers)")
    Path(manifest_file).write_text("".join(f"{record}\n" for record in records))
    return 0


def run_directly(argv, payload, seconds, env):
    """Returns (exit code or None, stdout, stderr, problem)."""
    try:
        done = subprocess.run(
            argv, input=payload, capture_output=True, text=True, timeout=seconds, env=env
        )
    except subprocess.TimeoutExpired:
        return None, "", "", f"timeout after {seconds:g}s"
    return done.returncode, done.stdout, done.stderr, ""


def command_direct(
    manifest_file, events_dir, skip_csv, crash_re, crash_marker, hooks_dir,
    unhealthy_marker, entry_re, canary_home, canary_name, seconds,
):
    """Start each handler directly, so its own exit code and stderr are visible.

    Session-start checks get the throwaway HOME: the health check starts every
    hook in the hooks dir, and none of that may act on the caller's HOME.
    """
    import concurrent.futures

    not_run = names_in(skip_csv)
    canary_env = {**os.environ, "HOME": canary_home}
    events = {"pretooluse": [], "posttooluse": []}
    for event_file in sorted(Path(events_dir).glob("*.json")):
        kind, _, label = event_file.stem.partition("-")
        if kind in events:
            events[kind].append((label, event_file.read_text()))
    jobs = []
    for line in read_text(manifest_file).splitlines():
        kind, _, handler = line.partition("\t")
        name = Path(handler).name
        argv = ["bash", handler] if handler.endswith(".sh") else [sys.executable, handler]
        if kind in events:
            jobs.append((kind, name, argv, events[kind], None))
        elif kind == "session-start" and name not in not_run:
            jobs.append((kind, name, argv, [("empty event", "{}")], canary_env))

    def run_job(job):
        kind, name, argv, payloads, env = job
        problems = []
        for label, payload in payloads:
            exit_code, stdout, stderr, problem = run_directly(argv, payload, float(seconds), env)
            if not problem and exit_code != 0:
                problem = f"exit code {exit_code}"
            if not problem and re.search(crash_re, stderr):
                problem = "stderr shows a crash"
            if not problem and crash_marker in stdout:
                problem = f"stdout contains {crash_marker}"
            if not problem and kind == "session-start":
                names = listed_unhealthy(text_of(stdout), unhealthy_marker, entry_re)
                problem = unhealthy_problem(names, hooks_dir, (canary_name,))
            if problem:
                evidence = [f"      {text[:400]}" for text in stderr.splitlines()[:6]]
                problems.append((label, problem, evidence))
        return kind, name, len(payloads), problems

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_job, jobs))
    if not results:
        print("FAIL handler: the manifest lists no handler to run")
    for kind, name, payload_count, problems in results:
        for label, problem, evidence in problems:
            print(f"FAIL handler {kind} {name} [{label}]: {problem}")
            if evidence:
                print("    stderr:")
                print("\n".join(evidence))
        if not problems:
            plural = "" if payload_count == 1 else "s"
            print(f"PASS handler {kind} {name} ({payload_count} direct run{plural})")
    return 0


COMMANDS = {
    "event": command_event,
    "prompt-event": command_prompt_event,
    "run": command_run,
    "benign": command_benign,
    "must-block": command_must_block,
    "must-answer": command_must_answer,
    "session-report": command_session_report,
    "session-hash": command_session_hash,
    "compile": command_compile,
    "load-routes": command_load_routes,
    "manifest": command_manifest,
    "direct": command_direct,
}

if __name__ == "__main__":
    sys.exit(COMMANDS[sys.argv[1]](*sys.argv[2:]))
PROBE_HELPER
}

# setup_fail <reason>: ends the run with a FAIL.
setup_fail() {
    record_fail "setup" "$1"
    finish
}

# A throwaway HOME whose hooks dir links to every real hook and adds one hook
# that exits 3. The session-start runs and the manifest pass get this HOME.
build_canary_home() {
    local canary_hooks hook_entry
    CANARY_HOME="$WORK_DIR/canary-home"
    canary_hooks="$CANARY_HOME/.claude/hooks"
    mkdir -p "$canary_hooks" || return 1
    for hook_entry in "$HOOKS_DIR"/*; do
        if [ -e "$hook_entry" ] || [ -L "$hook_entry" ]; then
            ln -s "$hook_entry" "$canary_hooks/" || return 1
        fi
    done
    printf 'import sys\n\nsys.exit(3)\n' >"$canary_hooks/$CANARY_NAME"
}

# Prints the interpreter, checks HOME, scrubs the environment, builds the temp
# dir. Ends the run with a FAIL when a precondition is missing.
probe_setup() {
    local temp_root created_dir python_path python_facts session_hash
    case "${HOME:-}" in
        /*) ;;
        *)
            echo "python3: not started"
            setup_fail "HOME is not an absolute path"
            ;;
    esac
    # First line of every run: a wrong interpreter explains a wall of failures.
    python_path="$(command -v python3)"
    python_facts="$(python3 -c 'import platform, sys; print(sys.executable); print(platform.python_version())' </dev/null 2>/dev/null)"
    PYTHON_BIN="${python_facts%%$'\n'*}"
    if [ -z "$python_path" ] || [ ! -x "$PYTHON_BIN" ]; then
        echo "python3: ${python_path:-not found on PATH}"
        setup_fail "python3 could not be started"
    fi
    if [ "$PYTHON_BIN" = "$python_path" ]; then
        echo "python3: $python_path (${python_facts##*$'\n'})"
    else
        echo "python3: $python_path -> $PYTHON_BIN (${python_facts##*$'\n'})"
    fi

    HOOKS_DIR="$HOME/.claude/hooks"
    if [ ! -d "$HOOKS_DIR" ]; then
        setup_fail "hooks dir not found: $HOOKS_DIR"
    fi

    scrub_environment
    export PYTHONDONTWRITEBYTECODE=1
    # Unique per run: a state file left by an earlier run cannot change a verdict.
    PROBE_SESSION_ID="probe-live-hooks-$$-$RANDOM"
    export CLAUDE_CODE_SESSION_ID="$PROBE_SESSION_ID"

    trap cleanup EXIT
    trap 'on_signal 130' INT
    trap 'on_signal 143' TERM
    trap 'on_signal 129' HUP
    # An explicit template: macOS `mktemp -d` alone ignores TMPDIR.
    temp_root="${TMPDIR:-/tmp}"
    WORK_DIR="$(mktemp -d "${temp_root%/}/probe-live-hooks.XXXXXXXX")"
    if [ -z "$WORK_DIR" ] || [ ! -d "$WORK_DIR" ]; then
        WORK_DIR=""
        setup_fail "mktemp -d failed"
    fi
    created_dir="$WORK_DIR"
    WORK_DIR="$(cd "$WORK_DIR" && pwd -P)"
    if [ -z "$WORK_DIR" ]; then
        WORK_DIR="$created_dir"
        setup_fail "cannot resolve the temp dir $created_dir"
    fi
    if printf '%s\n' "$WORK_DIR" | grep -E -q -e "$MIGRATION_PATH_RE"; then
        setup_fail "unusable TMPDIR: $WORK_DIR lies below a migration directory, where write-guard.py blocks every Edit of a file that is not in a repository; run the probe with TMPDIR set elsewhere"
    fi

    # Hooks keep files under TMPDIR and append to these two files as part of
    # normal work; all of it stays in the temp dir.
    if ! mkdir "$WORK_DIR/tmp"; then
        setup_fail "cannot create $WORK_DIR/tmp"
    fi
    export TMPDIR="$WORK_DIR/tmp"
    export ENGRAM_DELIVERY_LOG="$WORK_DIR/engram-delivery.jsonl"
    export ACTIVE_PLAN_CACHE_FILE="$WORK_DIR/active-plan-cache.json"

    STDOUT_FILE="$WORK_DIR/stdout"
    STDERR_FILE="$WORK_DIR/stderr"
    PASS_FILE="$WORK_DIR/pass-output"
    STATUS_FILE="$WORK_DIR/run-status"
    EVENT_FILE="$WORK_DIR/event.json"
    MANIFEST_FILE="$WORK_DIR/manifest.tsv"
    EVENTS_DIR="$WORK_DIR/events"
    HELPER="$WORK_DIR/probe_helper.py"
    HOOK_CWD="$WORK_DIR"
    mkdir "$EVENTS_DIR"
    write_helper "$HELPER"

    # The cleanup removes every state file whose name carries this key, so it
    # is only ever set to twelve hex digits.
    session_hash="$(helper session-hash "$PROBE_SESSION_ID")"
    case "$session_hash" in
        *[!0-9a-f]*) session_hash="" ;;
    esac
    if [ "${#session_hash}" -ne 12 ]; then
        setup_fail "python3 could not run the probe helper"
    fi
    SESSION_STATE_HASH="$session_hash"
    echo "session: $PROBE_SESSION_ID (hook state files carry $SESSION_STATE_HASH)"

    if ! build_canary_home; then
        setup_fail "cannot build the throwaway HOME"
    fi

    # Hooks run from the temp dir, so the caller's directory (and any active
    # plan in its repo) cannot change a verdict.
    if ! cd "$WORK_DIR"; then
        setup_fail "cannot enter the temp dir"
    fi
}

# emit_lines <file>: print a helper pass's PASS/SKIP/FAIL lines, counting the FAILs.
emit_lines() {
    local line
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            "FAIL "*) FAILURES=$((FAILURES + 1)) ;;
        esac
        printf '%s\n' "$line"
    done <"$1"
}

# helper_pass <pass name> <helper arguments ...>
helper_pass() {
    local pass_name="$1" helper_status
    shift
    interruptible helper "$@" >"$PASS_FILE" 2>"$STDERR_FILE"
    helper_status=$?
    emit_lines "$PASS_FILE"
    if [ "$helper_status" -ne 0 ]; then
        record_fail "$pass_name" "the probe helper failed"
        show_evidence "$STDERR_FILE" "stderr"
    fi
}

compile_pass() {
    helper_pass "compile" compile "$HOOKS_DIR"
}

manifest_pass() {
    helper_pass "manifest" manifest "$HOOKS_DIR" "$MANIFEST_FILE" "$SESSION_START_SKIP" \
        "$CANARY_HOME" "$DISPATCHER_DISABLE_VARIABLES" "$MANIFEST_LOAD_TIMEOUT_SECONDS"
}

direct_pass() {
    helper_pass "handler" direct "$MANIFEST_FILE" "$EVENTS_DIR" "$SESSION_START_SKIP" \
        "$HANDLER_STDERR_CRASH_RE" "$HOOK_CRASH_MARKER" "$HOOKS_DIR" "$UNHEALTHY_MARKER" \
        "$UNHEALTHY_ENTRY_RE" "$CANARY_HOME" "$CANARY_NAME" "$DIRECT_RUN_TIMEOUT_SECONDS"
}

# make_event <hook event name> <tool name> <tool_response stdout> [<tool_input key> <value> ...]
make_event() {
    helper event "$@"
}

# save_event <pretooluse|posttooluse> <label> <event json>: keep it for the direct-handler pass.
save_event() {
    printf '%s\n' "$3" >"$EVENTS_DIR/$1-$2.json"
}

# send_event <event json> <command ...>
# Runs the command from HOOK_CWD with the event on stdin and a time limit, and
# leaves its streams in the two files. RUN_STATUS becomes the exit code,
# `timeout`, or `invalid-event` for an event that is empty or not JSON (which
# is never sent); it stays empty when the helper itself could not run.
send_event() {
    local event="$1"
    shift
    : >"$STDOUT_FILE"
    : >"$STDERR_FILE"
    : >"$STATUS_FILE"
    printf '%s\n' "$event" >"$EVENT_FILE"
    interruptible helper run "$DISPATCHER_TIMEOUT_SECONDS" "$STATUS_FILE" "$HOOK_CWD" \
        "$EVENT_FILE" "$@" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    RUN_STATUS="$(cat "$STATUS_FILE")"
}

# run_dispatcher <dispatcher file> <event json>
run_dispatcher() {
    send_event "$2" python3 "$HOOKS_DIR/$1"
}

# crash_reason: prints why the last run counts as broken, or nothing.
crash_reason() {
    if [ "$RUN_STATUS" = "invalid-event" ]; then
        echo "the probe built an event that is empty or not valid JSON"
    elif [ "$RUN_STATUS" = "timeout" ]; then
        echo "no answer within ${DISPATCHER_TIMEOUT_SECONDS}s; the probe stopped it"
    elif [ -z "$RUN_STATUS" ]; then
        echo "the probe helper could not run the hook"
    elif [ "$RUN_STATUS" != "0" ]; then
        echo "exit code $RUN_STATUS"
    elif grep -F -q -e "$HOOK_CRASH_MARKER" "$STDOUT_FILE"; then
        echo "stdout contains $HOOK_CRASH_MARKER"
    elif grep -E -q -e "$DISPATCHER_STDERR_CRASH_RE" "$STDERR_FILE"; then
        echo "stderr shows a crash"
    elif grep -E -i -q -e "$DISPATCHER_BREADCRUMB_RE" "$STDERR_FILE"; then
        echo "the dispatcher reported a handler it could not run cleanly"
    fi
}

# report <probe name> <reason, empty for a pass>
report() {
    if [ -n "$2" ]; then
        record_fail "$1" "$2"
        show_evidence "$STDERR_FILE" "stderr"
        show_evidence "$STDOUT_FILE" "stdout"
    else
        record_pass "$1"
    fi
}

# judge <probe name> <helper judge command> [<argument> ...]
# The last run must be clean, and the helper's judge must say `ok` about its
# answer. A judge that prints nothing (it crashed) is a failure too.
judge() {
    local probe_name="$1" reason answer
    shift
    reason="$(crash_reason)"
    if [ -z "$reason" ]; then
        answer="$(helper "$@")"
        if [ "$answer" != "ok" ]; then
            reason="${answer:-the probe could not read the answer}"
        fi
    fi
    report "$probe_name" "$reason"
}

# judge_benign <probe name>: not blocked, and answered the way a healthy hook
# answers (see shape_problem in the helper).
judge_benign() {
    judge "$1" benign "$EVENT_FILE" "$STDOUT_FILE" "$RTK_REWRITE_PREFIX"
}

# judge_must_block <probe name> <how the reason must start> [<wrong-reason regex>]
judge_must_block() {
    judge "$1" must-block "$STDOUT_FILE" "$2" "${3:-}"
}

# benign_probe <probe name> <dispatcher file> <event json>
benign_probe() {
    run_dispatcher "$2" "$3"
    judge_benign "$1"
}

# must_block_probe <probe name> <dispatcher file> <event json> <marker> [<wrong-reason regex>]
must_block_probe() {
    run_dispatcher "$2" "$3"
    judge_must_block "$1" "$4" "${5:-}"
}

# must_answer_probe <probe name> <dispatcher file> <event json> <text the answer must carry>
must_answer_probe() {
    run_dispatcher "$2" "$3"
    judge "$1" must-answer "$STDOUT_FILE" "$4"
}

# resolved_dir <dir>: its physical path, or nothing.
resolved_dir() {
    (cd "$1" 2>/dev/null && pwd -P)
}

# init_scratch_repo <dir>: `git init` the directory. The git dir is named on
# the command line, so not even a GIT_DIR in the environment can send the init
# into another repository. Returns 2, before anything else is written or
# staged, when git then resolves the directory to some other repository.
init_scratch_repo() {
    local scratch_repo="$1" expected_root actual_root actual_git_dir
    mkdir -p "$scratch_repo" || return 1
    git --git-dir="$scratch_repo/.git" --work-tree="$scratch_repo" init -q -b probe-branch || return 1
    expected_root="$(resolved_dir "$scratch_repo")"
    actual_root="$(resolved_dir "$(git -C "$scratch_repo" rev-parse --show-toplevel)")"
    actual_git_dir="$(resolved_dir "$(git -C "$scratch_repo" rev-parse --absolute-git-dir)")"
    if [ -z "$expected_root" ] || [ "$actual_root" != "$expected_root" ] ||
        [ "$actual_git_dir" != "$expected_root/.git" ]; then
        return 2
    fi
}

# build_scratch_repo <dir>: a repo with project infrastructure and one staged
# Python file (`add -f`: the caller's global gitignore has no say here).
build_scratch_repo() {
    local scratch_repo="$1"
    init_scratch_repo "$scratch_repo" || return
    printf '[project]\nname = "probe"\nversion = "0"\n' >"$scratch_repo/pyproject.toml" || return 1
    printf 'PROBE_VALUE = 1\n' >"$scratch_repo/probe_module.py" || return 1
    git -C "$scratch_repo" add -f probe_module.py
}

# scratch_repo_ready <probe name> <status of the build>: records the FAIL for a
# build that did not work.
scratch_repo_ready() {
    if [ "$2" -eq 2 ]; then
        record_fail "$1" "setup: git resolves the scratch repo to another repository; nothing was staged"
    elif [ "$2" -ne 0 ]; then
        record_fail "$1" "setup: could not build the scratch repo"
        show_evidence "$STDERR_FILE" "stderr"
    fi
    return "$2"
}

# prepare_commit_event <probe name>: builds the scratch repo once and leaves a
# commit event aimed at it in SCRATCH_COMMIT_EVENT. The event is only evaluated
# by the guard; nothing is ever committed.
prepare_commit_event() {
    local scratch_repo="$WORK_DIR/scratch-repo" quoted_repo
    if [ -n "$SCRATCH_COMMIT_EVENT" ]; then
        return 0
    fi
    build_scratch_repo "$scratch_repo" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    scratch_repo_ready "$1" "$?" || return
    quoted_repo="$(printf '%q' "$scratch_repo")"
    SCRATCH_COMMIT_EVENT="$(make_event PreToolUse Bash "" command "git -C $quoted_repo commit -m \"fix: probe\"")"
}

commit_probe() {
    local probe_name="pretooluse-dispatcher commit (must block)"
    prepare_commit_event "$probe_name" || return
    must_block_probe "$probe_name" "pretooluse-dispatcher.py" "$SCRATCH_COMMIT_EVENT" \
        "$COMMIT_GATE_MARKER" "$COMMIT_GATE_WRONG_REASON_RE"
}

# The counterpart of commit_probe: once a test run and a lint run are on
# record for this session, the same commit must go through. A guard that
# blocks every commit fails here.
commit_allowed_probe() {
    local probe_name="pretooluse-dispatcher commit after tests and lint" command
    prepare_commit_event "$probe_name" || return
    while IFS= read -r command; do
        benign_probe "pretooluse-dispatcher Bash $command" "pretooluse-dispatcher.py" \
            "$(make_event PreToolUse Bash "" command "$command")"
        benign_probe "posttooluse-dispatcher Bash $command" "posttooluse-dispatcher.py" \
            "$(make_event PostToolUse Bash "" command "$command")"
    done <<<"$GATE_EVIDENCE_COMMANDS"
    benign_probe "$probe_name" "pretooluse-dispatcher.py" "$SCRATCH_COMMIT_EVENT"
}

# write_plan <status>: (re)writes the plan file of the plan repo.
write_plan() {
    # shellcheck disable=SC2059  # the format is the variable
    printf -- "$PLAN_FILE_FORMAT" "$1" >"$PLAN_FILE"
}

# prepare_plan_repo <probe name>: builds, once, a second scratch repo that
# holds nothing but one plan file with status `planned`.
prepare_plan_repo() {
    PLAN_REPO="$WORK_DIR/plan-repo"
    PLAN_FILE="$PLAN_REPO/docs/plans/probe-plan.md"
    if [ -f "$PLAN_FILE" ]; then
        return 0
    fi
    init_scratch_repo "$PLAN_REPO" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    scratch_repo_ready "$1" "$?" || return
    mkdir -p "$PLAN_REPO/docs/plans" && write_plan "planned"
}

# plan_edit_event <status before> <status after>
plan_edit_event() {
    make_event PreToolUse Edit "" file_path "$PLAN_FILE" old_string "status: $1" new_string "status: $2"
}

# clean-tree-gate.py through the Edit route: the plan is started (the gate
# snapshots the tree, under the probe's TMPDIR), may be completed over a clean
# tree, and may not be completed once an uncommitted file has appeared. The
# file is staged with `add -f`, so it counts as uncommitted work whatever the
# caller's global gitignore says about untracked files.
plan_completion_probe() {
    local probe_name="pretooluse-dispatcher plan completion Edit"
    prepare_plan_repo "$probe_name (must block)" || return
    benign_probe "pretooluse-dispatcher plan start Edit" "pretooluse-dispatcher.py" \
        "$(plan_edit_event "planned" "in-progress")"
    write_plan "in-progress"
    benign_probe "$probe_name, clean tree" "pretooluse-dispatcher.py" \
        "$(plan_edit_event "in-progress" "complete")"
    printf 'work\n' >"$PLAN_REPO/uncommitted-work.txt"
    git -C "$PLAN_REPO" add -f uncommitted-work.txt >/dev/null 2>&1
    must_block_probe "$probe_name, uncommitted work (must block)" "pretooluse-dispatcher.py" \
        "$(plan_edit_event "in-progress" "complete")" "$PLAN_COMPLETION_BLOCK_MARKER"
}

# coding-team-lifecycle.py through the Skill route. The hook looks for an open
# plan in the repo it is started from, so these two runs start in the plan repo.
skill_gate_probe() {
    local probe_name="posttooluse-dispatcher Skill coding-team" skill_event
    prepare_plan_repo "$probe_name, open plan (must block)" || return
    skill_event="$(make_event PostToolUse Skill "" skill "coding-team")"
    HOOK_CWD="$PLAN_REPO"
    write_plan "in-progress"
    must_block_probe "$probe_name, open plan (must block)" "posttooluse-dispatcher.py" \
        "$skill_event" "$SKILL_GATE_BLOCK_MARKER"
    write_plan "complete"
    benign_probe "$probe_name, no open plan" "posttooluse-dispatcher.py" "$skill_event"
    HOOK_CWD="$WORK_DIR"
}

# Runs the dispatcher with the throwaway HOME. The health check must list the
# canary as unhealthy (proof the checks ran) and no other hook.
session_start_probe() {
    send_event '{"hook_event_name": "SessionStart", "source": "startup"}' \
        env HOME="$CANARY_HOME" CT_SESSION_DISPATCHER_SKIP="$SESSION_START_SKIP" \
        python3 "$HOOKS_DIR/session-start-dispatcher.py"
    judge "session-start-dispatcher" session-report "$STDOUT_FILE" "$HOOKS_DIR" "$UNHEALTHY_MARKER" \
        "$UNHEALTHY_ENTRY_RE" "$HEALTH_CHECK_NAME" "$CANARY_NAME"
}

# send_prompt <prompt>: prompt-dispatcher.py limited to the one guard, with the
# throwaway HOME. Its other hooks are not started.
send_prompt() {
    send_event "$(helper prompt-event "$1")" env HOME="$CANARY_HOME" \
        python3 "$HOOKS_DIR/prompt-dispatcher.py" --only "$PROMPT_GUARD_HANDLER"
}

# paul-apply-review-guard.py through the prompt route. Needs the manifest: the
# dispatcher names its hooks by absolute path, and one that points outside this
# hooks dir (a path written for another HOME) is not this tree's guard.
prompt_probe() {
    local probe_name="prompt-dispatcher /paul:apply (must block)" tab
    tab="$(printf '\t')"
    if grep -q -x -F -e "prompt${tab}$HOOKS_DIR/$PROMPT_GUARD_HANDLER" "$MANIFEST_FILE" 2>/dev/null; then
        send_prompt "$PROMPT_GUARD_PROMPT"
        judge_must_block "$probe_name" "$PROMPT_GUARD_BLOCK_MARKER"
        send_prompt "Summarise the probe run."
        judge_benign "prompt-dispatcher benign prompt"
    elif grep -q -E -e "^prompt-outside${tab}.*/$PROMPT_GUARD_HANDLER\$" "$MANIFEST_FILE" 2>/dev/null; then
        echo "SKIP must-block $PROMPT_GUARD_HANDLER (prompt-dispatcher.py routes it outside this hooks dir)"
    else
        record_fail "$probe_name" "prompt-dispatcher.py has no usable route to $PROMPT_GUARD_HANDLER"
    fi
    echo "SKIP prompt-dispatcher other hooks (only $PROMPT_GUARD_HANDLER is run through it: the rest are non-repo hooks or consume CI failure markers; they are compiled, manifest-checked and started with an empty event by the health check under the throwaway HOME, nothing more)"
}

# write-guard.py's mock rule through the Edit route: a mock written into a test
# file is blocked, a clean edit of the same file is not. A guard that blocks
# every edit of a test file fails the second probe.
mock_edit_probes() {
    local test_file="$WORK_DIR/test_probe_target.py"
    printf 'PROBE_VALUE = 1\n' >"$test_file"
    must_block_probe "pretooluse-dispatcher mock Edit (must block)" "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Edit "" file_path "$test_file" old_string "PROBE_VALUE = 1" \
            new_string "from unittest.mock import MagicMock")" \
        "$MOCK_BLOCK_MARKER"
    benign_probe "pretooluse-dispatcher clean test-file Edit" "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Edit "" file_path "$test_file" old_string "PROBE_VALUE = 1" \
            new_string "PROBE_VALUE = 2")"
}

# paul-apply-agent-guard.py through the Agent route. Its must-allow counterpart
# is the benign Agent event.
agent_plan_probe() {
    must_block_probe "pretooluse-dispatcher Agent plan dispatch (must block)" "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Agent "" description "probe" prompt "$AGENT_PLAN_PROMPT")" \
        "$AGENT_PLAN_BLOCK_MARKER"
}

# Builds the benign events and keeps them for the direct-handler pass, which
# replays them. The must-block events are not kept: their answers are already
# read through the dispatcher.
build_benign_events() {
    local benign_file="$WORK_DIR/benign-target.txt"
    LINT_CANARY="warning: probe-live-hooks canary $PROBE_SESSION_ID"
    printf 'probe\n' >"$benign_file"

    PRE_EDIT_EVENT="$(make_event PreToolUse Edit "" file_path "$benign_file" old_string "probe" new_string "x")"
    PRE_BASH_EVENT="$(make_event PreToolUse Bash "" command "ls")"
    PRE_AGENT_EVENT="$(make_event PreToolUse Agent "" description "probe" prompt "Summarise the probe run.")"
    PRE_READ_EVENT="$(make_event PreToolUse Read "" file_path "$benign_file")"
    PRE_SKILL_EVENT="$(make_event PreToolUse Skill "" skill "probe-live-hooks")"
    POST_BASH_EVENT="$(make_event PostToolUse Bash "$LINT_CANARY" command "ruff check probe_module.py")"
    POST_EDIT_EVENT="$(make_event PostToolUse Edit "" file_path "$benign_file" old_string "probe" new_string "x")"
    POST_SKILL_EVENT="$(make_event PostToolUse Skill "" skill "probe-live-hooks")"
    save_event pretooluse Edit "$PRE_EDIT_EVENT"
    save_event pretooluse Bash "$PRE_BASH_EVENT"
    save_event pretooluse Agent "$PRE_AGENT_EVENT"
    save_event pretooluse Read "$PRE_READ_EVENT"
    save_event pretooluse Skill "$PRE_SKILL_EVENT"
    save_event posttooluse Bash "$POST_BASH_EVENT"
    save_event posttooluse Edit "$POST_EDIT_EVENT"
    save_event posttooluse Skill "$POST_SKILL_EVENT"
}

# Every probe of a PreToolUse guard. commit_allowed_probe also sends the two
# PostToolUse events that belong to its test and lint runs.
pretooluse_probes() {
    benign_probe "pretooluse-dispatcher Edit" "pretooluse-dispatcher.py" "$PRE_EDIT_EVENT"
    benign_probe "pretooluse-dispatcher Bash" "pretooluse-dispatcher.py" "$PRE_BASH_EVENT"
    benign_probe "pretooluse-dispatcher Agent" "pretooluse-dispatcher.py" "$PRE_AGENT_EVENT"
    benign_probe "pretooluse-dispatcher Read" "pretooluse-dispatcher.py" "$PRE_READ_EVENT"
    benign_probe "pretooluse-dispatcher Skill" "pretooluse-dispatcher.py" "$PRE_SKILL_EVENT"
    commit_probe
    mock_edit_probes
    agent_plan_probe
    plan_completion_probe
    commit_allowed_probe
}

posttooluse_probes() {
    must_answer_probe "posttooluse-dispatcher Bash (must answer)" "posttooluse-dispatcher.py" \
        "$POST_BASH_EVENT" "$LINT_CANARY"
    benign_probe "posttooluse-dispatcher Edit" "posttooluse-dispatcher.py" "$POST_EDIT_EVENT"
    benign_probe "posttooluse-dispatcher Skill" "posttooluse-dispatcher.py" "$POST_SKILL_EVENT"
    skill_gate_probe
    echo "SKIP posttooluse-dispatcher mcp__codesight__query (its handler appends to the codesight usage log)"
}

run_all_probes() {
    build_benign_events
    compile_pass
    manifest_pass
    pretooluse_probes
    posttooluse_probes
    session_start_probe
    prompt_probe
    direct_pass
}

main() {
    probe_setup
    run_all_probes
    finish
}

# Run only when executed; a test may source the file to call one probe function.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main
fi
