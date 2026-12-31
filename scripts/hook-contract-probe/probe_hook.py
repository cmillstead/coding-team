#!/usr/bin/env python3
"""Probe hook: append the event it received to $PROBE_OUT/events.jsonl, then
print one output shape chosen by argv[1] carrying the nonce in argv[2]."""
import json
import os
import sys

mode = sys.argv[1]
nonce = sys.argv[2] if len(sys.argv) > 2 else ""
raw = sys.stdin.read()
try:
    event = json.loads(raw)
except ValueError:
    event = {"_unparsed": raw[:500]}
with open(os.path.join(os.environ["PROBE_OUT"], "events.jsonl"), "a") as fh:
    fh.write(json.dumps({"mode": mode, "event": event}) + "\n")

SHAPES = {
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
shape = SHAPES[mode]
if shape is not None:
    print(json.dumps(shape))
