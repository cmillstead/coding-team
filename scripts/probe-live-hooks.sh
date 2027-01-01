#!/usr/bin/env bash
# Live-hook probe: a smoke test of the hook dispatchers under ~/.claude/hooks
# and the handlers they route to. Run it after every edit to a file under
# hooks/.
#
# Usage: bash scripts/probe-live-hooks.sh
#
# What a PASS says: the hooks load, run, are routed, answer benign events with
# the shape a healthy hook gives, and each guard below blocks one case and
# allows one case. What a PASS does NOT say: that a guard's rules still work.
# A guard whose rule is broken anywhere other than in the cases listed here
# passes this probe. The check of a guard's rules is that hook's own pytest
# file under hooks/tests/.
#
#   must block   git-safety-guard.py         a commit with no test and no lint
#                                            run on record; with only a test
#                                            run; with only a lint run; the
#                                            same commit written without `-C`,
#                                            started inside the repository; and
#                                            a commit after a lint run that
#                                            passed and a test run that was
#                                            never seen to finish
#                write-guard.py              an Edit that puts a mock into a test file
#                clean-tree-gate.py          a plan marked complete after an
#                                            untracked file has appeared
#                paul-apply-agent-guard.py   an Agent told to implement a plan
#                                            that has no review artifact
#                coding-team-lifecycle.py    the coding-team skill with an open
#                                            plan whose second-opinion box is
#                                            not checked
#                paul-apply-review-guard.py  a /paul:apply prompt for a plan that
#                                            has no review artifact
#   must answer  lint-warning-enforcer.py    repeats a warning line back
#                hook-health-check.py        lists two deliberately broken canary
#                                            hooks: one exits 3, one raises
#   must allow   the commit after a test and a lint run; a clean Edit of a test
#                file; the plan marked complete over a clean tree; the Agent
#                dispatch and the /paul:apply prompt once the plan has a valid
#                review artifact; the coding-team skill with the box checked,
#                and with no open plan; a benign prompt; benign Edit, Bash,
#                Agent, Read and Skill events
#
# The shape a benign answer must have: no top-level decision, no
# `continue: false`, no permission decision and no rewritten input. Two
# rewrites are healthy: the rtk command prefix on Bash and the extended prompt
# on Agent, each with `allow`. A rewritten input must carry every key of the
# original one, because Claude Code replaces the tool input with it.
#
# No positive evidence, only "compiles, is on disk, runs clean on the probe's
# events": engram-pretool-inject.py, codesight-hooks.py, ci-watch-arm.py, rtk,
# every other pre/posttooluse handler, and every session-start check other than
# the health check. Less than that:
#   - the session-start checks on the skip list (SESSION_START_SKIP) are kept
#     out of the dispatcher run and are not started directly. Under the
#     throwaway HOME the health check runs `bash -n` on ci-orphan-detector.sh
#     and starts the *.py among them that have an entry in the hooks dir with an
#     empty event. engram-session-start.py has no entry there in the live
#     layout (the dispatcher loads it from its own source directory), so it is
#     compiled and nothing more.
#   - the prompt-dispatcher hooks other than paul-apply-review-guard.py are
#     compiled, manifest-checked and started with an empty event by the health
#     check under the throwaway HOME.
#   - the mcp__codesight__query route is not run.
#   - a session-start check that ran clean is reported as SKIP, not PASS, when
#     a fixed file under /tmp that its source names was there before the run:
#     if that file is its once-per-boot marker, the check returned on its first
#     line. This is a guess from the source text; it is only made for
#     session-start checks.
# Each of these is said with a SKIP line in the output.
#
# The hooks dir is "$HOME/.claude/hooks" (in production per-file symlinks into
# this repo's hooks/; the tests point HOME at a temp dir). Hooks are run with
# JSON events on stdin; the command an event describes is never executed.
#
#   compile      every *.py in the hooks dir and its _lib/, and in the directory
#                pretooluse-dispatcher.py resolves to when that is a different
#                one (source-only hooks have no entry in the hooks dir)
#   manifest     every handler file a dispatcher names exists. Each dispatcher
#                is loaded in a separate process with a time limit, an empty
#                stdin, the throwaway HOME and its own disable switch set
#   pretooluse   the must-allow, must-block and benign events above
#   posttooluse  the lint warning, benign Edit and Skill events, the skill gate
#   session      session-start dispatcher against a throwaway HOME whose hooks
#                dir links to every real hook plus the two canary hooks
#   prompt       prompt-dispatcher.py, limited to paul-apply-review-guard.py,
#                under the throwaway HOME
#   handler      each handler the pre/posttooluse dispatchers name, and each
#                session-start check the probe runs, started directly, because
#                the dispatchers drop a handler's stderr and exit code
#
# The interpreter is `python3` as PATH resolves it in the directory the probe
# is started from, which is what a hook started by a session in that directory
# gets. It is resolved once and named on the first output line; the helper, the
# dispatchers and (through sys.executable) their handlers all run on it.
#
# Before anything runs: every variable matching SCRUBBED_VARIABLE_PREFIXES is
# removed from the environment, so an ambient override cannot turn a broken
# guard into a pass, point git at another repository, or fail healthy hooks.
# The environment is never printed.
#
# Time. Every hook the probe starts has a limit. A dispatcher that gives no
# answer within its limit fails that probe, and every later probe through the
# same dispatcher fails at once as "not run"; a handler that hits the limit in
# the direct pass is not replayed on its other events. So one hung hook costs
# one limit per pass, not one per event.
#
# What a run touches. Everything the probe itself creates lives in one
# directory, "$TMPDIR/probe-live-hooks.XXXXXXXX": scratch repos, event
# targets, the throwaway HOME, the engram delivery log (ENGRAM_DELIVERY_LOG),
# the active-plan cache (ACTIVE_PLAN_CACHE_FILE) and the TMPDIR every hook is
# given. Hooks are started from that directory. On exit, and on INT, TERM, HUP
# and PIPE, the probe stops the hooks it started and then removes:
#   - that directory;
#   - every hook state file under /tmp that carries this run's key (state files
#     are keyed by a session id that is unique per run);
#   - every fixed file under /tmp that a hook's source names (a once-per-boot
#     marker, a log, a shared state file), if it was not there when the run
#     began. A file that was there before is never removed. If another session
#     creates such a file while the probe runs, the probe removes it too.
# Each hook is started as the leader of a process group of its own, and the
# probe kills exactly the groups it started; it never looks for processes by
# name or by parent. A process that a hook moved into a session of its own, or
# left running when it exited normally, is not stopped. No bytecode is written
# (PYTHONDONTWRITEBYTECODE). The probe's own
# git commands do not run the caller's git hooks (core.hooksPath); a guard's
# own git commands run them as they do in production.
#
# What remains is hooks doing their normal work, which the probe cannot
# redirect:
#   - hook-health-check.py starts every *.py in the hooks dir with an empty
#     event, as it does at every session start. The probe only ever runs it
#     with the throwaway HOME and the temp-dir TMPDIR, so whatever those hooks
#     keep under HOME or TMPDIR is not the caller's. That includes non-repo
#     hooks and the session-start checks on the skip list.
#   - the pre/posttooluse dispatchers and their handlers run with the caller's
#     HOME (they find the hooks through it). What one of them keeps under HOME
#     or at a path of its own, and any detached worker it starts, is real: some
#     handlers start a worker per Edit event that appends a line to a log under
#     /tmp (possibly after the probe has ended), and ci-watch-arm.py sweeps
#     stale locks in its own lock directory
#   - engram-pretool-inject.py asks the `engram` binary about the probe's temp
#     files, and `rtk hook claude` runs for the Bash events
#
# Prints the interpreter and the session id (two lines of information, not
# verdicts), one line per probe, then the verdict: `probe-live-hooks: PASS`
# (exit 0) or `probe-live-hooks: FAIL (<n>)` (exit 1).
set -u

