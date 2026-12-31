#!/usr/bin/env bash
# Live-hook probe: says whether the hook dispatchers under ~/.claude/hooks, and
# the handlers they route to, still work. Run it after every edit to a file
# under hooks/.
#
# Usage: bash scripts/probe-live-hooks.sh
#
# The rule it holds itself to: a broken, silenced, or block-everything guard
# makes it FAIL; a healthy tree makes it PASS. So besides "nothing crashed" it
# asks for positive evidence: two events a guard must block, one a handler must
# answer, and one unhealthy hook the health check must report.
#
# The hooks dir is "$HOME/.claude/hooks" (in production per-file symlinks into
# this repo's hooks/; the tests point HOME at a temp dir). Hooks are run with
# JSON events on stdin; the command an event describes is never executed.
#
#   compile      every *.py in the hooks dir and its _lib/, and in the directory
#                pretooluse-dispatcher.py resolves to when that is a different
#                one (source-only hooks have no entry in the hooks dir)
#   manifest     every handler file a dispatcher names exists
#   pretooluse   benign Edit, Bash, Agent, Read and Skill events: no crash, no
#                failure breadcrumb, and NOT blocked
#   must block   a `git commit` aimed at a scratch repo (the probe session ran
#                no tests) and an Edit that puts a mock into a test file
#   posttooluse  a lint command whose output has a warning line, which the lint
#                handler must repeat back; benign Edit and Skill events
#   session      session-start dispatcher against a throwaway HOME whose hooks
#                dir links to every real hook plus one deliberately broken
#                canary hook, which the health check must report
#   handler      each handler the pre/posttooluse dispatchers name, and each
#                session-start check the probe runs, started directly, because
#                the dispatchers drop a handler's stderr and exit code
#
# Not run, and said so with a SKIP line in the output: prompt-dispatcher.py and
# the mcp__codesight__query route.
#
# Before anything runs: every GIT_*, CT_*, WRITE_GUARD_* and ENGRAM_PRETOOL_*
# variable, and the three overrides named in scrub_environment, are removed
# from the environment, so an ambient override cannot turn a broken guard into
# a pass or point git at another repository. The environment is never printed.
#
# What a run touches. Everything the probe itself creates lives in one
# directory, "$TMPDIR/probe-live-hooks.XXXXXXXX", removed on exit: scratch
# repo, event targets, the throwaway HOME, the engram delivery log
# (ENGRAM_DELIVERY_LOG) and the active-plan cache (ACTIVE_PLAN_CACHE_FILE).
# Hooks are started from that directory. Hook state files under /tmp are keyed
# by a session id that is unique per run, and this run's are removed on exit.
# No bytecode is written (PYTHONDONTWRITEBYTECODE). What remains is hooks doing
# their normal work outside that directory, which the probe cannot redirect:
#   - builder-self-check.py starts a detached worker per Edit event; each
#     appends one line to /tmp/builder-self-check.log (two per run)
#   - deploy-drift-check.py creates /tmp/deploy-drift-checked if it is missing
#   - ci-watch-arm.py sweeps stale locks in its own lock directory
#   - hook-health-check.py starts every hook in the hooks dir with an empty
#     event, as it does at every session start
#   - engram-pretool-inject.py asks the `engram` binary about the probe's temp
#     file, and `rtk hook claude` runs for the benign Bash event
#
# Prints one line per probe, then `probe-live-hooks: PASS` (exit 0) or
# `probe-live-hooks: FAIL (<n>)` (exit 1).
set -u

