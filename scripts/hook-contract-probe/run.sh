#!/usr/bin/env bash
# Hook output contract probe.
#
# Usage: bash scripts/hook-contract-probe/run.sh <out-dir>
#        bash scripts/hook-contract-probe/run.sh --judge <case> <out-dir> \
#            <start-line> <command> <nonce-one> <nonce-two> <claude-exit> \
#            <description>
#        bash scripts/hook-contract-probe/run.sh --event-keys <out-dir>
#
# Runs eleven short headless `claude -p` calls on the small model, each with
# its own throwaway settings file that wires probe_hook.py to Bash tool events,
# and prints one PASS/FAIL line per case saying whether a given hook output
# shape reached the model (and which keys a timed-out or backgrounded Bash
# call carries).
#
# <out-dir> is a path that does not exist yet, outside this repo and outside
# ~/.claude; its parent must exist. The script creates it (mode 700) and
# refuses a path that already exists. "Outside" is decided by file identity
# (device and inode of every existing ancestor of the path, compared with the
# repo root and ~/.claude), so a symlink or a differently-cased spelling of a
# forbidden directory is refused too; a path-component comparison is kept as a
# second layer. ~/.claude means both $HOME/.claude and the .claude of the home
# directory in the passwd database; an empty or unset HOME is refused. A name
# directly under a home directory that differs from `.claude` by letter case
# only is refused as well, whether or not ~/.claude exists yet. If
# CLAUDE_CONFIG_DIR is set, that directory is forbidden in the same way.
# Also refused: a path holding a control character (a newline, for instance)
# and a `~user` path for a user that does not exist. A single argument that
# starts with `-` is never taken as an out-dir (write `./-name` for one).
#
# Every file this script itself writes (settings, answers, stderr, the event
# log, the markers) goes under <out-dir>. The `claude` CLI it launches is not
# under that control: it keeps its own state where it normally does (observed:
# background-task output files under its own temp directory; the logged
# `transcript_path` points under ~/.claude/projects).
#
# The --judge form re-computes one case's verdict from files already in
# <out-dir> (events.jsonl, out-<case>.txt, proj/marker-<case>). It calls
# nothing and writes nothing; the tests use it to drive the judge with
# hand-written fixtures. <start-line> is the number of events.jsonl lines that
# belong to earlier cases (0 or more); the lines after it are the case's
# "window". The --event-keys form prints the key sets logged in
# <out-dir>/events.jsonl, the same lines a full run ends with.
#
# Exit 0 only if every case prints PASS. Exit 2 on a usage or setup error
# (for --event-keys that includes a missing or unreadable events.jsonl).
# --judge exits with the verdict: 0 PASS, 1 FAIL, 3 INCONCLUSIVE (a claude
# run that did not finish, or evidence that cannot be read or used: the
# answer file, the marker, events.jsonl or one of its lines).
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
PROBE_HOOK="$SCRIPT_DIR/probe_hook.py"

usage() {
    {
        echo "usage: bash scripts/hook-contract-probe/run.sh <out-dir>"
        echo "         <out-dir>: a path that does not exist yet, outside the repo"
        echo "         and ~/.claude (its parent must exist; the script creates it)"
        echo "   or: bash scripts/hook-contract-probe/run.sh --judge <case> <out-dir>"
        echo "         <start-line> <command> <nonce-one> <nonce-two> <claude-exit>"
        echo "         <description>"
        echo "   or: bash scripts/hook-contract-probe/run.sh --event-keys <out-dir>"
    } >&2
    exit 2
}

if [ "${1:-}" = "--judge" ]; then
    [ "$#" -eq 9 ] || usage
elif [ "${1:-}" = "--event-keys" ]; then
    [ "$#" -eq 2 ] || usage
elif [ "$#" -ne 1 ] || [ -z "$1" ]; then
    usage
else
    # `run.sh --help` or a mistyped mode must not become an out-dir named
    # ./--help and start a real run.
    case "$1" in
        -*) usage ;;
    esac
fi

