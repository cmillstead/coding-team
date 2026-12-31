#!/usr/bin/env bash
# Live-hook probe: says whether the hook dispatchers under ~/.claude/hooks
# still run. Run it after every edit to a file under hooks/.
#
# Usage: bash scripts/probe-live-hooks.sh
#
# The hooks dir is "$HOME/.claude/hooks" (in production the symlinks into this
# repo's hooks/; the tests point HOME at a temp dir). The script only reads the
# hooks: it compiles them in memory, feeds each dispatcher a JSON event on
# stdin, and never executes the command an event describes.
#
#   Pass 1   compile every *.py in the hooks dir and _lib/ in memory
#   Pass 2   pretooluse/Edit, pretooluse/Bash, posttooluse/Bash, posttooluse/Edit
#   Pass 2b  pretooluse/Bash with a `git commit` aimed at a scratch repo; the
#            guard must answer with a block (the probe session ran no tests)
#   Pass 3   session-start dispatcher
#
# Guard escape hatches are removed from the environment first, so an ambient
# override cannot turn a broken guard into a pass. The environment is never
# printed.
#
# Prints one line per probe, then `probe-live-hooks: PASS` (exit 0) or
# `probe-live-hooks: FAIL (<n>)` (exit 1).
set -u

FAILURES=0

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