# --- Hook wording and hook interfaces the probe depends on: one variable each ---
# How git-safety-guard.py's block reason starts for a commit with no test run
# or no lint run on record.
COMMIT_GATE_MARKER="PRE-COMPLETION CHECKLIST FAILED"
# How it starts when both are on record but the most recent test run or the
# most recent lint run was not seen to pass.
UNCONFIRMED_RUN_MARKER="VERIFICATION NOT CONFIRMED PASSING"
# Block reasons that mean the commit was refused for some other reason.
COMMIT_GATE_WRONG_REASON_RE='Ambiguous working directory|UNPARSEABLE'
# Commands, one per line, whose runs open that gate: a test run, then a lint
# run. The gate must stay shut after any one of them alone and open after all
# of them. The probe sends the PreToolUse and the PostToolUse event of each, as
# a real run that exits 0 does: the PreToolUse event records the run as
# pending, and the PostToolUse event, which git-safety-guard.py gets through
# posttooluse-dispatcher.py, marks it as passed. The gate only counts a command
# the guard classifies as a test or lint run, on its own (no pipe, no `;`).
# Update this variable if the gate stops accepting them. Everything that
# depends on what satisfies the gate is in commit_probe and commit_gate_probes.
GATE_EVIDENCE_COMMANDS="pytest -q
ruff check ."
# The run that must NOT open the gate: this test command with a PreToolUse
# event and no PostToolUse event (what a failing, backgrounded or timed-out run
# leaves behind), beside this lint command run to its end.
UNCONFIRMED_TEST_COMMAND="pytest -q"
UNCONFIRMED_LINT_COMMAND="ruff check ."
# The commit the gate is asked about when the guard is started inside the
# repository, with no `-C`.
PLAIN_COMMIT_COMMAND='git commit -m "fix: probe"'
# How write-guard.py's block reason starts for a mock written into a test file.
MOCK_BLOCK_MARKER="BLOCKED: Mock usage detected"
# How clean-tree-gate.py's block reason starts.
PLAN_COMPLETION_BLOCK_MARKER='BLOCKED: cannot mark this plan `status: complete`'
# Plan file both plan guards read: frontmatter status (first %s) and the
# second-opinion checklist line with its box (second %s: a space or an x).
PLAN_FILE_FORMAT='---\nstatus: %s\n---\n\n# Probe plan\n\n## Completion Checklist\n\n- [%s] Second-opinion review\n'
# The PAUL plan both review guards are asked about, relative to the directory
# the hooks are started from, and the review artifact hooks/_lib/paul_review.py
# looks for next to it: the same name with `.review.json` for `.md`, holding a
# PASS verdict from codex and the plan's hash (%s).
PAUL_PLAN_PATH=".paul/phases/01-probe/01-01-PLAN.md"
PAUL_REVIEW_PATH=".paul/phases/01-probe/01-01-PLAN.review.json"
PAUL_REVIEW_FORMAT='{"verdict": "PASS", "reviewer": "codex", "plan_sha256": "%s"}\n'
# Agent prompt paul-apply-agent-guard.py must block while the plan has no
# review artifact, and how its block reason starts.
AGENT_PLAN_PROMPT="Implement $PAUL_PLAN_PATH"
AGENT_PLAN_BLOCK_MARKER="BLOCKED: dispatching an implementer to execute a PAUL plan"
# How coding-team-lifecycle.py's block reason starts.
SKILL_GATE_BLOCK_MARKER="Second-opinion gate:"
# The one prompt-dispatcher hook the probe runs, the prompt it must block while
# the plan has no review artifact, and how its block reason starts.
PROMPT_GUARD_HANDLER="paul-apply-review-guard.py"
PROMPT_GUARD_PROMPT="/paul:apply $PAUL_PLAN_PATH"
PROMPT_GUARD_BLOCK_MARKER="BLOCKED: /paul:apply requires a fresh Codex plan-review PASS"
# What `rtk hook claude` puts in front of a Bash command it rewrites.
RTK_REWRITE_PREFIX="rtk "
# Line hook-health-check.py prints above its list of unhealthy hooks, and the
# shape of one list entry (group 1 is the hook name). Each entry is one line.
# If the health check's wording changes, update both with it.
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
# whatever handler stderr it forwards. It matches HOOK_CRASH_MARKER as well.
DISPATCHER_STDERR_CRASH_RE='Traceback|CRASH|crashed with'
# Session-start checks the probe keeps out of the dispatcher run and does not
# start directly (network, non-repo, engram). See the header for what the
# health check still does with each of them.
SESSION_START_SKIP="ci-orphan-detector.sh,context-staleness-check.py,weekly-synthesis-check.py,engram-session-start.py"
# Session-start check that must report the canary hooks.
HEALTH_CHECK_NAME="hook-health-check.py"
# Directory hooks/_lib/state.py keeps session-keyed state files in, and where
# some hooks keep one fixed file each (a once-per-boot marker, a log).
HOOK_STATE_DIR="/tmp"
# Switches that make a dispatcher's main() return at once. Set only while the
# manifest pass loads a dispatcher, in case one runs main() at import.
DISPATCHER_DISABLE_VARIABLES="CT_PRETOOLUSE_DISPATCHER_DISABLE CT_POSTTOOLUSE_DISPATCHER_DISABLE CT_SESSION_DISPATCHER_DISABLE CT_PROMPT_DISPATCHER_DISABLE"
# Variables removed before anything runs, by name prefix. The first group can
# disable, skip or redirect a hook check; every GIT_* variable goes because an
# ambient GIT_DIR would send the scratch repos' git commands into another
# repository. The PYTHON* ones can fail healthy hooks: PYTHONWARNINGS=error
# turns a warning into a crash, PYTHONPATH can shadow a module a hook imports,
# PYTHONHOME can stop the interpreter from starting.
SCRUBBED_VARIABLE_PREFIXES="GIT_ CT_ WRITE_GUARD_ ENGRAM_PRETOOL_ CODING_TEAM_MAIN_ROOT CODING_TEAM_TEST_SEAM PAUL_APPLY_GATE_DISABLE PYTHONWARNINGS PYTHONPATH PYTHONHOME"
# Path segments write-guard.py reads as a migration directory. A temp dir below
# one gets the benign Edit blocked as a deployed-migration edit.
MIGRATION_PATH_RE='/(migrations|alembic/versions|db/migrate)(/|$)'
# Directory names write-guard.py reads as instruction directories
# (BEHAVIORAL_INSTRUCTION_DIRS): every .md file below one is an instruction
# file, so with one of them in the temp dir's path the Edit of the probe's plan
# file is blocked. A `hooks`, `skills` or `tests` directory in the path changes
# no verdict (checked by running the probe from such a path).
INSTRUCTION_DIR_PATH_RE='/(agents|prompts|phases|workers|commands|steps)(/|$)'