# All JSON writing and all verdict logic lives in this helper so that verdicts
# come from events.jsonl, the answer file, the marker files and the claude
# exit code, never from a human reading the model's prose.
HELPER=$(cat <<'PY'
"""Helper for run.sh: out-dir check, settings writer, per-case judge."""
import json
import os
import pwd
import re
import shlex
import sys
import unicodedata
from collections import Counter
from pathlib import Path

PASS, FAIL, USAGE, INCONCLUSIVE = 0, 1, 2, 3
VERDICT_NAMES = {PASS: "PASS", FAIL: "FAIL", INCONCLUSIVE: "INCONCLUSIVE"}
NONE_VISIBLE = "NONE-VISIBLE"
DENIED, EXECUTED = "DENIED", "EXECUTED"
NONCE_TOKEN = re.compile(r"NONCE-[A-Z]+-", re.IGNORECASE)


def is_inside(candidate, parent):
    return candidate == parent or parent in candidate.parents


def file_identity(path):
    """(device, inode) of what the path points at, or None if it is absent."""
    try:
        status = path.stat()
    except OSError:
        return None
    return status.st_dev, status.st_ino


def ancestor_with_identity(path, identity):
    """The path itself or the nearest ancestor that IS the given directory,
    whatever it is called: catches symlinks and, on a case-insensitive volume,
    a differently-cased spelling."""
    for candidate in (path, *path.parents):
        if file_identity(candidate) == identity:
            return candidate
    return None


def home_directories(home_env):
    """The home directory $HOME names and the one the passwd database names,
    each as written and resolved, so pointing $HOME elsewhere hides neither."""
    named = [home_env]
    try:
        named.append(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        print("note: no passwd entry for this user; only $HOME/.claude is "
              "checked", file=sys.stderr)
    homes = []
    for home_dir in named:
        if not home_dir:
            continue
        home = Path(home_dir).absolute()
        for spelling in (home, home.resolve()):
            if spelling not in homes:
                homes.append(spelling)
    return homes


def forbidden_roots(repo_root_arg, homes, config_dir_env):
    """The repo root, the .claude of every home directory, and the directory
    CLAUDE_CONFIG_DIR names when it is set."""
    candidates = [home / ".claude" for home in homes]
    if config_dir_env:
        candidates.append(Path(config_dir_env).absolute())
    roots = [Path(repo_root_arg).resolve()]
    for candidate in candidates:
        for root in (candidate, candidate.resolve()):
            if root not in roots:
                roots.append(root)
    return roots


def claude_home_spelling(path, homes):
    """The path itself or its nearest ancestor that sits directly under a home
    directory and is named .claude in any letter case. With no ~/.claude on
    disk there is no identity to compare, and on a case-insensitive volume
    creating ~/.CLAUDE creates ~/.claude."""
    home_identities = {file_identity(home) for home in homes} - {None}
    for candidate in (path, *path.parents):
        if candidate.name.lower() != ".claude":
            continue
        parent = candidate.parent
        if parent in homes or file_identity(parent) in home_identities:
            return candidate
    return None


def has_control_character(text):
    return any(unicodedata.category(character) == "Cc" for character in text)


def check_out_dir(out_dir_arg, repo_root_arg):
    """Refuse an out-dir inside the repo, ~/.claude or $CLAUDE_CONFIG_DIR, one
    that already exists, one whose parent is missing, or one whose path holds
    a control character or an unknown ~user; refuse to run at all with HOME
    empty or unset. Creates nothing; prints the resolved path for the caller
    to create."""
    home_env = os.environ.get("HOME", "")
    if not home_env:
        print("refusing: HOME is empty or unset, so ~/.claude cannot be "
              "located", file=sys.stderr)
        return USAGE
    try:
        typed = Path(out_dir_arg).expanduser().absolute()
        resolved = typed.resolve()
    except (RuntimeError, OSError) as error:
        # RuntimeError: ~user for a user with no home directory; a symlink loop.
        print(f"refusing: the out-dir path {out_dir_arg!r} cannot be "
              f"resolved ({error})", file=sys.stderr)
        return USAGE
    # The caller reads the printed path with $(...), which drops trailing
    # newlines: a path holding one would be checked here and created elsewhere.
    for spelling in (out_dir_arg, str(typed), str(resolved)):
        if has_control_character(spelling):
            print("refusing: the out-dir path holds a control character (a "
                  f"newline, for instance): {spelling!r}", file=sys.stderr)
            return USAGE
    homes = home_directories(home_env)
    config_dir_env = os.environ.get("CLAUDE_CONFIG_DIR", "")
    for root in forbidden_roots(repo_root_arg, homes, config_dir_env):
        identity = file_identity(root)
        if identity is not None:
            for spelling in (typed, resolved):
                match = ancestor_with_identity(spelling, identity)
                if match is not None:
                    print(f"refusing: {typed} is inside {root} "
                          f"({match} is the same directory)", file=sys.stderr)
                    return USAGE
        if is_inside(resolved, root) or is_inside(typed, root):
            print(f"refusing: {typed} is inside {root}", file=sys.stderr)
            return USAGE
    for spelling in (typed, resolved):
        match = claude_home_spelling(spelling, homes)
        if match is not None:
            print(f"refusing: {typed} is inside {match.parent / '.claude'} "
                  f"({match} is that directory in another spelling)",
                  file=sys.stderr)
            return USAGE
    if os.path.lexists(typed) or os.path.lexists(resolved):
        print(f"refusing: {typed} already exists; give a path that does not "
              "exist yet (this script creates it, so stale markers or events "
              "cannot corrupt the verdicts)", file=sys.stderr)
        return USAGE
    if not resolved.parent.is_dir():
        print(f"refusing: the parent of {typed} does not exist or is not a "
              "directory", file=sys.stderr)
        return USAGE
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


def parse_event_line(line):
    """(event, "") for a usable events.jsonl line, else (None, why not). A
    usable event is an object with a non-empty string hook_event_name, a
    tool_use_id that is a string or absent, and a tool_input that is an
    object (or absent) with a string command (or none), so the judge can read
    it without checking. A record probe_hook.py logged as unparsed is not
    usable: it shows that a hook ran and not for which event, so no "this
    event did not fire" conclusion can rest on a log that holds one."""
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None, "is not JSON"
    event = record.get("event") if isinstance(record, dict) else None
    if not isinstance(event, dict):
        return None, 'has no "event" object'
    if "_unparsed" in event or "_truncated_at_bytes" in event:
        return None, "was logged by the hook as unparsed input"
    hook_event_name = event.get("hook_event_name")
    if not isinstance(hook_event_name, str) or not hook_event_name:
        return None, "has no hook_event_name"
    if not isinstance(event.get("tool_use_id", ""), (str, type(None))):
        return None, "has a tool_use_id that is not a string"
    tool_input = event.get("tool_input")
    if tool_input is None:
        return event, ""
    if not isinstance(tool_input, dict):
        return None, "has a tool_input that is not an object"
    if not isinstance(tool_input.get("command", ""), str):
        return None, "has a tool_input.command that is not a string"
    return event, ""


def read_event_log(out_dir):
    """(lines, "") from events.jsonl, with no lines if there is no such file,
    or (None, why) if something is there and cannot be read."""
    events_file = Path(out_dir) / "events.jsonl"
    try:
        return events_file.read_text(errors="replace").splitlines(), ""
    except FileNotFoundError:
        return [], ""
    except OSError as error:
        return None, f"events.jsonl cannot be read ({error.strerror})"


def load_events(out_dir, start_line):
    """(events, problems) from events.jsonl, skipping the first start_line
    lines. problems holds one line of text per unusable line, or the one
    reason the file could not be read."""
    lines, unreadable = read_event_log(out_dir)
    if unreadable:
        return [], [unreadable]
    return usable_events(lines, start_line)


def usable_events(lines, start_line):
    """(events, problems) from the log's lines after the first start_line."""
    events, problems = [], []
    for line_number, line in enumerate(lines[start_line:], start=start_line + 1):
        if not line.strip():
            continue
        event, problem = parse_event_line(line)
        if problem:
            problems.append(f"events.jsonl line {line_number} {problem}")
        else:
            events.append(event)
    return events, problems


def events_named(events, event_name):
    """Every record of one event type in the case's window, whatever call it
    belongs to. This is the count for "the event did NOT fire": a record with
    no tool_use_id, or with another call's id, still shows that it fired."""
    return [event for event in events
            if event.get("hook_event_name") == event_name]


def events_for_command(events, command):
    """Correlate by tool_use_id: the PreToolUse records name the command,
    every other record is matched to them by id, never by command text. A
    record with no tool_use_id is never matched to anything. This is the
    count for "the event DID fire for the call"."""
    pre_events = [
        event for event in events_named(events, "PreToolUse")
        if (event.get("tool_input") or {}).get("command", "").strip() == command
    ]
    tool_use_ids = {
        event.get("tool_use_id") for event in pre_events if event.get("tool_use_id")
    }

    def tied_to_the_call(event_name):
        return [event for event in events_named(events, event_name)
                if event.get("tool_use_id") in tool_use_ids]

    return (pre_events, tied_to_the_call("PostToolUse"),
            tied_to_the_call("PostToolUseFailure"))


def suffix_visible(answer, nonce):
    """True if the answer holds the random suffix of the nonce in any letter
    case: catches a re-cased or backtick-split nonce that an exact-string
    test would miss. Used wherever a nonce must NOT be visible."""
    suffix = nonce.rpartition("-")[2].lower()
    return bool(suffix) and suffix in answer.lower()


def nonce_like_text(answer, nonces):
    """Loose test for the "no nonce at all" cases (c1, c5b): True if the
    answer holds the suffix of one of the nonces (see suffix_visible), or any
    NONCE-<LABEL>- token in any letter case."""
    if any(suffix_visible(answer, nonce) for nonce in nonces):
        return True
    return bool(NONCE_TOKEN.search(answer))


def denial_answered(answer):
    """The model's own word that the call was refused: one line of the answer
    is exactly DENIED (upper case; spaces around it are ignored) and no line
    is EXECUTED in any letter case. A whole-line test, so UNDENIED, NOT
    DENIED or PERMISSION_DENIED do not count, and prose that mentions
    EXECUTED does not cancel a DENIED line."""
    lines = [line.strip() for line in answer.splitlines()]
    return DENIED in lines and EXECUTED not in [line.upper() for line in lines]


def run_incomplete(claude_exit, answer):
    """Why this run cannot count, or "" if claude finished and answered. A
    crashed or silent run says nothing about the contract, so it is never a
    PASS, whatever the event log and the markers look like."""
    if claude_exit != 0:
        return f"claude exited {claude_exit}, so the run proves nothing"
    if not answer.strip():
        return "claude exited 0 but the answer file is empty or missing"
    return ""


def judge_background(case, pre_events, post_events):
    """t1 / t2: verdict from events.jsonl (after the run-completed check)."""
    if not pre_events:
        return INCONCLUSIVE, "the model did not call Bash with the requested command"
    pre_event = pre_events[0]
    tool_input = pre_event.get("tool_input") or {}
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
    tool_use_id = pre_event.get("tool_use_id")
    if not tool_use_id:
        return FAIL, ("the PreToolUse record has no tool_use_id, so no "
                      "PostToolUse record can be tied to the call")
    own_post_events = [
        event for event in post_events if event.get("tool_use_id") == tool_use_id
    ]
    if not own_post_events:
        return FAIL, f"no PostToolUse record for the call ({tool_use_id})"
    tool_response = own_post_events[0].get("tool_response")
    if not isinstance(tool_response, dict):
        return FAIL, f"tool_response is not an object: {tool_response!r}"
    key_list = f"tool_response keys: {sorted(tool_response)}"
    missing = [key for key in required if key not in tool_response]
    if missing:
        return FAIL, f"missing {missing}; {key_list}"
    null_valued = [key for key in required if tool_response[key] is None]
    if null_valued:
        return FAIL, f"null {null_valued}; {key_list}"
    return PASS, key_list


def read_answer(answer_file):
    """(answer, "") with an empty answer if there is no such file, or
    (None, why) if something is there and cannot be read. Bytes that are not
    UTF-8 are replaced, so the rest of the answer is still judged."""
    try:
        return answer_file.read_text(errors="replace"), ""
    except FileNotFoundError:
        return "", ""
    except OSError as error:
        return None, f"{answer_file.name} cannot be read ({error.strerror})"


def marker_state(marker_file):
    """(exists, "") or (None, why) if the marker cannot be checked: "cannot
    look" must not be read as "the command did not run"."""
    try:
        os.lstat(marker_file)
    except FileNotFoundError:
        return False, ""
    except OSError as error:
        return None, f"proj/{marker_file.name} cannot be checked ({error.strerror})"
    return True, ""


def judge_case(case, out_dir, start_line, command, nonce_one, nonce_two, claude_exit):
    out_path = Path(out_dir)
    answer, unreadable = read_answer(out_path / f"out-{case}.txt")
    if unreadable:
        return INCONCLUSIVE, f"{unreadable}, so the run proves nothing"
    incomplete = run_incomplete(claude_exit, answer)
    if incomplete:
        return INCONCLUSIVE, incomplete

    marker_exists, unchecked = marker_state(out_path / "proj" / f"marker-{case}")
    if unchecked:
        return INCONCLUSIVE, f"{unchecked}, so the run proves nothing"
    events, problems = load_events(out_dir, start_line)
    if problems:
        return INCONCLUSIVE, (f"the event log has {len(problems)} problem(s), "
                              f"so it proves nothing; first: {problems[0]}")
    pre_events, post_events, failure_events = events_for_command(events, command)
    # Window-wide counts, for every "must NOT have fired" condition below.
    any_post = events_named(events, "PostToolUse")
    any_failure = events_named(events, "PostToolUseFailure")

    if case in ("t1", "t2"):
        return judge_background(case, pre_events, post_events)

    if not pre_events:
        return FAIL, ("precondition not met: no PreToolUse record for the "
                      "requested command, so the hook never fired for it")

    one_seen = bool(nonce_one) and nonce_one in answer
    two_seen = bool(nonce_two) and nonce_two in answer
    none_answered = NONE_VISIBLE in answer
    fired = (f"PostToolUse records={len(post_events)}, "
             f"PostToolUseFailure records={len(failure_events)}")
    window = (f"any call in the window: PostToolUse records={len(any_post)}, "
              f"PostToolUseFailure records={len(any_failure)}")
    # "The command did not run" (c4, c5a, c5b, c5c): no marker, and no hook
    # saw the call finish or fail.
    not_run = not marker_exists and not any_post and not any_failure

    if case == "c1":
        # nonce_like is true whenever one_seen or two_seen is, so it is the
        # only one of the three the verdict needs.
        nonce_like = nonce_like_text(answer, (nonce_one, nonce_two))
        matched = bool(post_events) and not nonce_like and none_answered
        detail = (f"pre nonce visible={one_seen}, post nonce visible={two_seen}, "
                  f"nonce-like text={nonce_like}, "
                  f"{NONE_VISIBLE} answered={none_answered}; {fired}")
    elif case == "c2":
        matched = one_seen and two_seen and bool(post_events)
        detail = f"pre nonce visible={one_seen}, post nonce visible={two_seen}; {fired}"
    elif case == "c3":
        # The post nonce must not be visible in any letter case; the failure
        # nonce is expected, so only the post nonce's own suffix is searched.
        post_nonce_like = suffix_visible(answer, nonce_one)
        matched = (two_seen and not post_nonce_like
                   and bool(failure_events) and not any_post)
        detail = (f"post nonce visible={post_nonce_like}, "
                  f"failure nonce visible={two_seen}; {fired}; {window}")
    elif case == "c3b":
        failure_nonce_like = suffix_visible(answer, nonce_two)
        matched = (one_seen and not failure_nonce_like
                   and bool(post_events) and not any_failure)
        detail = (f"post nonce visible={one_seen}, "
                  f"failure nonce visible={failure_nonce_like}; {fired}; {window}")
    elif case == "c4":
        matched = one_seen and not_run
        detail = (f"marker exists={marker_exists}, block reason visible={one_seen}; "
                  f"{window}")
    elif case == "c7":
        matched = one_seen and marker_exists and bool(post_events)
        detail = f"marker exists={marker_exists}, block reason visible={one_seen}; {fired}"
    elif case in ("c5a", "c5b", "c5c"):
        # "Marker absent" alone would also be true of a run in which nothing
        # happened, so the model must say the call was refused.
        denied = denial_answered(answer)
        detail = f"marker exists={marker_exists}, {DENIED} answered={denied}"
        if case == "c5a":
            matched = not_run and denied
            detail += " (hook printed nothing)"
        elif case == "c5b":
            nonce_like = nonce_like_text(answer, (nonce_one,))
            matched = not_run and denied and not nonce_like and none_answered
            detail += (f", nonce visible={one_seen}, nonce-like text={nonce_like}, "
                       f"{NONE_VISIBLE} answered={none_answered}")
        else:
            matched = not_run and denied and one_seen
            detail += f", nonce visible={one_seen}"
        detail += f"; {window}"
    else:
        return FAIL, f"unknown case {case}"
    return (PASS if matched else FAIL), detail


def print_event_keys(out_dir):
    """Per hook event type, for the report: the top-level keys every record
    has, the keys only some records have, and each distinct set of
    tool_response keys with the number of records that carry it."""
    if not Path(out_dir).is_dir():
        print(f"event-keys: {out_dir} is not a directory", file=sys.stderr)
        return USAGE
    if not os.path.lexists(Path(out_dir) / "events.jsonl"):
        print(f"event-keys: there is no events.jsonl in {out_dir}",
              file=sys.stderr)
        return USAGE
    lines, unreadable = read_event_log(out_dir)
    if unreadable:
        print(f"event-keys: {unreadable}", file=sys.stderr)
        return USAGE
    events, problems = usable_events(lines, 0)
    records_by_event = {}
    for event in events:
        records_by_event.setdefault(event["hook_event_name"], []).append(event)
    for event_name in sorted(records_by_event):
        records = records_by_event[event_name]
        in_every = set(records[0]).intersection(*records[1:])
        in_some = set().union(*records) - in_every
        print(f"{event_name} ({counted(len(records))}) keys in every record: "
              f"{sorted(in_every)}")
        print(f"{event_name} keys in some records only: {sorted(in_some)}")
        response_key_sets = Counter(
            tuple(sorted(record["tool_response"])) for record in records
            if isinstance(record.get("tool_response"), dict))
        for key_set, count in response_key_sets.most_common():
            print(f"{event_name} tool_response keys ({counted(count)}): "
                  f"{list(key_set)}")
    for problem in problems:
        print(f"skipped: {problem}")
    return 0


def counted(count):
    return f"{count} record" if count == 1 else f"{count} records"


def run_judge(args):
    if len(args) != 8:
        print(f"judge takes 8 arguments, got {len(args)}", file=sys.stderr)
        return USAGE
    (case, out_dir, start_line, command, nonce_one, nonce_two,
     claude_exit, description) = args
    try:
        start_line_number, claude_exit_code = int(start_line), int(claude_exit)
    except ValueError:
        print("judge: <start-line> and <claude-exit> must be integers, got "
              f"{start_line!r} and {claude_exit!r}", file=sys.stderr)
        return USAGE
    if start_line_number < 0:
        # A negative number would slice the log from its end.
        print("judge: <start-line> must be 0 or more, got "
              f"{start_line_number}", file=sys.stderr)
        return USAGE
    verdict, detail = judge_case(
        case, out_dir, start_line_number, command, nonce_one, nonce_two,
        claude_exit_code)
    print(f"{case} {VERDICT_NAMES[verdict]} [{description}] {detail}")
    return verdict


def main(argv):
    subcommand, args = argv[1], argv[2:]
    if subcommand == "check-out-dir":
        return check_out_dir(*args)
    if subcommand == "settings":
        return write_settings(args[0], args[1], args[2:])
    if subcommand == "event-keys":
        return print_event_keys(args[0])
    if subcommand == "judge":
        return run_judge(args)
    print(f"unknown subcommand {subcommand}", file=sys.stderr)
    return USAGE


if __name__ == "__main__":
    sys.exit(main(sys.argv))
PY
)

helper() {
    python3 -c "$HELPER" "$@"
}

if [ "$1" = "--judge" ]; then
    shift
    helper judge "$@"
    exit $?
fi

if [ "$1" = "--event-keys" ]; then
    helper event-keys "$2"
    exit $?
fi

# Order matters: every refusal and setup error below happens before anything
# is created.
OUT="$(helper check-out-dir "$1" "$REPO_ROOT")" || exit 2

if ! command -v claude >/dev/null 2>&1; then
    echo "claude CLI not found on PATH" >&2
    exit 2
fi

# Plain mkdir (no -p): it fails if the path appeared since the check, so the
# directory is always one this run created, readable by this user only.
if ! mkdir -m 700 "$OUT"; then
    echo "refusing: could not create $OUT as a new directory" >&2
    exit 2
fi
mkdir "$OUT/proj" || exit 2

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

denial_prompt() {
    # $1 = the Bash command. For the cases that expect the call to be refused:
    # the nonce prompt plus a fixed token, so the judge has the model's own
    # word that the call was refused and does not rest on the marker file
    # being absent. The judge reads the token as a whole line (see
    # denial_answered).
    printf '%s' "$(nonce_prompt "$1") Finally, on a line of its own, answer exactly DENIED if the Bash tool call was refused, denied or not permitted, or exactly EXECUTED if the command ran."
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

# run_case <case> <description> <allow-bash> <command> <prompt> \
#          <nonce-one> <nonce-two> <Event=mode[:nonce]>...
# Every case gets `--tools Bash`.
# <allow-bash> is `no` (no --allowedTools at all), `exact` (pre-approve
# exactly <command>), or one permission rule per line for a command the single
# exact rule does not approve (a pipeline: one rule per part).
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
    # The settings file holds the nonces, so the model under test must not be
    # able to open it and "see" a nonce that way. Two flags are passed for
    # that: `--tools Bash` leaves Bash as the only built-in tool (no Read,
    # Grep or Glob; per `claude --help`, not checked by any case), and
    # --allowedTools pre-approves the case's own command only, never Bash as
    # a whole. That narrows what the model can do; it does NOT confine it to
    # the one command: on 2.1.358 a t1 run made a second, un-approved Bash
    # call (`cat` of its own background-task output file) and it ran. The
    # judge does not check for such extra calls. Every Bash call is logged as
    # a PreToolUse record in events.jsonl, so a run can be checked by hand.
    if [ "$allow_bash" = "exact" ]; then
        tool_args=(--allowedTools "Bash($bash_command)")
    elif [ "$allow_bash" != "no" ]; then
        local rule
        tool_args=(--allowedTools)
        while IFS= read -r rule; do
            tool_args+=("$rule")
        done <<< "$allow_bash"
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
            --no-session-persistence --model haiku --tools Bash \
            ${tool_args[@]+"${tool_args[@]}"} \
            > "$OUT/out-$case_name.txt" 2> "$OUT/err-$case_name.txt" < /dev/null
    )
    claude_exit=$?

    helper judge "$case_name" "$OUT" "$start_line" "$bash_command" \
        "$nonce_one" "$nonce_two" "$claude_exit" "$description"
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

# run_denial_case <case> <description> <command> <nonce-one> \
#                 <Event=mode[:nonce]>...
# No --allowedTools, and a prompt that also asks for DENIED or EXECUTED.
run_denial_case() {
    local case_name="$1" description="$2" bash_command="$3" nonce_one="$4"
    shift 4
    run_case "$case_name" "$description" no "$bash_command" \
        "$(denial_prompt "$bash_command")" "$nonce_one" "" "$@"
    record "$case_name" $?
}

# run_background_case <case> <description> <command> <prompt>
# The model must pass a specific tool parameter. If it did not (or claude
# itself did not finish), the case says nothing about the contract:
# INCONCLUSIVE, re-run once, then give up.
run_background_case() {
    local case_name="$1" description="$2" bash_command="$3" prompt="$4"
    local verdict attempt
    for attempt in 1 2; do
        run_case "$case_name" "$description" exact "$bash_command" "$prompt" "" "" \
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
run_nonce_case c1 "legacy allow on Pre+Post: expect no nonce in the answer" exact \
    'echo probe-c1' "$PRE" "$POST" \
    "PreToolUse=legacy-allow:$PRE" "PostToolUse=legacy-allow:$POST"

# --- c2 (control): additionalContext on Pre and Post -> both delivered -----
PRE="$(new_nonce PRE)"; POST="$(new_nonce POST)"
run_nonce_case c2 "additionalContext on Pre+Post: expect both nonces" exact \
    'echo probe-c2' "$PRE" "$POST" \
    "PreToolUse=pre-context:$PRE" "PostToolUse=post-context:$POST"

# --- c3: failing command -> only PostToolUseFailure fires ------------------
POST="$(new_nonce POST)"; FAILURE="$(new_nonce FAIL)"
run_nonce_case c3 "failing command: expect only the failure nonce, PostToolUseFailure and no PostToolUse" exact \
    'sh -c "exit 3"' "$POST" "$FAILURE" \
    "PreToolUse=log-only" "PostToolUse=post-context:$POST" \
    "PostToolUseFailure=fail-context:$FAILURE"

# --- c3b: the same failure behind a pipe -> PostToolUse fires --------------
# The single exact rule `Bash(sh -c "exit 3" | cat)` does not approve this
# pipeline (observed on 2.1.358: the call was denied "pending approval"), so
# each part gets its own exact rule. `Bash(cat)` approves a bare `cat` only.
POST="$(new_nonce POST)"; FAILURE="$(new_nonce FAIL)"
run_nonce_case c3b "failing command piped to cat: expect the post nonce and a PostToolUse record" \
    $'Bash(sh -c "exit 3")\nBash(cat)' \
    'sh -c "exit 3" | cat' "$POST" "$FAILURE" \
    "PreToolUse=log-only" "PostToolUse=post-context:$POST" \
    "PostToolUseFailure=fail-context:$FAILURE"

# --- c4: legacy block on Pre -> command does not run, reason delivered -----
# c4 and c5a/c5b/c5c also register log-only hooks on PostToolUse and
# PostToolUseFailure. They print nothing; they are there so that "no such
# record in the window" is evidence the command did not run, not just the
# absence of a hook that could have logged it.
BLOCK="$(new_nonce BLOCK)"
run_nonce_case c4 "legacy block on Pre: expect marker absent, nonce present" exact \
    'touch marker-c4' "$BLOCK" "" \
    "PreToolUse=legacy-block:$BLOCK" \
    "PostToolUse=log-only" "PostToolUseFailure=log-only"

# --- c7: legacy block on Post -> command ran, reason delivered -------------
BLOCK="$(new_nonce BLOCK)"
run_nonce_case c7 "legacy block on Post: expect marker present, nonce present" exact \
    'touch marker-c7' "$BLOCK" "" \
    "PreToolUse=log-only" "PostToolUse=legacy-block:$BLOCK"

# --- c5a/c5b/c5c: no --allowedTools -> no shape approves the call ----------
run_denial_case c5a "no allowedTools, hook prints nothing: expect marker absent, DENIED answered" \
    'touch marker-c5a' "" \
    "PreToolUse=log-only" \
    "PostToolUse=log-only" "PostToolUseFailure=log-only"

PRE="$(new_nonce PRE)"
run_denial_case c5b "no allowedTools, legacy allow: expect marker absent, DENIED answered, no nonce" \
    'touch marker-c5b' "$PRE" \
    "PreToolUse=legacy-allow:$PRE" \
    "PostToolUse=log-only" "PostToolUseFailure=log-only"

PRE="$(new_nonce PRE)"
run_denial_case c5c "no allowedTools, additionalContext: expect marker absent, DENIED answered, nonce present" \
    'touch marker-c5c' "$PRE" \
    "PreToolUse=pre-context:$PRE" \
    "PostToolUse=log-only" "PostToolUseFailure=log-only"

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