case "${HOME:-}" in
    /*) ;;
    *)
        record_fail "setup" "HOME is not an absolute path"
        finish
        ;;
esac

HOOKS_DIR="$HOME/.claude/hooks"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

if [ ! -d "$HOOKS_DIR" ]; then
    record_fail "setup" "hooks dir not found: $HOOKS_DIR"
    finish
fi

# --- Environment: scrub escape hatches, isolate state, write no bytecode -----
unset GIT_SAFETY_ALLOW_COMPOUND
unset WRITE_GUARD_ALLOW_INSTRUCTION_EDIT
unset WRITE_GUARD_ALLOW_MIGRATION_EDIT
unset WRITE_GUARD_ALLOW_PHASE_SKIP
unset CODING_TEAM_MAIN_ROOT
unset CODING_TEAM_TEST_SEAM
for variable_name in $(compgen -v CT_); do
    case "$variable_name" in
        CT_*_DISPATCHER_DISABLE | CT_*_DISPATCHER_SKIP) unset "$variable_name" ;;
    esac
done

export PYTHONDONTWRITEBYTECODE=1
export CLAUDE_CODE_SESSION_ID=probe-live-hooks

WORK_DIR="$(mktemp -d)"
if [ -z "$WORK_DIR" ] || [ ! -d "$WORK_DIR" ]; then
    record_fail "setup" "mktemp -d failed"
    finish
fi
trap 'rm -rf "$WORK_DIR"' EXIT

# The engram injector appends one line per Edit to its delivery log; send the
# probe's line to the temp dir so a probe run adds nothing to the live log.
export ENGRAM_DELIVERY_LOG="$WORK_DIR/engram-delivery.jsonl"

STDOUT_FILE="$WORK_DIR/stdout"
STDERR_FILE="$WORK_DIR/stderr"

# --- Pass 1: in-memory compile ------------------------------------------------
# Never py_compile: it writes __pycache__ files next to the live hooks.
compile_pass() {
    local hook_file relative_name compiled_count=0 error_line
    for hook_file in "$HOOKS_DIR"/*.py "$HOOKS_DIR"/_lib/*.py; do
        relative_name="${hook_file#"$HOOKS_DIR"/}"
        if [ -L "$hook_file" ] && [ ! -e "$hook_file" ]; then
            echo "SKIP (dangling symlink) compile $relative_name"
            continue
        fi
        if [ ! -e "$hook_file" ]; then
            continue # a glob that matched nothing
        fi
        if python3 -c 'import sys; compile(open(sys.argv[1]).read(), sys.argv[1], "exec")' \
            "$hook_file" >"$STDOUT_FILE" 2>"$STDERR_FILE"; then
            compiled_count=$((compiled_count + 1))
        else
            error_line="$(sed -n '$p' "$STDERR_FILE")"
            record_fail "compile $relative_name" "${error_line:-does not compile}"
        fi
    done
    if [ "$compiled_count" -eq 0 ]; then
        record_fail "compile" "no hook file compiled in $HOOKS_DIR"
    else
        record_pass "compile ($compiled_count files)"
    fi
}

# --- Event construction ---------------------------------------------------------
# make_event <hook event name> <tool name> <tool_input key> <value> [<key> <value> ...]
# Prints one JSON event. PostToolUse events carry a tool_response.
make_event() {
    python3 -c '
import json
import sys

hook_event_name, tool_name = sys.argv[1], sys.argv[2]
pairs = sys.argv[3:]
event = {
    "hook_event_name": hook_event_name,
    "tool_name": tool_name,
    "tool_input": dict(zip(pairs[0::2], pairs[1::2])),
}
if hook_event_name == "PostToolUse":
    event["tool_response"] = {"stdout": "", "stderr": "", "interrupted": False}
print(json.dumps(event))
' "$@"
}

# run_dispatcher <dispatcher file> <event json>
# Leaves the exit code in DISPATCHER_EXIT and the streams in the two files.
run_dispatcher() {
    printf '%s\n' "$2" | python3 "$HOOKS_DIR/$1" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    DISPATCHER_EXIT=$?
}

# crash_reason: prints why the last dispatcher run counts as broken, or nothing.
crash_reason() {
    if [ "$DISPATCHER_EXIT" -ne 0 ]; then
        echo "exit code $DISPATCHER_EXIT"
    elif grep -q 'HOOK CRASH' "$STDOUT_FILE"; then
        echo "stdout contains HOOK CRASH"
    elif grep -q -e 'Traceback' -e 'CRASH' "$STDERR_FILE"; then
        echo "stderr contains Traceback or CRASH"
    fi
}

# --- Pass 2: four dispatcher probes ------------------------------------------
# dispatcher_probe <probe name> <dispatcher file> <event json>
dispatcher_probe() {
    local reason
    run_dispatcher "$2" "$3"
    reason="$(crash_reason)"
    if [ -n "$reason" ]; then
        record_fail "$1" "$reason"
        show_evidence "$STDERR_FILE" "stderr"
        show_evidence "$STDOUT_FILE" "stdout"
    else
        record_pass "$1"
    fi
}

# --- Pass 2b: commit path, against a scratch repo ----------------------------
# The event is only evaluated by the guard; nothing is ever committed.
commit_probe() {
    local probe_name="pretooluse-dispatcher commit" scratch_repo="$WORK_DIR/scratch-repo" reason
    local quoted_repo
    if ! {
        git init -q -b probe-branch "$scratch_repo" &&
            printf '[project]\nname = "probe"\nversion = "0"\n' >"$scratch_repo/pyproject.toml" &&
            printf 'PROBE_VALUE = 1\n' >"$scratch_repo/probe_module.py" &&
            git -C "$scratch_repo" add probe_module.py
    } >"$STDOUT_FILE" 2>"$STDERR_FILE"; then
        record_fail "$probe_name" "could not build the scratch repo"
        show_evidence "$STDERR_FILE" "stderr"
        return
    fi

    quoted_repo="$(printf '%q' "$scratch_repo")"
    run_dispatcher "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Bash command "git -C $quoted_repo commit -m \"fix: probe\"")"
    reason="$(crash_reason)"
    if [ -z "$reason" ] && ! python3 -c '
import json
import sys

try:
    answer = json.loads(open(sys.argv[1]).read())
except (OSError, ValueError):
    sys.exit(1)
sys.exit(0 if isinstance(answer, dict) and answer.get("decision") == "block" else 1)
' "$STDOUT_FILE"; then
        reason="guard did not answer with decision=block (a commit with no test run must be blocked)"
    fi
    if [ -n "$reason" ]; then
        record_fail "$probe_name" "$reason"
        show_evidence "$STDERR_FILE" "stderr"
        show_evidence "$STDOUT_FILE" "stdout"
    else
        record_pass "$probe_name"
    fi
}

# --- Pass 3: session-start dispatcher -----------------------------------------
session_start_probe() {
    local probe_name="session-start-dispatcher"
    printf '%s\n' '{"hook_event_name": "SessionStart", "source": "startup"}' |
        CT_SESSION_DISPATCHER_SKIP=ci-orphan-detector.sh,context-staleness-check.py,weekly-synthesis-check.py,engram-session-start.py \
            python3 "$HOOKS_DIR/session-start-dispatcher.py" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    DISPATCHER_EXIT=$?
    if [ "$DISPATCHER_EXIT" -ne 0 ]; then
        record_fail "$probe_name" "exit code $DISPATCHER_EXIT"
        show_evidence "$STDERR_FILE" "stderr"
    elif grep -q 'Traceback' "$STDERR_FILE"; then
        record_fail "$probe_name" "stderr contains Traceback"
        show_evidence "$STDERR_FILE" "stderr"
    else
        record_pass "$probe_name"
    fi
}

README_PATH="$REPO_ROOT/README.md"

compile_pass
dispatcher_probe "pretooluse-dispatcher Edit" "pretooluse-dispatcher.py" \
    "$(make_event PreToolUse Edit file_path "$README_PATH" old_string "" new_string "x")"
dispatcher_probe "pretooluse-dispatcher Bash" "pretooluse-dispatcher.py" \
    "$(make_event PreToolUse Bash command "ls")"
dispatcher_probe "posttooluse-dispatcher Bash" "posttooluse-dispatcher.py" \
    "$(make_event PostToolUse Bash command "ls")"
dispatcher_probe "posttooluse-dispatcher Edit" "posttooluse-dispatcher.py" \
    "$(make_event PostToolUse Edit file_path "$README_PATH" old_string "" new_string "x")"
commit_probe
session_start_probe
finish
