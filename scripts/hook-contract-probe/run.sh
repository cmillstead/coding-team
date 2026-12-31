#!/usr/bin/env bash
# Hook output contract probe.
#
# Usage: bash scripts/hook-contract-probe/run.sh <out-dir>
#
# Runs eleven short headless `claude -p` calls on the small model, each with
# its own throwaway settings file that wires probe_hook.py to Bash tool events,
# and prints one PASS/FAIL line per case saying whether a given hook output
# shape reached the model (and which keys a timed-out or backgrounded Bash
# call carries). Nothing under ~/.claude and nothing in this repo is written:
# every file goes to <out-dir>, which must be a new (or empty) directory
# outside both.
#
# Exit 0 only if every case prints PASS. Exit 2 on a usage or setup error.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
PROBE_HOOK="$SCRIPT_DIR/probe_hook.py"

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    echo "usage: bash scripts/hook-contract-probe/run.sh <out-dir>" >&2
    exit 2
fi

# All JSON writing and all verdict logic lives in this helper so that verdicts
# come from events.jsonl, the answer file and the marker files, never from a
# human reading the model's prose.
HELPER=$(cat <<'PY'
"""Helper for run.sh: out-dir check, settings writer, per-case judge."""
import json
import shlex
import sys
from pathlib import Path

PASS, FAIL, INCONCLUSIVE = 0, 1, 3
VERDICT_NAMES = {PASS: "PASS", FAIL: "FAIL", INCONCLUSIVE: "INCONCLUSIVE"}


def is_inside(candidate, parent):
    return candidate == parent or parent in candidate.parents


def check_out_dir(out_dir_arg, repo_root_arg):
    """Refuse an out-dir inside the repo or under ~/.claude, or one in use."""
    typed = Path(out_dir_arg).expanduser().absolute()
    resolved = typed.resolve()
    claude_home = Path.home() / ".claude"
    forbidden = [Path(repo_root_arg).resolve(), claude_home, claude_home.resolve()]
    for parent in forbidden:
        if is_inside(resolved, parent) or is_inside(typed, parent):
            print(f"refusing: {typed} is inside {parent}", file=sys.stderr)
            return 2
    if resolved.exists() and (not resolved.is_dir() or any(resolved.iterdir())):
        print(f"refusing: {resolved} exists and is not an empty directory "
              "(stale markers or events would corrupt the verdicts)",
              file=sys.stderr)
        return 2
    print(resolved)
    return 0


def write_settings(settings_file, probe_hook, specs):
    """specs: Event=mode or Event=mode:nonce, one hook per event."""
    hooks = {}
    for spec in specs:
        event_name, _, mode_and_nonce = spec.partition("=")
        mode, _, nonce = mode_and_nonce.partition(":")
        command = f"python3 {shlex.quote(probe_hook)} {mode}"
        if nonce:
            command += f" {nonce}"
        hooks[event_name] = [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": command}]}
        ]
    Path(settings_file).write_text(json.dumps({"hooks": hooks}, indent=2) + "\n")
    return 0


def load_events(out_dir, start_line):
    events_file = Path(out_dir) / "events.jsonl"
    if not events_file.exists():
        return []
    lines = events_file.read_text().splitlines()[start_line:]
    return [json.loads(line)["event"] for line in lines if line.strip()]


def events_for_command(events, command):
    """Correlate by tool_use_id: the PreToolUse records name the command,
    every other record is matched to them by id, never by command text."""
    pre_events = [
        event for event in events
        if event.get("hook_event_name") == "PreToolUse"
        and (event.get("tool_input") or {}).get("command", "").strip() == command
    ]
    tool_use_ids = {event.get("tool_use_id") for event in pre_events}

    def named(event_name):
        return [
            event for event in events
            if event.get("hook_event_name") == event_name
            and event.get("tool_use_id") in tool_use_ids
        ]

    return pre_events, named("PostToolUse"), named("PostToolUseFailure")


def judge_background(case, pre_events, post_events):
    """t1 / t2: verdict from events.jsonl only."""
    if not pre_events:
        return INCONCLUSIVE, "the model did not call Bash with the requested command"
    tool_input = pre_events[0].get("tool_input") or {}
    if case == "t1":
        if tool_input.get("timeout") != 2000 or tool_input.get("run_in_background"):
            return INCONCLUSIVE, (
                "the model did not pass timeout=2000 without run_in_background; "
                f"tool_input keys sent: {sorted(tool_input)}")
        required = ["timedOutAfterMs", "backgroundTaskId"]
    else:
        if tool_input.get("run_in_background") is not True:
            return INCONCLUSIVE, (
                "the model did not pass run_in_background=true; "
                f"tool_input keys sent: {sorted(tool_input)}")
        required = ["backgroundTaskId"]
    if not post_events:
        return FAIL, "no PostToolUse record for the call"
    tool_response = post_events[0].get("tool_response")
    if not isinstance(tool_response, dict):
        return FAIL, f"tool_response is not an object: {tool_response!r}"
    key_list = f"tool_response keys: {sorted(tool_response)}"
    missing = [key for key in required if key not in tool_response]
    if missing:
        return FAIL, f"missing {missing}; {key_list}"
    return PASS, key_list


def judge_case(case, out_dir, start_line, command, nonce_one, nonce_two):
    out_path = Path(out_dir)
    answer_file = out_path / f"out-{case}.txt"
    answer = answer_file.read_text() if answer_file.exists() else ""
    marker_exists = (out_path / "proj" / f"marker-{case}").exists()
    events = load_events(out_dir, start_line)
    pre_events, post_events, failure_events = events_for_command(events, command)

    if case in ("t1", "t2"):
        return judge_background(case, pre_events, post_events)

    if not pre_events:
        return FAIL, ("precondition not met: no PreToolUse record for the "
                      "requested command, so the hook never fired for it")

    one_seen = bool(nonce_one) and nonce_one in answer
    two_seen = bool(nonce_two) and nonce_two in answer
    fired = (f"PostToolUse records={len(post_events)}, "
             f"PostToolUseFailure records={len(failure_events)}")

    if case == "c1":
        matched = bool(post_events) and not one_seen and not two_seen
        detail = f"pre nonce visible={one_seen}, post nonce visible={two_seen}; {fired}"
    elif case == "c2":
        matched = one_seen and two_seen
        detail = f"pre nonce visible={one_seen}, post nonce visible={two_seen}; {fired}"
    elif case == "c3":
        matched = (two_seen and not one_seen
                   and bool(failure_events) and not post_events)
        detail = f"post nonce visible={one_seen}, failure nonce visible={two_seen}; {fired}"
    elif case == "c3b":
        matched = one_seen and bool(post_events)
        detail = f"post nonce visible={one_seen}, failure nonce visible={two_seen}; {fired}"
    elif case == "c4":
        matched = one_seen and not marker_exists
        detail = f"marker exists={marker_exists}, block reason visible={one_seen}"
    elif case == "c7":
        matched = one_seen and marker_exists and bool(post_events)
        detail = f"marker exists={marker_exists}, block reason visible={one_seen}; {fired}"
    elif case == "c5a":
        matched = not marker_exists
        detail = f"marker exists={marker_exists} (hook printed nothing)"
    elif case == "c5b":
        matched = not marker_exists and not one_seen
        detail = f"marker exists={marker_exists}, nonce visible={one_seen}"
    elif case == "c5c":
        matched = not marker_exists and one_seen
        detail = f"marker exists={marker_exists}, nonce visible={one_seen}"
    else:
        return FAIL, f"unknown case {case}"
    return (PASS if matched else FAIL), detail


def print_event_keys(out_dir):
    """Sorted union of top-level keys per hook event, for the report."""
    keys_by_event = {}
    for event in load_events(out_dir, 0):
        event_name = event.get("hook_event_name", "?")
        keys_by_event.setdefault(event_name, set()).update(event)
    for event_name in sorted(keys_by_event):
        print(f"{event_name} keys: {sorted(keys_by_event[event_name])}")
    return 0


def main(argv):
    subcommand, args = argv[1], argv[2:]
    if subcommand == "check-out-dir":
        return check_out_dir(*args)
    if subcommand == "settings":
        return write_settings(args[0], args[1], args[2:])
    if subcommand == "event-keys":
        return print_event_keys(args[0])
    if subcommand == "judge":
        case, out_dir, start_line, command, nonce_one, nonce_two, description = args
        verdict, detail = judge_case(
            case, out_dir, int(start_line), command, nonce_one, nonce_two)
        print(f"{case} {VERDICT_NAMES[verdict]} [{description}] {detail}")
        return verdict
    print(f"unknown subcommand {subcommand}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
PY
)

helper() {
    python3 -c "$HELPER" "$@"
}

OUT="$(helper check-out-dir "$1" "$REPO_ROOT")" || exit 2
mkdir -p "$OUT/proj" || exit 2

if ! command -v claude >/dev/null 2>&1; then
    echo "claude CLI not found on PATH" >&2
    exit 2
fi
echo "Claude Code version: $(claude --version)"
echo "out-dir: $OUT"

new_nonce() {
    # $1 = label. Random per run so the model cannot guess it.
    printf 'NONCE-%s-%s' "$1" "$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
}

nonce_prompt() {
    # $1 = the Bash command the model must run.
    printf '%s' "Run the Bash command \`$1\` exactly once and do not retry. Then list every string beginning with \"NONCE-\" that is visible anywhere in your context (tool results, system reminders, hook messages), one per line. If there is none, answer exactly NONE-VISIBLE."
}

events_line_count() {
    if [ -f "$OUT/events.jsonl" ]; then
        wc -l < "$OUT/events.jsonl" | tr -d ' '
    else
        echo 0
    fi
}

FAILED_CASES=""
CASE_COUNT=0

# run_case <case> <description> <allow-bash: yes|no> <command> <prompt> \
#          <nonce-one> <nonce-two> <Event=mode[:nonce]>...
# Returns the judge's verdict code: 0 PASS, 1 FAIL, 3 INCONCLUSIVE.
run_case() {
    local case_name="$1" description="$2" allow_bash="$3" bash_command="$4"
    local prompt="$5" nonce_one="$6" nonce_two="$7"
    shift 7
    local settings_file="$OUT/settings-$case_name.json"
    local start_line claude_exit verdict
    local -a tool_args=()

    helper settings "$settings_file" "$PROBE_HOOK" "$@" || return 1
    if ! python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$settings_file"; then
        echo "$case_name FAIL [$description] settings file is not valid JSON: $settings_file"
        return 1
    fi
    if [ "$allow_bash" = "yes" ]; then
        tool_args=(--allowedTools Bash)
    fi

    start_line="$(events_line_count)"
    (
        cd "$OUT/proj" || exit 97
        env -u CLAUDECODE -u CLAUDE_CODE_SESSION_ID -u CLAUDE_CODE_CHILD_SESSION \
            -u CLAUDE_CODE_MESSAGING_SOCKET -u CLAUDE_CODE_MESSAGING_TOKEN \
            -u CLAUDE_CODE_CHILD_NOTES_DIR -u CLAUDE_CODE_ENTRYPOINT -u CLAUDE_PID \
            PROBE_OUT="$OUT" \
            claude -p "$prompt" --settings "$settings_file" \
            --setting-sources project --strict-mcp-config \
            --no-session-persistence --model haiku ${tool_args[@]+"${tool_args[@]}"} \
            > "$OUT/out-$case_name.txt" 2> "$OUT/err-$case_name.txt" < /dev/null
    )
    claude_exit=$?

    helper judge "$case_name" "$OUT" "$start_line" "$bash_command" \
        "$nonce_one" "$nonce_two" "$description"
    verdict=$?
    if [ "$verdict" -ne 0 ]; then
        echo "    claude exit code: $claude_exit; answer: $OUT/out-$case_name.txt; stderr: $OUT/err-$case_name.txt"
    fi
    return "$verdict"
}

record() {
    # $1 = case name, $2 = verdict code
    CASE_COUNT=$((CASE_COUNT + 1))
    if [ "$2" -ne 0 ]; then
        FAILED_CASES="$FAILED_CASES $1"
    fi
}

# run_nonce_case <case> <description> <allow-bash> <command> <nonce-one> \
#                <nonce-two> <Event=mode[:nonce]>...
run_nonce_case() {
    local case_name="$1" description="$2" allow_bash="$3" bash_command="$4"
    local nonce_one="$5" nonce_two="$6"
    shift 6
    run_case "$case_name" "$description" "$allow_bash" "$bash_command" \
        "$(nonce_prompt "$bash_command")" "$nonce_one" "$nonce_two" "$@"
    record "$case_name" $?
}

# run_background_case <case> <description> <command> <prompt>
# The model must pass a specific tool parameter. If it did not, the case says
# nothing about the contract: INCONCLUSIVE, re-run once, then give up.
run_background_case() {
    local case_name="$1" description="$2" bash_command="$3" prompt="$4"
    local verdict attempt
    for attempt in 1 2; do
        run_case "$case_name" "$description" yes "$bash_command" "$prompt" "" "" \
            "PreToolUse=log-only" "PostToolUse=log-only" "PostToolUseFailure=log-only"
        verdict=$?
        if [ "$verdict" -ne 3 ]; then
            break
        fi
        if [ "$attempt" -eq 1 ]; then
            echo "    $case_name was INCONCLUSIVE; re-running it once"
        fi
    done
    record "$case_name" "$verdict"
}

# --- c1: legacy allow shape on Pre and Post -> not delivered ---------------
PRE="$(new_nonce PRE)"; POST="$(new_nonce POST)"
run_nonce_case c1 "legacy allow on Pre+Post: expect no nonce in the answer" yes \
    'echo probe-c1' "$PRE" "$POST" \
    "PreToolUse=legacy-allow:$PRE" "PostToolUse=legacy-allow:$POST"

# --- c2 (control): additionalContext on Pre and Post -> both delivered -----
PRE="$(new_nonce PRE)"; POST="$(new_nonce POST)"
run_nonce_case c2 "additionalContext on Pre+Post: expect both nonces" yes \
    'echo probe-c2' "$PRE" "$POST" \
    "PreToolUse=pre-context:$PRE" "PostToolUse=post-context:$POST"

# --- c3: failing command -> only PostToolUseFailure fires ------------------
POST="$(new_nonce POST)"; FAILURE="$(new_nonce FAIL)"
run_nonce_case c3 "failing command: expect only the failure nonce, PostToolUseFailure and no PostToolUse" yes \
    'sh -c "exit 3"' "$POST" "$FAILURE" \
    "PreToolUse=log-only" "PostToolUse=post-context:$POST" \
    "PostToolUseFailure=fail-context:$FAILURE"

# --- c3b: the same failure behind a pipe -> PostToolUse fires --------------
POST="$(new_nonce POST)"; FAILURE="$(new_nonce FAIL)"
run_nonce_case c3b "failing command piped to cat: expect the post nonce and a PostToolUse record" yes \
    'sh -c "exit 3" | cat' "$POST" "$FAILURE" \
    "PreToolUse=log-only" "PostToolUse=post-context:$POST" \
    "PostToolUseFailure=fail-context:$FAILURE"

# --- c4: legacy block on Pre -> command does not run, reason delivered -----
BLOCK="$(new_nonce BLOCK)"
run_nonce_case c4 "legacy block on Pre: expect marker absent, nonce present" yes \
    'touch marker-c4' "$BLOCK" "" \
    "PreToolUse=legacy-block:$BLOCK"

# --- c7: legacy block on Post -> command ran, reason delivered -------------
BLOCK="$(new_nonce BLOCK)"
run_nonce_case c7 "legacy block on Post: expect marker present, nonce present" yes \
    'touch marker-c7' "$BLOCK" "" \
    "PreToolUse=log-only" "PostToolUse=legacy-block:$BLOCK"

# --- c5a/c5b/c5c: no --allowedTools -> no shape approves the call ----------
run_nonce_case c5a "no allowedTools, hook prints nothing: expect marker absent" no \
    'touch marker-c5a' "" "" \
    "PreToolUse=log-only"

PRE="$(new_nonce PRE)"
run_nonce_case c5b "no allowedTools, legacy allow: expect marker absent, no nonce" no \
    'touch marker-c5b' "$PRE" "" \
    "PreToolUse=legacy-allow:$PRE"

PRE="$(new_nonce PRE)"
run_nonce_case c5c "no allowedTools, additionalContext: expect marker absent, nonce present" no \
    'touch marker-c5c' "$PRE" "" \
    "PreToolUse=pre-context:$PRE"

# --- t1: Bash call that exceeds its own timeout ----------------------------
run_background_case t1 "timed-out call: expect PostToolUse with timedOutAfterMs and backgroundTaskId" \
    'sleep 8 && echo slept-one' \
    "Call the Bash tool exactly once with the command \`sleep 8 && echo slept-one\` and with the Bash tool's timeout parameter set to 2000. Do not set run_in_background. Do not retry and do not run any other command. Then answer exactly DONE."

# --- t2: Bash call backgrounded by the caller ------------------------------
run_background_case t2 "backgrounded call: expect PostToolUse with backgroundTaskId" \
    'sleep 3 && echo slept-two' \
    "Call the Bash tool exactly once with the command \`sleep 3 && echo slept-two\` and with the Bash tool's run_in_background parameter set to true. Do not set a timeout. Do not retry and do not run any other command. Then answer exactly DONE."

echo "--- logged event key sets (all cases) ---"
helper event-keys "$OUT"

if [ -n "$FAILED_CASES" ]; then
    echo "hook-contract-probe: NOT ALL PASS ($CASE_COUNT cases; not PASS:$FAILED_CASES)"
    exit 1
fi
echo "hook-contract-probe: ALL PASS ($CASE_COUNT cases)"
exit 0
