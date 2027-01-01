#!/usr/bin/env python3
"""Probe hook: append the event it received to $PROBE_OUT/events.jsonl, then
print one output shape chosen by argv[1] carrying the nonce in argv[2].

A bad invocation (missing or unknown mode, surplus arguments, PROBE_OUT unset,
not an absolute path or not a directory) prints one line on stderr and exits 1
without logging. So does a log that cannot be written (events.jsonl is a
directory, PROBE_OUT is read-only): one line, exit 1, no output shape. At
most MAX_STDIN_BYTES of the event are read. Input that is not a JSON object
(not JSON, nested too deeply to parse, or a list/string/number) is logged as
{"_unparsed": <its first 500 characters>}.
"""
import json
import os
import sys
from pathlib import Path

MAX_STDIN_BYTES = 1024 * 1024
ERROR_EXIT = 1


def shapes_for(nonce):
    return {
        "log-only": None,
        "legacy-allow": {"decision": "allow", "reason": nonce},
        "legacy-block": {"decision": "block", "reason": nonce},
        "pre-context": {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "additionalContext": nonce}},
        "post-context": {"hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": nonce}},
        "fail-context": {"hookSpecificOutput": {
            "hookEventName": "PostToolUseFailure", "additionalContext": nonce}},
    }


def invocation_error(argv, probe_out):
    """One-line reason the invocation is unusable, or "" if it is fine."""
    modes = sorted(shapes_for(""))
    if len(argv) not in (2, 3):
        return f"usage: probe_hook.py <mode> [nonce]; modes: {', '.join(modes)}"
    if argv[1] not in modes:
        return f"unknown mode {argv[1]!r}; modes: {', '.join(modes)}"
    if not probe_out:
        return "PROBE_OUT is not set"
    if not Path(probe_out).is_absolute():
        # A relative path would log wherever the hook happens to be started.
        return f"PROBE_OUT must be an absolute path, got: {probe_out}"
    if not Path(probe_out).is_dir():
        return f"PROBE_OUT is not a directory: {probe_out}"
    return ""


def read_event(stream):
    """Parse the event from at most MAX_STDIN_BYTES of the stream."""
    raw = stream.read(MAX_STDIN_BYTES + 1)
    if len(raw) > MAX_STDIN_BYTES:
        return {"_truncated_at_bytes": MAX_STDIN_BYTES,
                "_unparsed": raw[:500].decode("utf-8", errors="replace")}
    text = raw.decode("utf-8", errors="replace")
    try:
        event = json.loads(text)
    except (ValueError, RecursionError):
        # RecursionError: deeply nested input, e.g. 200000 opening brackets.
        return {"_unparsed": text[:500]}
    if not isinstance(event, dict):
        return {"_unparsed": text[:500]}
    return event


def main(argv):
    probe_out = os.environ.get("PROBE_OUT", "")
    error = invocation_error(argv, probe_out)
    if error:
        print(f"probe_hook: {error}", file=sys.stderr)
        return ERROR_EXIT
    mode = argv[1]
    nonce = argv[2] if len(argv) > 2 else ""
    event = read_event(sys.stdin.buffer)
    log_path = Path(probe_out) / "events.jsonl"
    try:
        with open(log_path, "a") as log_file:
            log_file.write(json.dumps({"mode": mode, "event": event}) + "\n")
    except OSError as error:
        print(f"probe_hook: cannot write {log_path} ({error.strerror})",
              file=sys.stderr)
        return ERROR_EXIT
    shape = shapes_for(nonce)[mode]
    if shape is not None:
        print(json.dumps(shape))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