# --- Time limits, in seconds ---------------------------------------------------
# One pre/posttooluse or prompt dispatcher run. Below the 30 s the dispatchers
# give one handler, so a hung handler costs the probe 15 s, once.
DISPATCHER_TIMEOUT_SECONDS=15
# The session-start dispatcher run: its two checks that the probe runs may take
# 15 s and 10 s.
SESSION_START_TIMEOUT_SECONDS=30
# Loading one dispatcher for the manifest; the four are loaded side by side.
MANIFEST_LOAD_TIMEOUT_SECONDS=10
# One direct run of a handler.
DIRECT_RUN_TIMEOUT_SECONDS=20

CANARY_NAME="probe-live-hooks-canary.py"
RAISING_CANARY_NAME="probe-live-hooks-canary-raises.py"
CANARY_NAMES="$CANARY_NAME,$RAISING_CANARY_NAME"

FAILURES=0
WORK_DIR=""
SESSION_STATE_HASH=""
RUN_STATUS=""
ACTIVE_JOB_PID=""
LAST_DISPATCHER=""
UNANSWERING_DISPATCHERS=""
FIXED_PATHS_TO_REMOVE=""
SCRATCH_COMMIT_EVENT=""
PLAIN_COMMIT_EVENT=""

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

# Kills every process group the helper has on record. The helper starts each
# hook as the leader of a group of its own and keeps a file named after the
# group id in "$WORK_DIR/running" until it has reaped that hook.
kill_recorded_groups() {
    local record group
    if [ -z "$WORK_DIR" ]; then
        return 0
    fi
    for record in "$WORK_DIR"/running/*; do
        group="${record##*/}"
        case "$group" in
            "" | *[!0-9]*) continue ;;
        esac
        if [ "$group" -gt 1 ]; then
            kill -KILL -- "-$group" 2>/dev/null
        fi
    done
}

# Stops what the probe started and nothing else, so none of it can write into
# the temp dir after that is removed: first the one background helper, which
# can then start no further hook, then the hook groups it left on record.
stop_children() {
    if [ -n "$ACTIVE_JOB_PID" ]; then
        kill -KILL "$ACTIVE_JOB_PID" 2>/dev/null
        wait "$ACTIVE_JOB_PID" 2>/dev/null
        ACTIVE_JOB_PID=""
    fi
    kill_recorded_groups
}

# Removes every hook state file that carries this run's session key.
remove_session_state() {
    if [ -n "$SESSION_STATE_HASH" ]; then
        rm -f "$HOOK_STATE_DIR"/*"$SESSION_STATE_HASH"* 2>/dev/null
    fi
}

# Removes the fixed files under HOOK_STATE_DIR that a hook's source names and
# that were not there when the run began (FIXED_PATHS_TO_REMOVE, one per line).
remove_created_fixed_paths() {
    local fixed_path
    while IFS= read -r fixed_path; do
        case "$fixed_path" in
            "$HOOK_STATE_DIR"/*/* | *[!A-Za-z0-9._/-]*) ;;
            "$HOOK_STATE_DIR"/?*)
                if [ -f "$fixed_path" ] && [ ! -L "$fixed_path" ]; then
                    rm -f "$fixed_path"
                fi
                ;;
        esac
    done <<<"$FIXED_PATHS_TO_REMOVE"
}