# --- Hook wording the probe depends on: one variable each ----------------------
# Block reason git-safety-guard.py gives a commit with no recorded test or lint
# run. Plan Task 17 reworks that gate: update this line when its wording changes.
COMMIT_GATE_MARKER="PRE-COMPLETION CHECKLIST FAILED"
# Block reasons that mean the commit was refused for some other reason.
COMMIT_GATE_WRONG_REASON_RE='Ambiguous working directory|UNPARSEABLE'
# Block reason write-guard.py gives a mock written into a test file.
MOCK_BLOCK_MARKER="Mock usage detected"
# Line hook-health-check.py prints above its list of unhealthy hooks.
UNHEALTHY_MARKER="unhealthy hook(s) detected"
# A dispatcher's own stderr notes about a handler it could not run cleanly.
DISPATCHER_BREADCRUMB_RE='-dispatcher: .*(unexpected exit code|possible crash|cannot run|error in|timeout|swallowed|handler not found|exit [0-9])'
# What a handler that caught its own exception leaves on stderr.
HANDLER_CRASH_RE='Traceback|crashed with'
# Session-start checks the probe never runs: network, non-repo, or engram.
SESSION_START_SKIP="ci-orphan-detector.sh,context-staleness-check.py,weekly-synthesis-check.py,engram-session-start.py"
# Session-start check that must report the canary hook.
HEALTH_CHECK_NAME="hook-health-check.py"
# Directory hooks/_lib/state.py keeps session-keyed state files in.
HOOK_STATE_DIR="/tmp"

FAILURES=0
WORK_DIR=""
SESSION_STATE_HASH=""
EVENT_PROBLEM=""
DISPATCHER_EXIT=0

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

