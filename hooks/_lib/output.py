"""Output formatting utilities for Claude Code hooks."""

import json

from .event import get_tool_input


def block(reason: str) -> None:
    """Print a block decision."""
    print(json.dumps({"decision": "block", "reason": reason}))


def allow() -> None:
    """Print an allow decision."""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "allow"}}))


def context(event_name: str, text: str) -> None:
    """Give `text` to the model as hook context. Makes no permission decision.

    Verified delivered for PreToolUse and PostToolUse on Claude Code 2.1.358
    (docs/reports/2026-12-30-hook-contract-probe.md, cases c2 and c5c).
    """
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": event_name, "additionalContext": text}}))


def update_input(event: dict, partial: dict) -> None:
    """Print an allow decision with merged tool input.

    Merges `partial` over the event's original tool input.  CC's
    ``updatedInput`` fully replaces the tool input at the CC layer (it does
    not merge), so this helper performs the merge here: fields in `partial`
    win on key collision; all other original fields are preserved.

    Precondition: pass the same `event` whose `tool_input` the caller read.
    If `event` has no dict `tool_input`, there is nothing to merge over and
    the output contains only `partial` — the caller is responsible for
    validating the event before calling (the sole caller guards via an
    early return on empty prompt).

    Note: `partial` wins on key collision — callers must not pass a required
    field set to a null/empty value they do not intend, as it will override
    the corresponding original field.
    """
    if not isinstance(partial, dict):
        # Defensive: a non-dict partial would crash the {**...} merge. Treat it
        # as a no-op override (emit the original input unchanged) rather than fail.
        partial = {}
    merged = {**get_tool_input(event), **partial}
    try:
        payload = json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": merged,
            }
        })
    except (TypeError, ValueError):
        # Fail-open: a non-serializable merged value must not crash the hook.
        # Emit a plain allow so the dispatch proceeds unmodified (advisory hook).
        allow()
        return
    print(payload)