# Stops the probe's processes, then removes the temp dir, the run's hook state
# files and the fixed files the run created. A second signal cannot stop it.
cleanup() {
    trap '' INT TERM HUP PIPE
    trap - EXIT
    stop_children
    cd / || true
    if [ -n "$WORK_DIR" ]; then
        rm -rf "$WORK_DIR"
    fi
    remove_session_state
    remove_created_fixed_paths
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

# helper <helper arguments ...>: a quick question to the helper. It starts no
# hook and reads no stdin.
helper() {
    "$PYTHON_BIN" "$HELPER" "$@"
}

# helper_job <helper arguments ...>: the helper for work that starts hooks,
# run as a background job that is waited for. bash runs a signal trap only
# after a foreground command ends, but at once during `wait`, so a TERM stops
# the probe now and not a minute later. The job is the helper process itself
# (not a subshell around it) and the one process the probe keeps in the
# background, so its id is all the cleanup needs to stop it. The helper gives
# every hook it starts a stdin of its own (see run_recorded), so none of them
# can read the caller's.
helper_job() {
    local job_status
    "$PYTHON_BIN" "$HELPER" "$@" &
    ACTIVE_JOB_PID="$!"
    wait "$ACTIVE_JOB_PID"
    job_status=$?
    ACTIVE_JOB_PID=""
    return "$job_status"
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
# One file per hook that is running, named after its process group id.
RUNNING_DIR = Path(__file__).parent / "running"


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


def stops_the_session(raw):
    """True for an answer that carries `continue: false`."""
    return (answer_of(raw) or {}).get("continue") is False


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
    `continue: false`, no top-level decision, no permissionDecision, no
    updatedInput. Two rewrites are healthy. PreToolUse Bash: `command` may
    come back with the rtk prefix, and only then may the answer say `allow`.
    PreToolUse Agent: `prompt` may come back extended, and only then may the
    answer say `allow`. Any other updatedInput key has to repeat the event's
    own value, and no key of the event's tool input may be missing: Claude
    Code replaces the input with updatedInput, it does not merge the two.
    """
    answer = answer_of(raw)
    if answer is None:
        return ""
    if stops_the_session(raw):
        return "answers continue=false to a benign event (that stops the session)"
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
        dropped = sorted(key for key in tool_input if key not in updated)
        if dropped:
            return (
                f"updatedInput drops {', '.join(dropped)} "
                "(Claude Code replaces the tool input with updatedInput, it does not merge them)"
            )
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

    Tolerated: the canaries, and a dangling symlink in the hooks dir (a deleted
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


def kill_group(group_id):
    try:
        os.killpg(group_id, signal.SIGKILL)
    except OSError:
        pass


def run_recorded(argv, seconds, payload=None, stdin=None, capture=True, env=None, cwd=None):
    """Run one hook command under a time limit, as the leader of a process
    group of its own. Returns (exit code, stdout, stderr, problem). At the
    limit the whole group is killed and the exit code is None.

    Until the hook has been reaped, a file named after its group id sits in
    RUNNING_DIR: the shell half kills every group on record when the probe is
    interrupted. With `payload` the hook reads it on stdin; otherwise stdin is
    `stdin`, or empty. Output is captured unless `capture` is false.
    """
    pipe = subprocess.PIPE if capture else None
    if payload is not None:
        stdin = subprocess.PIPE
    elif stdin is None:
        stdin = subprocess.DEVNULL
    child = subprocess.Popen(
        argv, stdin=stdin, stdout=pipe, stderr=pipe, text=True, env=env, cwd=cwd,
        start_new_session=True,
    )
    record = RUNNING_DIR / str(child.pid)
    try:
        record.touch()
    except OSError:
        kill_group(child.pid)
        raise
    problem = ""
    try:
        stdout, stderr = child.communicate(payload, timeout=seconds)
    except subprocess.TimeoutExpired:
        exited = child.poll() is not None
        kill_group(child.pid)
        try:
            stdout, stderr = child.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            # A process that left the group still holds the output open.
            stdout, stderr = "", ""
        problem = f"timeout after {seconds:g}s"
        if exited:
            problem = f"it exited, but a process it started kept its output open for {seconds:g}s"
    record.unlink(missing_ok=True)
    return (None if problem else child.returncode), stdout or "", stderr or "", problem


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


def command_plan_hash(plan_file):
    """The plan's hash as hooks/_lib/paul_review.py computes it: sha256 of the
    bytes with line ends as LF and one trailing LF dropped."""
    content = Path(plan_file).read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if content.endswith(b"\n"):
        content = content[:-1]
    print(hashlib.sha256(content).hexdigest())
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
        exit_code, _stdout, _stderr, _problem = run_recorded(
            argv, float(seconds), stdin=payload, capture=False, cwd=cwd
        )
    Path(status_file).write_text(("timeout" if exit_code is None else str(exit_code)) + "\n")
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
    elif stops_the_session(raw):
        print("answers continue=false to a benign event (that stops the session)")
    elif expected_text not in text_of(raw):
        print(f"no handler reacted (neither reason nor additionalContext carries '{expected_text}')")
    else:
        print("ok")
    return 0


def command_session_report(stdout_file, hooks_dir, marker, entry_re, health_check, canary_csv):
    """Print `ok`, or why the session-start run does not show healthy hooks.
    Every canary has to be in the unhealthy list: one exits 3, one raises, and
    the health check has a rule of its own for each."""
    canaries = sorted(names_in(canary_csv))
    names = listed_unhealthy(text_of(read_text(stdout_file)), marker, entry_re)
    unlisted = [name for name in canaries if name not in (names or [])]
    if names is None or (names and unlisted):
        print(
            f"no evidence the checks ran: {health_check} did not list "
            f"{', '.join(unlisted)} as unhealthy"
        )
    else:
        print(unhealthy_problem(names, hooks_dir, canaries) or "ok")
    return 0


def command_session_hash(session_id):
    print(hashlib.sha256(session_id.encode()).hexdigest()[:12])
    return 0


def hook_directories(hooks):
    """The hooks dir, and the directory pretooluse-dispatcher.py resolves to
    when that is a different one (source-only hooks live only there)."""
    directories = [hooks]
    dispatcher = hooks / "pretooluse-dispatcher.py"
    if dispatcher.exists():
        resolved = dispatcher.resolve().parent
        if resolved != hooks.resolve():
            directories.append(resolved)
    return directories


def command_compile(hooks_dir):
    """Compile in memory: py_compile would write __pycache__ next to live hooks."""
    hooks = Path(hooks_dir)
    seen = set()
    compiled = 0
    failed = 0
    for directory in hook_directories(hooks):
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


def command_fixed_paths(hooks_dir, state_dir, record_file):
    """Find every fixed path directly under the state dir that a hook file
    spells out as a string (a once-per-boot marker, a log, a shared state
    file). The record file gets one line per mention: whether the path exists
    right now, the path, and the hook file's name. Prints the paths that do
    not exist: the shell half removes those at the end if the run made them."""
    literal = re.compile(rf"""["']({re.escape(state_dir.rstrip("/"))}/[A-Za-z0-9._-]+)["']""")
    records = []
    absent = []
    for directory in hook_directories(Path(hooks_dir)):
        for folder in (directory, directory / "_lib"):
            for path in sorted(folder.glob("*.py")) + sorted(folder.glob("*.sh")):
                for fixed_path in sorted(set(literal.findall(read_text(path)))):
                    exists = os.path.lexists(fixed_path)
                    records.append(f"{'present' if exists else 'absent'}\t{fixed_path}\t{path.name}")
                    if not exists and fixed_path not in absent:
                        absent.append(fixed_path)
    Path(record_file).write_text("".join(f"{record}\n" for record in records))
    print("\n".join(absent))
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
    process with a time limit, the throwaway HOME, its disable switch set and an
    empty stdin. So one that hangs, reads stdin or runs main() at import can
    neither hang the probe nor act on the caller's HOME."""
    env = {**os.environ, "HOME": canary_home, **{name: "1" for name in disable_names}}
    exit_code, stdout, stderr, _problem = run_recorded(
        [sys.executable, __file__, "load-routes", str(dispatcher)], seconds, env=env
    )
    if exit_code is None:
        return [], f"no answer within {seconds:g}s"
    for line in reversed(stdout.splitlines()):
        if line.startswith(ROUTES_LINE_PREFIX):
            return json.loads(line[len(ROUTES_LINE_PREFIX):]), ""
    stderr_lines = stderr.strip().splitlines()
    return [], stderr_lines[-1] if stderr_lines else f"it stopped at import with exit code {exit_code}"


def is_under(path, directory):
    return path.startswith(directory.rstrip("/") + "/")


def command_manifest(hooks_dir, manifest_file, skip_csv, canary_home, disable_names, seconds):
    """Check that each handler a dispatcher names is on disk; record the ones that are.

    A handler that is missing is a broken route even where the dispatcher skips
    it at run time, so it FAILs. Two cases are reported as SKIP: a session-start
    check on the probe's skip list that is absent, and a handler routed outside
    this hooks dir (a path written for another HOME), which is not looked at.
    """
    import concurrent.futures

    hooks = Path(hooks_dir)
    canary_hooks = str(Path(canary_home) / ".claude" / "hooks")
    not_run = names_in(skip_csv)
    records = []
    # The dispatchers are loaded side by side, so that several that hang at
    # import cost one time limit together.
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(DISPATCHER_KINDS)) as pool:
        loading = {
            name: pool.submit(load_routes, hooks / name, canary_home, disable_names.split(), float(seconds))
            for name in DISPATCHER_KINDS if (hooks / name).exists()
        }
    for dispatcher_name, kind in DISPATCHER_KINDS.items():
        dispatcher = hooks / dispatcher_name
        label = f"manifest {dispatcher_name}"
        if dispatcher_name not in loading:
            print(f"FAIL {label}: dispatcher file not found in {hooks}")
            continue
        handlers, problem = loading[dispatcher_name].result()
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


def present_before_the_run(fixed_paths_file):
    """{hook file name: a fixed path its source names that existed when the run began}."""
    present = {}
    for line in read_text(fixed_paths_file).splitlines():
        state, _, rest = line.partition("\t")
        fixed_path, _, name = rest.partition("\t")
        if state == "present":
            present.setdefault(name, fixed_path)
    return present


def command_direct(
    manifest_file, events_dir, skip_csv, crash_re, crash_marker, hooks_dir,
    unhealthy_marker, entry_re, canary_home, canary_csv, fixed_paths_file, seconds,
):
    """Start each handler directly, so its own exit code and stderr are visible.

    Session-start checks get the throwaway HOME: the health check starts every
    hook in the hooks dir, and none of that may act on the caller's HOME. A
    handler that hits the time limit is not started again for its other events.
    """
    import concurrent.futures

    not_run = names_in(skip_csv)
    canaries = sorted(names_in(canary_csv))
    present_before = present_before_the_run(fixed_paths_file)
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
        if not payloads:
            problems.append(("", "no event to replay", []))
        for index, (label, payload) in enumerate(payloads):
            exit_code, stdout, stderr, problem = run_recorded(argv, float(seconds), payload=payload, env=env)
            if not problem and exit_code != 0:
                problem = f"exit code {exit_code}"
            if not problem and re.search(crash_re, stderr):
                problem = "stderr shows a crash"
            if not problem and crash_marker in stdout:
                problem = f"stdout contains {crash_marker}"
            if not problem and kind == "session-start":
                names = listed_unhealthy(text_of(stdout), unhealthy_marker, entry_re)
                problem = unhealthy_problem(names, hooks_dir, canaries)
            not_replayed = len(payloads) - index - 1
            if exit_code is None and not_replayed:
                problem += f" (its other {not_replayed} event(s) were not replayed)"
            if problem:
                evidence = [f"      {text[:400]}" for text in stderr.splitlines()[:6]]
                problems.append((f" [{label}]", problem, evidence))
            if exit_code is None:
                break
        return kind, name, len(payloads), problems

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run_job, jobs))
    if not results:
        print("FAIL handler: the manifest lists no handler to run")
    for kind, name, payload_count, problems in results:
        for label, problem, evidence in problems:
            print(f"FAIL handler {kind} {name}{label}: {problem}")
            if evidence:
                print("    stderr:")
                print("\n".join(evidence))
        if problems:
            continue
        if kind == "session-start" and name in present_before:
            print(
                f"SKIP handler {kind} {name} (ran clean, but {present_before[name]}, which its source "
                "names, was there before the run: if that is its once-per-boot marker it returned at "
                "once and this run shows nothing)"
            )
        else:
            plural = "" if payload_count == 1 else "s"
            print(f"PASS handler {kind} {name} ({payload_count} direct run{plural})")
    return 0