# Removes the temp dir and this run's session-keyed hook state files.
cleanup() {
    cd / || true
    if [ -n "$WORK_DIR" ]; then
        rm -rf "$WORK_DIR"
    fi
    if [ "${#SESSION_STATE_HASH}" -eq 12 ]; then
        rm -f "$HOOK_STATE_DIR"/*-"$SESSION_STATE_HASH".json \
            "$HOOK_STATE_DIR"/*-"$SESSION_STATE_HASH".json.*.tmp
    fi
}

# Removes every variable that can disable, skip or redirect a hook check, and
# every GIT_* variable (an ambient GIT_DIR would send the scratch repo's
# `git add` into another repository). Names only are read, never values.
scrub_environment() {
    local variable_name
    for variable_name in $(compgen -v GIT_); do unset "$variable_name"; done
    for variable_name in $(compgen -v CT_); do unset "$variable_name"; done
    for variable_name in $(compgen -v WRITE_GUARD_); do unset "$variable_name"; done
    for variable_name in $(compgen -v ENGRAM_PRETOOL_); do unset "$variable_name"; done
    unset CODING_TEAM_MAIN_ROOT
    unset CODING_TEAM_TEST_SEAM
    unset PAUL_APPLY_GATE_DISABLE
}

helper() {
    python3 "$HELPER" "$@"
}

# write_helper <file>: the Python half of the probe (JSON, manifest, direct runs).
write_helper() {
    cat >"$1" <<'PROBE_HELPER'
"""Python half of probe-live-hooks.sh. Written into the probe's temp dir."""

import concurrent.futures
import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

DISPATCHER_KINDS = {
    "pretooluse-dispatcher.py": "pretooluse",
    "posttooluse-dispatcher.py": "posttooluse",
    "session-start-dispatcher.py": "session-start",
    "prompt-dispatcher.py": "prompt",
}
HANDLER_TIMEOUT_SECONDS = 60


def read_text(path):
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def answer_of(raw):
    """The hook answer as a dict, or None when stdout is not one JSON object."""
    try:
        answer = json.loads(raw)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def is_block(raw):
    answer = answer_of(raw)
    if answer is None:
        return False
    specific = answer.get("hookSpecificOutput")
    denied = isinstance(specific, dict) and specific.get("permissionDecision") == "deny"
    return answer.get("decision") == "block" or denied


def text_of(raw):
    """Everything a hook answer says in words; plain-text stdout is returned as is."""
    answer = answer_of(raw)
    if answer is None:
        return raw
    specific = answer.get("hookSpecificOutput")
    if not isinstance(specific, dict):
        specific = {}
    parts = [
        answer.get("reason"),
        answer.get("systemMessage"),
        specific.get("permissionDecisionReason"),
        specific.get("additionalContext"),
    ]
    return "\n".join(part for part in parts if isinstance(part, str))


def unhealthy_entries(text, hooks_dir, marker, tolerated_names):
    """Unhealthy hooks the health check lists, minus the ones the probe tolerates.

    Tolerated: the canary, and a dangling symlink in the hooks dir (a deleted
    hook whose link has not been pruned yet; the compile pass reports it as
    SKIP). A report with the marker but no readable entry counts as unhealthy.
    """
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if marker in line:
            break
    else:
        return []
    names = []
    for line in lines[index + 1:]:
        if not line.strip():
            break
        match = re.match(r"\s*-\s+(?:\[external\]\s+)?([^:]+):", line)
        if match:
            names.append(match.group(1).strip())
    if not names:
        return ["(a report with no readable entry)"]
    offenders = []
    for name in names:
        link = Path(hooks_dir) / name
        dangling = link.is_symlink() and not link.exists()
        if name not in tolerated_names and not dangling:
            offenders.append(name)
    return offenders


def command_event(hook_event_name, tool_name, response_stdout, *pairs):
    event = {
        "hook_event_name": hook_event_name,
        "tool_name": tool_name,
        "tool_input": dict(zip(pairs[0::2], pairs[1::2])),
    }
    if hook_event_name == "PostToolUse":
        event["tool_response"] = {"stdout": response_stdout, "stderr": "", "interrupted": False}
    print(json.dumps(event))
    return 0


def command_check_event():
    event = answer_of(sys.stdin.read())
    return 0 if event is not None and event.get("tool_name") else 1


def command_verdict(stdout_file):
    print("block" if is_block(read_text(stdout_file)) else "pass")
    return 0


def command_text(stdout_file):
    print(text_of(read_text(stdout_file)))
    return 0


def command_unhealthy(stdout_file, hooks_dir, marker, *tolerated_names):
    text = text_of(read_text(stdout_file))
    for name in unhealthy_entries(text, hooks_dir, marker, tolerated_names):
        print(name)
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


def command_manifest(hooks_dir, manifest_file, skip_csv):
    """Check that each handler a dispatcher names is on disk; record the ones that are.

    A handler that is missing is a broken route even where the dispatcher skips
    it at run time, so it FAILs. Two exceptions are reported as SKIP: handlers
    of prompt-dispatcher.py and session-start checks on the probe's skip list,
    neither of which the probe runs.
    """
    hooks = Path(hooks_dir)
    not_run = {name for name in skip_csv.split(",") if name}
    records = []
    for dispatcher_name, kind in DISPATCHER_KINDS.items():
        dispatcher = hooks / dispatcher_name
        label = f"manifest {dispatcher_name}"
        if not dispatcher.exists():
            print(f"FAIL {label}: dispatcher file not found in {hooks}")
            continue
        try:
            namespace = runpy.run_path(str(dispatcher), run_name="probe_live_hooks_manifest")
            handlers = referenced_handlers(namespace)
        except BaseException as error:  # noqa: BLE001 - a dispatcher that cannot load is the finding
            print(f"FAIL {label}: cannot be loaded: {type(error).__name__}: {error}")
            continue
        if not handlers:
            print(f"FAIL {label}: names no handler file")
            continue
        failed = 0
        for handler in handlers:
            path = Path(handler)
            if path.exists():
                records.append(f"{kind}\t{handler}")
            elif path.is_symlink():
                failed += 1
                print(f"FAIL {label} -> {path.name}: routes to a dangling symlink ({handler})")
            elif kind == "prompt" or (kind == "session-start" and path.name in not_run):
                print(f"SKIP {label} -> {path.name} (absent at {handler}; the probe does not run it)")
            else:
                failed += 1
                print(f"FAIL {label} -> {path.name}: handler file not found ({handler})")
        if failed == 0:
            print(f"PASS {label} ({len(handlers)} handlers)")
    Path(manifest_file).write_text("".join(f"{record}\n" for record in records))
    return 0


def run_directly(argv, payload):
    """Returns (exit code or None, stdout, stderr, problem)."""
    try:
        done = subprocess.run(
            argv, input=payload, capture_output=True, text=True, timeout=HANDLER_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired:
        return None, "", "", f"timeout after {HANDLER_TIMEOUT_SECONDS}s"
    except OSError as error:
        return None, "", "", f"cannot run: {error}"
    return done.returncode, done.stdout, done.stderr, ""


def command_direct(manifest_file, events_dir, skip_csv, crash_re, hooks_dir, unhealthy_marker):
    """Start each handler directly, so its own exit code and stderr are visible."""
    not_run = {name for name in skip_csv.split(",") if name}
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
            jobs.append((kind, name, argv, events[kind]))
        elif kind == "session-start" and name not in not_run:
            jobs.append((kind, name, argv, [("empty event", "{}")]))

    def run_job(job):
        kind, name, argv, payloads = job
        problems = []
        for label, payload in payloads:
            exit_code, stdout, stderr, problem = run_directly(argv, payload)
            if not problem and exit_code != 0:
                problem = f"exit code {exit_code}"
            if not problem and re.search(crash_re, stderr):
                problem = "stderr shows a crash"
            if not problem and "HOOK CRASH" in stdout:
                problem = "stdout contains HOOK CRASH"
            if not problem and kind == "session-start":
                offenders = unhealthy_entries(text_of(stdout), hooks_dir, unhealthy_marker, ())
                if offenders:
                    problem = "reports unhealthy hooks: " + ", ".join(offenders)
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
    "check-event": command_check_event,
    "verdict": command_verdict,
    "text": command_text,
    "unhealthy": command_unhealthy,
    "session-hash": command_session_hash,
    "compile": command_compile,
    "manifest": command_manifest,
    "direct": command_direct,
}

if __name__ == "__main__":
    sys.exit(COMMANDS[sys.argv[1]](*sys.argv[2:]))
PROBE_HELPER
}

# Checks HOME, scrubs the environment, builds the temp dir. Ends the run with a
# FAIL when a precondition is missing.
probe_setup() {
    local temp_root
    case "${HOME:-}" in
        /*) ;;
        *)
            record_fail "setup" "HOME is not an absolute path"
            finish
            ;;
    esac

    HOOKS_DIR="$HOME/.claude/hooks"
    if [ ! -d "$HOOKS_DIR" ]; then
        record_fail "setup" "hooks dir not found: $HOOKS_DIR"
        finish
    fi

    scrub_environment
    export PYTHONDONTWRITEBYTECODE=1
    # Unique per run: a state file left by an earlier run cannot change a verdict.
    PROBE_SESSION_ID="probe-live-hooks-$$-$RANDOM"
    export CLAUDE_CODE_SESSION_ID="$PROBE_SESSION_ID"

    # An explicit template: macOS `mktemp -d` alone ignores TMPDIR.
    temp_root="${TMPDIR:-/tmp}"
    WORK_DIR="$(mktemp -d "${temp_root%/}/probe-live-hooks.XXXXXXXX")"
    if [ -z "$WORK_DIR" ] || [ ! -d "$WORK_DIR" ]; then
        WORK_DIR=""
        record_fail "setup" "mktemp -d failed"
        finish
    fi
    trap cleanup EXIT
    WORK_DIR="$(cd "$WORK_DIR" && pwd -P)"

    # Hooks append to these two files as part of normal work; keep both in the temp dir.
    export ENGRAM_DELIVERY_LOG="$WORK_DIR/engram-delivery.jsonl"
    export ACTIVE_PLAN_CACHE_FILE="$WORK_DIR/active-plan-cache.json"

    STDOUT_FILE="$WORK_DIR/stdout"
    STDERR_FILE="$WORK_DIR/stderr"
    PASS_FILE="$WORK_DIR/pass-output"
    TEXT_FILE="$WORK_DIR/answer-text"
    MANIFEST_FILE="$WORK_DIR/manifest.tsv"
    EVENTS_DIR="$WORK_DIR/events"
    HELPER="$WORK_DIR/probe_helper.py"
    mkdir "$EVENTS_DIR"
    write_helper "$HELPER"

    SESSION_STATE_HASH="$(helper session-hash "$PROBE_SESSION_ID")"
    if [ "${#SESSION_STATE_HASH}" -ne 12 ]; then
        SESSION_STATE_HASH=""
        record_fail "setup" "python3 could not run the probe helper"
        finish
    fi

    # Hooks run from the temp dir, so the caller's directory (and any active
    # plan in its repo) cannot change a verdict.
    if ! cd "$WORK_DIR"; then
        record_fail "setup" "cannot enter the temp dir"
        finish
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
    local pass_name="$1"
    shift
    if helper "$@" >"$PASS_FILE" 2>"$STDERR_FILE"; then
        emit_lines "$PASS_FILE"
    else
        emit_lines "$PASS_FILE"
        record_fail "$pass_name" "the probe helper failed"
        show_evidence "$STDERR_FILE" "stderr"
    fi
}

# make_event <hook event name> <tool name> <tool_response stdout> [<tool_input key> <value> ...]
make_event() {
    helper event "$@"
}

# save_event <pretooluse|posttooluse> <label> <event json>: keep it for the direct-handler pass.
save_event() {
    printf '%s\n' "$3" >"$EVENTS_DIR/$1-$2.json"
}

# run_dispatcher <dispatcher file> <event json>
# Leaves the exit code in DISPATCHER_EXIT and the streams in the two files. An
# event that is empty or not JSON is never sent: EVENT_PROBLEM says why.
run_dispatcher() {
    : >"$STDOUT_FILE"
    : >"$STDERR_FILE"
    DISPATCHER_EXIT=0
    EVENT_PROBLEM=""
    if ! printf '%s' "$2" | helper check-event; then
        EVENT_PROBLEM="the probe built an event that is empty or not valid JSON"
        return
    fi
    printf '%s\n' "$2" | python3 "$HOOKS_DIR/$1" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    DISPATCHER_EXIT=$?
}

# crash_reason: prints why the last dispatcher run counts as broken, or nothing.
crash_reason() {
    if [ -n "$EVENT_PROBLEM" ]; then
        echo "$EVENT_PROBLEM"
    elif [ "$DISPATCHER_EXIT" -ne 0 ]; then
        echo "exit code $DISPATCHER_EXIT"
    elif grep -q 'HOOK CRASH' "$STDOUT_FILE"; then
        echo "stdout contains HOOK CRASH"
    elif grep -q -e 'Traceback' -e 'CRASH' -e 'crashed with' "$STDERR_FILE"; then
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

# answer_has <fixed text>: the last answer's wording contains the text.
answer_has() {
    helper text "$STDOUT_FILE" >"$TEXT_FILE" && grep -F -q -e "$1" "$TEXT_FILE"
}

# benign_probe <probe name> <dispatcher file> <event json>
# An event no guard has a reason to stop: must run clean and must not be blocked.
benign_probe() {
    local reason verdict
    run_dispatcher "$2" "$3"
    reason="$(crash_reason)"
    if [ -z "$reason" ]; then
        verdict="$(helper verdict "$STDOUT_FILE")"
        if [ "$verdict" = "block" ]; then
            reason="a benign event was blocked (a guard that blocks everything protects nothing)"
        elif [ "$verdict" != "pass" ]; then
            reason="the probe could not read the answer"
        fi
    fi
    report "$1" "$reason"
}

# must_block_probe <probe name> <dispatcher file> <event json> <marker> [<wrong-reason regex>]
# A guard that stops answering is a failure, and so is a block for another reason.
must_block_probe() {
    local reason
    run_dispatcher "$2" "$3"
    reason="$(crash_reason)"
    if [ -z "$reason" ]; then
        if [ "$(helper verdict "$STDOUT_FILE")" != "block" ]; then
            reason="the guard did not block (no decision=block and no permissionDecision=deny)"
        elif ! answer_has "$4"; then
            reason="blocked, but the reason does not say '$4'"
        elif [ -n "${5:-}" ] && grep -E -q -e "$5" "$TEXT_FILE"; then
            reason="blocked for another reason than the gate under test"
        fi
    fi
    report "$1" "$reason"
}

# must_answer_probe <probe name> <dispatcher file> <event json> <text the answer must carry>
must_answer_probe() {
    local reason
    run_dispatcher "$2" "$3"
    reason="$(crash_reason)"
    if [ -z "$reason" ]; then
        if [ "$(helper verdict "$STDOUT_FILE")" != "pass" ]; then
            reason="a benign event was blocked"
        elif ! answer_has "$4"; then
            reason="no handler reacted (neither reason nor additionalContext carries '$4')"
        fi
    fi
    report "$1" "$reason"
}

# resolved_dir <dir>: its physical path, or nothing.
resolved_dir() {
    (cd "$1" 2>/dev/null && pwd -P)
}

# build_scratch_repo <dir>: a repo with project infrastructure and one staged
# Python file. Returns 2, before anything is staged, when git resolves the
# directory to some other repository.
build_scratch_repo() {
    local scratch_repo="$1" expected_root actual_root actual_git_dir
    git init -q -b probe-branch "$scratch_repo" || return 1
    expected_root="$(resolved_dir "$scratch_repo")"
    actual_root="$(resolved_dir "$(git -C "$scratch_repo" rev-parse --show-toplevel)")"
    actual_git_dir="$(resolved_dir "$(git -C "$scratch_repo" rev-parse --absolute-git-dir)")"
    if [ -z "$expected_root" ] || [ "$actual_root" != "$expected_root" ] ||
        [ "$actual_git_dir" != "$expected_root/.git" ]; then
        return 2
    fi
    printf '[project]\nname = "probe"\nversion = "0"\n' >"$scratch_repo/pyproject.toml" || return 1
    printf 'PROBE_VALUE = 1\n' >"$scratch_repo/probe_module.py" || return 1
    git -C "$scratch_repo" add probe_module.py
}

# The commit event is only evaluated by the guard; nothing is ever committed.
commit_probe() {
    local probe_name="pretooluse-dispatcher commit (must block)"
    local scratch_repo="$WORK_DIR/scratch-repo" build_status quoted_repo
    build_scratch_repo "$scratch_repo" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    build_status=$?
    if [ "$build_status" -eq 2 ]; then
        record_fail "$probe_name" "setup: git resolves the scratch repo to another repository; nothing was staged"
        return
    elif [ "$build_status" -ne 0 ]; then
        record_fail "$probe_name" "setup: could not build the scratch repo"
        show_evidence "$STDERR_FILE" "stderr"
        return
    fi
    quoted_repo="$(printf '%q' "$scratch_repo")"
    must_block_probe "$probe_name" "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Bash "" command "git -C $quoted_repo commit -m \"fix: probe\"")" \
        "$COMMIT_GATE_MARKER" "$COMMIT_GATE_WRONG_REASON_RE"
}

# Runs the dispatcher with HOME pointed at a throwaway dir whose hooks dir links
# to every real hook and adds one hook that exits 3. The health check must name
# that canary (proof the checks ran) and no other hook.
session_start_probe() {
    local probe_name="session-start-dispatcher" canary_name="probe-live-hooks-canary.py"
    local canary_home="$WORK_DIR/canary-home" canary_hooks hook_entry offenders reason=""
    canary_hooks="$canary_home/.claude/hooks"
    mkdir -p "$canary_hooks"
    for hook_entry in "$HOOKS_DIR"/*; do
        ln -s "$hook_entry" "$canary_hooks/"
    done
    printf 'import sys\n\nsys.exit(3)\n' >"$canary_hooks/$canary_name"

    printf '%s\n' '{"hook_event_name": "SessionStart", "source": "startup"}' |
        HOME="$canary_home" CT_SESSION_DISPATCHER_SKIP="$SESSION_START_SKIP" \
            python3 "$HOOKS_DIR/session-start-dispatcher.py" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    DISPATCHER_EXIT=$?
    EVENT_PROBLEM=""
    reason="$(crash_reason)"
    if [ -z "$reason" ] && ! grep -F -q -e "$canary_name" "$STDOUT_FILE"; then
        reason="no evidence the checks ran: $HEALTH_CHECK_NAME did not report the canary hook"
    fi
    if [ -z "$reason" ]; then
        offenders="$(helper unhealthy "$STDOUT_FILE" "$HOOKS_DIR" "$UNHEALTHY_MARKER" "$canary_name")"
        if [ -n "$offenders" ]; then
            reason="reports unhealthy hooks: $(printf '%s' "$offenders" | tr '\n' ' ')"
        fi
    fi
    report "$probe_name" "$reason"
}

run_all_probes() {
    local benign_file="$WORK_DIR/benign-target.txt"
    local mock_test_file="$WORK_DIR/test_probe_target.py"
    local lint_canary="warning: probe-live-hooks canary $PROBE_SESSION_ID"
    local pre_edit pre_bash pre_agent pre_read pre_skill post_bash post_edit post_skill

    printf 'probe\n' >"$benign_file"
    printf 'PROBE_VALUE = 1\n' >"$mock_test_file"

    pre_edit="$(make_event PreToolUse Edit "" file_path "$benign_file" old_string "probe" new_string "x")"
    pre_bash="$(make_event PreToolUse Bash "" command "ls")"
    pre_agent="$(make_event PreToolUse Agent "" description "probe" prompt "Summarise the probe run.")"
    pre_read="$(make_event PreToolUse Read "" file_path "$benign_file")"
    pre_skill="$(make_event PreToolUse Skill "" skill "probe-live-hooks")"
    post_bash="$(make_event PostToolUse Bash "$lint_canary" command "ruff check probe_module.py")"
    post_edit="$(make_event PostToolUse Edit "" file_path "$benign_file" old_string "probe" new_string "x")"
    post_skill="$(make_event PostToolUse Skill "" skill "probe-live-hooks")"
    save_event pretooluse Edit "$pre_edit"
    save_event pretooluse Bash "$pre_bash"
    save_event pretooluse Agent "$pre_agent"
    save_event pretooluse Read "$pre_read"
    save_event posttooluse Bash "$post_bash"
    save_event posttooluse Edit "$post_edit"
    save_event posttooluse Skill "$post_skill"

    helper_pass "compile" compile "$HOOKS_DIR"
    helper_pass "manifest" manifest "$HOOKS_DIR" "$MANIFEST_FILE" "$SESSION_START_SKIP"

    benign_probe "pretooluse-dispatcher Edit" "pretooluse-dispatcher.py" "$pre_edit"
    benign_probe "pretooluse-dispatcher Bash" "pretooluse-dispatcher.py" "$pre_bash"
    benign_probe "pretooluse-dispatcher Agent" "pretooluse-dispatcher.py" "$pre_agent"
    benign_probe "pretooluse-dispatcher Read" "pretooluse-dispatcher.py" "$pre_read"
    benign_probe "pretooluse-dispatcher Skill" "pretooluse-dispatcher.py" "$pre_skill"
    commit_probe
    must_block_probe "pretooluse-dispatcher mock Edit (must block)" "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Edit "" file_path "$mock_test_file" old_string "PROBE_VALUE = 1" \
            new_string "from unittest.mock import MagicMock")" \
        "$MOCK_BLOCK_MARKER"

    must_answer_probe "posttooluse-dispatcher Bash (must answer)" "posttooluse-dispatcher.py" \
        "$post_bash" "$lint_canary"
    benign_probe "posttooluse-dispatcher Edit" "posttooluse-dispatcher.py" "$post_edit"
    benign_probe "posttooluse-dispatcher Skill" "posttooluse-dispatcher.py" "$post_skill"
    echo "SKIP posttooluse-dispatcher mcp__codesight__query (its handler appends to the codesight usage log)"

    session_start_probe
    helper_pass "handler" direct "$MANIFEST_FILE" "$EVENTS_DIR" "$SESSION_START_SKIP" \
        "$HANDLER_CRASH_RE" "$HOOKS_DIR" "$UNHEALTHY_MARKER"
    echo "SKIP prompt-dispatcher run (it runs non-repo hooks from hard-coded paths and one of its hooks consumes CI failure markers; compiled and manifest-checked only)"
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
