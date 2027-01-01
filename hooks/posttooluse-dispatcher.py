#!/usr/bin/env python3
"""PostToolUse hook dispatcher.

Consolidates the per-tool PostToolUse entries from settings.json into a single
matcher="" entry that routes internally by tool_name.

Current PostToolUse topology (before consolidation):
  - Bash                   → lint-warning-enforcer.py, git-safety-guard.py
                             (marks a test or lint run as passed; prints
                             nothing), ci-watch-arm.py
  - Skill                  → coding-team-lifecycle.py
  - Write|Edit             → codesight-hooks.py (reindex)
  - mcp__codesight__query  → codesight-hooks.py (usage logging)

Why subprocess (not runpy):
  - coding-team-lifecycle.py can emit BLOCKING decisions. Subprocessing it preserves
    its stdout verbatim so the block payload reaches Claude Code unchanged.
  - lint-warning-enforcer.py uses sys.path.insert(__file__-relative) that is
    safest subprocessed.
  - codesight-hooks.py is side-effect-only for PostToolUse; subprocessing it
    provides full isolation.

Output merging contract (multiple-handler case):
  When multiple handlers match one tool_name (currently Bash:
  lint-warning-enforcer + git-safety-guard + ci-watch-arm):
    1. Run handlers in registration order.
    2. Exit-code 2 block (mechanism b): if a handler exits 2, write its stderr to
       real stderr and sys.exit(2) immediately — first such handler wins and no
       further handlers run. Preserves the exit-2-via-stderr shape verbatim.
    3. Stdout JSON block (mechanism a): {"decision":"block","reason":"..."} →
       collect all blocks, emit merged block JSON (exit 0). All handlers still run.
       The reason is the block reasons, then any context texts (item 4), joined
       by a blank line: a co-firing block never drops context.
    4. CONTEXT: {"hookSpecificOutput":{"hookEventName":"PostToolUse",
       "additionalContext":"..."}} → merge all texts, in handler order, joined
       by a blank line into one answer of the same shape (exit 0). All handlers
       still run. This is the shape Claude Code delivers to the model
       (docs/reports/2026-12-30-hook-contract-probe.md, case c2).
    5. LEGACY ADVISORY: {"decision":"allow","reason":"..."} is NOT passed on —
       the model never sees it (same report, case c1). The handler is named on
       stderr ("legacy advisory shape is not delivered") and treated as silent.
    6. If all handlers are silent: exit 0 (no output).

Escape hatches:
  CT_POSTTOOLUSE_DISPATCHER_DISABLE=1  → exit 0 immediately.
  CT_POSTTOOLUSE_DISPATCHER_SKIP="a,b" → skip handlers whose basename matches a name.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
HOOKS = HOME / ".claude" / "hooks"

# Canonical handler paths.
LINT_WARNING_ENFORCER = str(HOOKS / "lint-warning-enforcer.py")
CODING_TEAM_LIFECYCLE = str(HOOKS / "coding-team-lifecycle.py")
CODESIGHT_HOOKS = str(HOOKS / "codesight-hooks.py")
CI_WATCH_ARM = str(HOOKS / "ci-watch-arm.py")
GIT_SAFETY_GUARD = str(HOOKS / "git-safety-guard.py")

# Bash PostToolUse handler chain (registration order). git-safety-guard.py and
# ci-watch-arm.py are side-effect-only and print nothing: the guard marks the
# test or lint run its PreToolUse run recorded as passed (the commit gate reads
# that), ci-watch-arm.py arms the detached CI watcher. They run after the lint
# handler, which may give context.
BASH_HANDLERS = [LINT_WARNING_ENFORCER, GIT_SAFETY_GUARD, CI_WATCH_ARM]


def _skip_names() -> set[str]:
    """Return set of handler basenames to skip (from env var)."""
    env = os.environ.get("CT_POSTTOOLUSE_DISPATCHER_SKIP", "")
    return {n.strip() for n in env.split(",") if n.strip()}


def _is_skipped(path: str, skip: set[str]) -> bool:
    return Path(path).name in skip


def _run_handler(
    cmd: list[str],
    payload: str,
    *,
    timeout: int = 30,
) -> tuple[str, str, int]:
    """Run cmd with payload on stdin. Return (raw_stdout, raw_stderr, returncode).

    Fully isolated: timeout, FileNotFoundError, OSError, and all other
    exceptions yield ("", "", 0) so the dispatcher continues. Never raises.
    """
    name = Path(cmd[-1]).name
    try:
        result = subprocess.run(
            cmd,
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return result.stdout, result.stderr, result.returncode
    except subprocess.TimeoutExpired:
        print(
            f"posttooluse-dispatcher: timeout {name} after {timeout}s",
            file=sys.stderr,
        )
        return "", "", 0
    except (FileNotFoundError, PermissionError, OSError) as exc:
        print(
            f"posttooluse-dispatcher: cannot run {name}: {exc!r}",
            file=sys.stderr,
        )
        return "", "", 0
    except Exception as exc:  # noqa: BLE001 — catch-all by design; isolation guarantee
        print(
            f"posttooluse-dispatcher: error in {name}: {exc!r}",
            file=sys.stderr,
        )
        return "", "", 0


def _classify_output(raw_stdout: str, *, handler: str = "a handler") -> tuple[str, str]:
    """Parse handler stdout into (type, content).

    Returns:
        ("block", reason_string) — handler wants to block
        ("context", text)        — handler gives text to the model
                                   (hookSpecificOutput.additionalContext)
        ("", "")                 — handler is silent or output unrecognized

    The legacy advisory, a top-level allow decision with a reason, is also
    ("", ""): Claude Code does not show it to the model on PostToolUse, so
    passing it on would deliver nothing. `handler` (a file name) is named on
    stderr so that the handler still printing it can be found.
    """
    text = raw_stdout.strip()
    if not text:
        return "", ""
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return "", ""
    if not isinstance(obj, dict):
        return "", ""
    decision = obj.get("decision", "")
    reason = obj.get("reason", "")
    if decision == "block":
        return "block", str(reason) if reason else ""
    if decision == "allow" and reason:
        print(
            f"posttooluse-dispatcher: {handler} printed a top-level allow decision with a "
            "reason: this legacy advisory shape is not delivered to the model on PostToolUse; "
            "print hookSpecificOutput.additionalContext instead (_lib.output.context)",
            file=sys.stderr,
        )
        return "", ""
    specific = obj.get("hookSpecificOutput")
    if isinstance(specific, dict):
        additional = specific.get("additionalContext")
        if isinstance(additional, str) and additional:
            return "context", additional
    return "", ""


def _run_and_emit(handlers: list[str], payload: str, skip: set[str]) -> None:
    """Run all handlers, merge outputs, emit one unified response.

    Execution order: handlers are run in registration order. All run regardless
    of each other's output (per-check isolation), unless an exit-2 block is
    encountered (which exits immediately — first such handler in run order wins).

    Priority:
      1. Exit-code 2 (mechanism b): write handler stderr to real stderr, sys.exit(2).
         First exit-2 handler wins; remaining handlers are not run.
      2. Stdout JSON block (mechanism a): emit merged block JSON, exit 0. Its
         reason carries the block reasons, then every context text.
      3. Context: merge into one additionalContext JSON, exit 0.
      4. All silent (a legacy advisory counts as silent): exit 0.
    """
    blocks: list[str] = []
    contexts: list[str] = []

    for script in handlers:
        if _is_skipped(script, skip):
            continue
        if not Path(script).exists():
            # A registered handler that is not on disk (e.g. not yet deployed) must
            # NOT wedge the session: `python3 <missing>` exits 2, which would
            # otherwise be misread below as an intentional exit-2 block. Skip it.
            print(
                f"posttooluse-dispatcher: handler not found, skipping: {Path(script).name}",
                file=sys.stderr,
            )
            continue
        stdout, stderr, rc = _run_handler([sys.executable, script], payload)
        if rc == 2:
            # Exit-2 block: propagate verbatim — first such handler wins.
            if stderr:
                sys.stderr.write(stderr)
                sys.stderr.flush()
            sys.exit(2)
        if rc != 0:
            # An exit code outside the known contract (0, 2) is otherwise
            # indistinguishable from a handler crash — name it explicitly.
            print(
                f"posttooluse-dispatcher: {Path(script).name} returned unexpected "
                f"exit code {rc} (not 0 or 2) — possible crash, not an intentional block",
                file=sys.stderr,
            )
        kind, content = _classify_output(stdout, handler=Path(script).name)
        if kind == "block":
            blocks.append(content)
        elif kind == "context":
            contexts.append(content)

    if blocks:
        # A block answer has no additionalContext of its own that is known to
        # be delivered, so the context texts ride in the reason, after the
        # block reasons: a co-firing block never drops them.
        print(json.dumps({"decision": "block", "reason": "\n\n".join(blocks + contexts)}))
        return

    if contexts:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse", "additionalContext": "\n\n".join(contexts)}}))


def main() -> None:
    if os.environ.get("CT_POSTTOOLUSE_DISPATCHER_DISABLE") == "1":
        sys.exit(0)

    skip = _skip_names()

    try:
        payload = sys.stdin.read()
    except OSError:
        payload = ""

    try:
        event = json.loads(payload) if payload else {}
    except (json.JSONDecodeError, ValueError):
        event = {}

    tool_name = event.get("tool_name", "")

    if tool_name == "Bash":
        _run_and_emit(BASH_HANDLERS, payload, skip)

    elif tool_name == "Skill":
        _run_and_emit([CODING_TEAM_LIFECYCLE], payload, skip)

    elif tool_name in ("Write", "Edit"):
        _run_and_emit([CODESIGHT_HOOKS], payload, skip)

    elif tool_name == "mcp__codesight__query":
        _run_and_emit([CODESIGHT_HOOKS], payload, skip)

    # For all other tool names: no handlers registered — exit 0 silently.


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise  # propagate explicit sys.exit() calls
    except Exception as exc:  # noqa: BLE001 — dispatcher crash must never block a session
        import traceback

        print(
            f"posttooluse-dispatcher: CRASH: {exc!r}\n{traceback.format_exc()}",
            file=sys.stderr,
        )
        sys.exit(0)