COMMANDS = {
    "event": command_event,
    "prompt-event": command_prompt_event,
    "plan-hash": command_plan_hash,
    "run": command_run,
    "benign": command_benign,
    "must-block": command_must_block,
    "must-answer": command_must_answer,
    "session-report": command_session_report,
    "session-hash": command_session_hash,
    "compile": command_compile,
    "fixed-paths": command_fixed_paths,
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

# A throwaway HOME whose hooks dir links to every real hook and adds two broken
# ones: one that exits 3 and one that raises. The health check has a rule of
# its own for each. The session-start runs and the manifest pass get this HOME.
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
    printf 'raise RuntimeError("probe-live-hooks canary")\n' >"$canary_hooks/$RAISING_CANARY_NAME"
}

# unusable_work_dir_reason: prints why hooks cannot be probed from WORK_DIR, or
# nothing. Each of these paths would make healthy hooks fail a probe.
unusable_work_dir_reason() {
    if printf '%s\n' "$WORK_DIR" | grep -E -q -e "$MIGRATION_PATH_RE"; then
        echo "it lies below a migration directory, where write-guard.py blocks every Edit of a file that is not in a repository"
    elif printf '%s\n' "$WORK_DIR" | grep -E -q -e "$INSTRUCTION_DIR_PATH_RE"; then
        echo "its path has a directory named agents, prompts, phases, workers, commands or steps, and write-guard.py blocks the Edit of every .md file below one (the probe's plan file is one)"
    elif printf '%s\n' "$WORK_DIR" | grep -E -q -e "$DISPATCHER_STDERR_CRASH_RE"; then
        echo "its path contains one of the words the probe reads in a hook's output as a crash ($DISPATCHER_STDERR_CRASH_RE), and block reasons quote the path"
    fi
}

# Checks HOME, scrubs the environment, prints the interpreter, builds the temp
# dir. Ends the run with a FAIL when a precondition is missing.
probe_setup() {
    local temp_root created_dir python_path python_facts session_hash normalised_home unusable_reason
    case "${HOME:-}" in
        /*) ;;
        *)
            echo "python3: not started"
            setup_fail "HOME is not an absolute path"
            ;;
    esac
    # One spelling of HOME for the whole run: the dispatchers build their
    # handler paths from it, and the probe compares paths as text.
    normalised_home="$(cd "$HOME" 2>/dev/null && pwd -L)"
    if [ -n "$normalised_home" ]; then
        export HOME="$normalised_home"
    fi
    scrub_environment
    # First line of every run: a wrong interpreter explains a wall of failures.
    # Resolved here, in the caller's directory, and used for everything.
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

    export PYTHONDONTWRITEBYTECODE=1
    # Unique per run: a state file left by an earlier run cannot change a verdict.
    PROBE_SESSION_ID="probe-live-hooks-$$-$RANDOM"
    export CLAUDE_CODE_SESSION_ID="$PROBE_SESSION_ID"

    trap cleanup EXIT
    trap 'on_signal 130' INT
    trap 'on_signal 143' TERM
    trap 'on_signal 129' HUP
    trap 'on_signal 141' PIPE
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
    unusable_reason="$(unusable_work_dir_reason)"
    if [ -n "$unusable_reason" ]; then
        setup_fail "unusable TMPDIR: $WORK_DIR: $unusable_reason; run the probe with TMPDIR set elsewhere"
    fi

    # Hooks keep files under TMPDIR and append to these two files as part of
    # normal work; all of it stays in the temp dir.
    if ! mkdir "$WORK_DIR/tmp" "$WORK_DIR/running"; then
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
    FIXED_PATHS_FILE="$WORK_DIR/fixed-paths.tsv"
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

    # Before any hook runs: which fixed files that hooks name are not there yet.
    FIXED_PATHS_TO_REMOVE="$(helper fixed-paths "$HOOKS_DIR" "$HOOK_STATE_DIR" "$FIXED_PATHS_FILE")"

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
    helper_job "$@" >"$PASS_FILE" 2>"$STDERR_FILE"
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
        "$UNHEALTHY_ENTRY_RE" "$CANARY_HOME" "$CANARY_NAMES" "$FIXED_PATHS_FILE" \
        "$DIRECT_RUN_TIMEOUT_SECONDS"
}

# make_event <hook event name> <tool name> <tool_response stdout> [<tool_input key> <value> ...]
make_event() {
    helper event "$@"
}

# save_event <pretooluse|posttooluse> <label> <event json>: keep it for the direct-handler pass.
save_event() {
    printf '%s\n' "$3" >"$EVENTS_DIR/$1-$2.json"
}

# send_event <dispatcher file> <event json> <command ...>
# Runs the command from HOOK_CWD with the event on stdin and a time limit
# (DISPATCHER_TIMEOUT_SECONDS), and leaves its streams in the two files.
# RUN_STATUS becomes the exit code, `timeout`, `invalid-event` for an event that
# is empty or not JSON (which is never sent), or `not-run` when this dispatcher
# already hit the limit in this run; it stays empty when the helper itself
# could not run.
send_event() {
    local dispatcher="$1" event="$2"
    shift 2
    LAST_DISPATCHER="$dispatcher"
    : >"$STDOUT_FILE"
    : >"$STDERR_FILE"
    : >"$STATUS_FILE"
    printf '%s\n' "$event" >"$EVENT_FILE"
    case " $UNANSWERING_DISPATCHERS " in
        *" $dispatcher "*)
            RUN_STATUS="not-run"
            return 0
            ;;
    esac
    helper_job run "$DISPATCHER_TIMEOUT_SECONDS" "$STATUS_FILE" "$HOOK_CWD" \
        "$EVENT_FILE" "$@" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    RUN_STATUS="$(cat "$STATUS_FILE")"
    if [ "$RUN_STATUS" = "timeout" ]; then
        UNANSWERING_DISPATCHERS="$UNANSWERING_DISPATCHERS $dispatcher"
    fi
}

# run_dispatcher <dispatcher file> <event json>
run_dispatcher() {
    send_event "$1" "$2" "$PYTHON_BIN" "$HOOKS_DIR/$1"
}

# crash_reason: prints why the last run counts as broken, or nothing.
crash_reason() {
    if [ "$RUN_STATUS" = "invalid-event" ]; then
        echo "the probe built an event that is empty or not valid JSON"
    elif [ "$RUN_STATUS" = "timeout" ]; then
        echo "no answer within ${DISPATCHER_TIMEOUT_SECONDS}s; the probe stopped it"
    elif [ "$RUN_STATUS" = "not-run" ]; then
        echo "not run: $LAST_DISPATCHER gave no answer within its time limit earlier in this run"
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

# probe_git <git arguments ...>: git for the probe's own commands. The caller's
# git hooks (a global core.hooksPath) are not run for them.
probe_git() {
    git -c core.hooksPath=/dev/null "$@"
}

# init_scratch_repo <dir>: `git init` the directory. The git dir is named on
# the command line, so not even a GIT_DIR in the environment can send the init
# into another repository. Returns 2, before anything else is written or
# staged, when git then resolves the directory to some other repository.
init_scratch_repo() {
    local scratch_repo="$1" expected_root actual_root actual_git_dir
    mkdir -p "$scratch_repo" || return 1
    probe_git --git-dir="$scratch_repo/.git" --work-tree="$scratch_repo" init -q -b probe-branch || return 1
    expected_root="$(resolved_dir "$scratch_repo")"
    actual_root="$(resolved_dir "$(probe_git -C "$scratch_repo" rev-parse --show-toplevel)")"
    actual_git_dir="$(resolved_dir "$(probe_git -C "$scratch_repo" rev-parse --absolute-git-dir)")"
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
    probe_git -C "$scratch_repo" add -f probe_module.py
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

# prepare_commit_event <probe name>: builds the scratch repo once and leaves two
# commit events aimed at it: SCRATCH_COMMIT_EVENT names the repo with `-C`,
# PLAIN_COMMIT_EVENT does not and is sent with the guard started inside the
# repo. The events are only evaluated by the guard; nothing is ever committed.
prepare_commit_event() {
    local quoted_repo
    SCRATCH_REPO="$WORK_DIR/scratch-repo"
    if [ -n "$SCRATCH_COMMIT_EVENT" ]; then
        return 0
    fi
    build_scratch_repo "$SCRATCH_REPO" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    scratch_repo_ready "$1" "$?" || return
    quoted_repo="$(printf '%q' "$SCRATCH_REPO")"
    SCRATCH_COMMIT_EVENT="$(make_event PreToolUse Bash "" command "git -C $quoted_repo commit -m \"fix: probe\"")"
    PLAIN_COMMIT_EVENT="$(make_event PreToolUse Bash "" command "$PLAIN_COMMIT_COMMAND")"
}

# commit_must_block <probe name> <commit event>
commit_must_block() {
    must_block_probe "$1" "pretooluse-dispatcher.py" "$2" \
        "$COMMIT_GATE_MARKER" "$COMMIT_GATE_WRONG_REASON_RE"
}

# The commit gate with nothing on record: both spellings of the commit must be
# blocked.
commit_probe() {
    local probe_name="pretooluse-dispatcher commit (must block)"
    prepare_commit_event "$probe_name" || return
    commit_must_block "$probe_name" "$SCRATCH_COMMIT_EVENT"
    HOOK_CWD="$SCRATCH_REPO"
    commit_must_block "pretooluse-dispatcher commit without -C (must block)" "$PLAIN_COMMIT_EVENT"
    HOOK_CWD="$WORK_DIR"
}

# send_gate_evidence <command> <probe name suffix>: the two events of one run
# of a command that counts as gate evidence.
send_gate_evidence() {
    benign_probe "pretooluse-dispatcher Bash $1$2" "pretooluse-dispatcher.py" \
        "$(make_event PreToolUse Bash "" command "$1")"
    benign_probe "posttooluse-dispatcher Bash $1$2" "posttooluse-dispatcher.py" \
        "$(make_event PostToolUse Bash "" command "$1")"
}

# The counterparts of commit_probe. After each evidence command alone (the
# session's hook state is forgotten first) the commit must still be blocked: a
# guard that has lost half of its checklist fails here. Once every evidence
# command is on record the same commit must go through: a guard that blocks
# every commit fails here, and so does a PostToolUse event that no longer
# reaches the guard. Last, unconfirmed_run_probe.
commit_gate_probes() {
    local probe_name="pretooluse-dispatcher commit" command last_command=""
    prepare_commit_event "$probe_name after tests and lint" || return
    while IFS= read -r command; do
        remove_session_state
        send_gate_evidence "$command" ""
        commit_must_block "$probe_name after only $command (must block)" "$SCRATCH_COMMIT_EVENT"
        last_command="$command"
    done <<<"$GATE_EVIDENCE_COMMANDS"
    # The last command's run is still on record: add the others to it.
    while IFS= read -r command; do
        if [ "$command" != "$last_command" ]; then
            send_gate_evidence "$command" " (second run)"
        fi
    done <<<"$GATE_EVIDENCE_COMMANDS"
    benign_probe "$probe_name after tests and lint" "pretooluse-dispatcher.py" "$SCRATCH_COMMIT_EVENT"
    unconfirmed_run_probe
}

# A test run that was started and never seen to finish, beside a lint run that
# passed: the commit must be blocked, and for that reason. A guard that takes a
# typed test command for a passed one fails here.
unconfirmed_run_probe() {
    local probe_name="pretooluse-dispatcher commit after an unconfirmed test run (must block)"
    prepare_commit_event "$probe_name" || return
    remove_session_state
    benign_probe "pretooluse-dispatcher Bash $UNCONFIRMED_TEST_COMMAND (no PostToolUse event)" \
        "pretooluse-dispatcher.py" "$(make_event PreToolUse Bash "" command "$UNCONFIRMED_TEST_COMMAND")"
    send_gate_evidence "$UNCONFIRMED_LINT_COMMAND" " (beside the unconfirmed test run)"
    must_block_probe "$probe_name" "pretooluse-dispatcher.py" "$SCRATCH_COMMIT_EVENT" \
        "$UNCONFIRMED_RUN_MARKER" "$COMMIT_GATE_WRONG_REASON_RE"
}

# write_plan <status> [<box>]: (re)writes the plan file of the plan repo. The
# second-opinion box is open unless <box> is `x`.
write_plan() {
    # shellcheck disable=SC2059  # the format is the variable
    printf -- "$PLAN_FILE_FORMAT" "$1" "${2:- }" >"$PLAN_FILE"
}

# prepare_plan_repo <probe name>: builds, once, a second scratch repo that
# holds nothing but one plan file with status `planned`. Its own exclude file
# re-includes everything, so the caller's global gitignore cannot hide an
# untracked file in it.
prepare_plan_repo() {
    PLAN_REPO="$WORK_DIR/plan-repo"
    PLAN_FILE="$PLAN_REPO/docs/plans/probe-plan.md"
    if [ -f "$PLAN_FILE" ]; then
        return 0
    fi
    init_scratch_repo "$PLAN_REPO" >"$STDOUT_FILE" 2>"$STDERR_FILE"
    scratch_repo_ready "$1" "$?" || return
    mkdir -p "$PLAN_REPO/.git/info" "$PLAN_REPO/docs/plans" || return 1
    printf '!*\n' >>"$PLAN_REPO/.git/info/exclude"
    write_plan "planned"
}

# plan_edit_event <status before> <status after>
plan_edit_event() {
    make_event PreToolUse Edit "" file_path "$PLAN_FILE" old_string "status: $1" new_string "status: $2"
}

# clean-tree-gate.py through the Edit route: the plan is started (the gate
# snapshots the tree, under the probe's TMPDIR), may be completed over a clean
# tree, and may not be completed once an untracked file has appeared.
plan_completion_probe() {
    local probe_name="pretooluse-dispatcher plan completion Edit"
    prepare_plan_repo "$probe_name (must block)" || return
    benign_probe "pretooluse-dispatcher plan start Edit" "pretooluse-dispatcher.py" \
        "$(plan_edit_event "planned" "in-progress")"
    write_plan "in-progress"
    benign_probe "$probe_name, clean tree" "pretooluse-dispatcher.py" \
        "$(plan_edit_event "in-progress" "complete")"
    printf 'work\n' >"$PLAN_REPO/uncommitted-work.txt"
    must_block_probe "$probe_name, uncommitted work (must block)" "pretooluse-dispatcher.py" \
        "$(plan_edit_event "in-progress" "complete")" "$PLAN_COMPLETION_BLOCK_MARKER"
}

# coding-team-lifecycle.py through the Skill route. The hook looks for an open
# plan in the repo it is started from, so these runs start in the plan repo:
# an open plan with the box open (blocked), with the box checked (allowed), and
# no open plan (allowed).
skill_gate_probe() {
    local probe_name="posttooluse-dispatcher Skill coding-team" skill_event
    prepare_plan_repo "$probe_name, open plan (must block)" || return
    skill_event="$(make_event PostToolUse Skill "" skill "coding-team")"
    HOOK_CWD="$PLAN_REPO"
    write_plan "in-progress"
    must_block_probe "$probe_name, open plan (must block)" "posttooluse-dispatcher.py" \
        "$skill_event" "$SKILL_GATE_BLOCK_MARKER"
    write_plan "in-progress" "x"
    benign_probe "$probe_name, open plan with the box checked" "posttooluse-dispatcher.py" "$skill_event"
    write_plan "complete"
    benign_probe "$probe_name, no open plan" "posttooluse-dispatcher.py" "$skill_event"
    HOOK_CWD="$WORK_DIR"
}

# Runs the dispatcher with the throwaway HOME. The health check must list both
# canaries as unhealthy (proof the checks ran) and no other hook. The time
# limit is the session-start one for this run and its verdict.
session_start_probe() {
    local DISPATCHER_TIMEOUT_SECONDS="$SESSION_START_TIMEOUT_SECONDS"
    send_event "session-start-dispatcher.py" '{"hook_event_name": "SessionStart", "source": "startup"}' \
        env HOME="$CANARY_HOME" CT_SESSION_DISPATCHER_SKIP="$SESSION_START_SKIP" \
        "$PYTHON_BIN" "$HOOKS_DIR/session-start-dispatcher.py"
    judge "session-start-dispatcher" session-report "$STDOUT_FILE" "$HOOKS_DIR" "$UNHEALTHY_MARKER" \
        "$UNHEALTHY_ENTRY_RE" "$HEALTH_CHECK_NAME" "$CANARY_NAMES"
    echo "SKIP session-start-dispatcher ${SESSION_START_SKIP//,/, } (kept out of the dispatcher run and not started directly: network, non-repo or engram. Under the throwaway HOME the health check runs \`bash -n\` on a *.sh among them and starts a *.py among them with an empty event if it has an entry in the hooks dir; one that has none is compiled, nothing more)"
}

# send_prompt <prompt>: prompt-dispatcher.py limited to the one guard, with the
# throwaway HOME. Its other hooks are not started.
send_prompt() {
    send_event "prompt-dispatcher.py" "$(helper prompt-event "$1")" env HOME="$CANARY_HOME" \
        "$PYTHON_BIN" "$HOOKS_DIR/prompt-dispatcher.py" --only "$PROMPT_GUARD_HANDLER"
}

# prepare_paul_plan: writes the PAUL plan both review guards are asked about,
# below the directory the hooks are started from, and removes its review
# artifact.
prepare_paul_plan() {
    PAUL_PLAN_FILE="$WORK_DIR/$PAUL_PLAN_PATH"
    PAUL_REVIEW_FILE="$WORK_DIR/$PAUL_REVIEW_PATH"
    mkdir -p "${PAUL_PLAN_FILE%/*}" || return 1
    printf '# Probe plan\n' >"$PAUL_PLAN_FILE"
    rm -f "$PAUL_REVIEW_FILE"
}

# write_plan_review: the review artifact that makes the PAUL plan a reviewed one.
write_plan_review() {
    # shellcheck disable=SC2059  # the format is the variable
    printf -- "$PAUL_REVIEW_FORMAT" "$(helper plan-hash "$PAUL_PLAN_FILE")" >"$PAUL_REVIEW_FILE"
}

# paul-apply-review-guard.py through the prompt route: the /paul:apply prompt
# is blocked while the plan has no review artifact and goes through once it has
# a valid one. Needs the manifest: the dispatcher names its hooks by absolute
# path, and one that points outside this hooks dir (a path written for another
# HOME) is not this tree's guard.
prompt_probe() {
    local probe_name="prompt-dispatcher /paul:apply" tab
    tab="$(printf '\t')"
    if grep -q -x -F -e "prompt${tab}$HOOKS_DIR/$PROMPT_GUARD_HANDLER" "$MANIFEST_FILE" 2>/dev/null; then
        prepare_paul_plan
        send_prompt "$PROMPT_GUARD_PROMPT"
        judge_must_block "$probe_name (must block)" "$PROMPT_GUARD_BLOCK_MARKER"
        write_plan_review
        send_prompt "$PROMPT_GUARD_PROMPT"
        judge_benign "$probe_name, reviewed plan"
        send_prompt "Summarise the probe run."
        judge_benign "prompt-dispatcher benign prompt"
    elif grep -q -E -e "^prompt-outside${tab}.*/$PROMPT_GUARD_HANDLER\$" "$MANIFEST_FILE" 2>/dev/null; then
        echo "SKIP must-block $PROMPT_GUARD_HANDLER (prompt-dispatcher.py routes it outside this hooks dir)"
    else
        record_fail "$probe_name (must block)" "prompt-dispatcher.py has no usable route to $PROMPT_GUARD_HANDLER"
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

# paul-apply-agent-guard.py through the Agent route: the dispatch is blocked
# while the plan has no review artifact and goes through once it has a valid
# one.
agent_plan_probe() {
    local probe_name="pretooluse-dispatcher Agent plan dispatch" agent_event
    agent_event="$(make_event PreToolUse Agent "" description "probe" prompt "$AGENT_PLAN_PROMPT")"
    prepare_paul_plan
    must_block_probe "$probe_name (must block)" "pretooluse-dispatcher.py" "$agent_event" \
        "$AGENT_PLAN_BLOCK_MARKER"
    write_plan_review
    benign_probe "$probe_name, reviewed plan" "pretooluse-dispatcher.py" "$agent_event"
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

# Every probe of a PreToolUse guard. commit_gate_probes also sends the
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
    commit_gate_probes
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
