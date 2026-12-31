#!/usr/bin/env python3
"""PostToolUse hook: enforce zero warnings from lint/typecheck commands."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _lib.event import parse_event, get_tool_name, get_command, get_tool_result
from _lib.output import context


# Commands that this hook cares about
LINT_COMMAND_PATTERNS = [
    re.compile(p) for p in [
        r'\beslint\b', r'\btsc\b', r'\bmypy\b', r'\bruff\b',
        r'\bclippy\b', r'\bcargo\s+clippy\b', r'\bpylint\b', r'\bflake8\b',
        r'\bstylelint\b', r'\bng\s+build\b', r'\bng\s+serve\b',
        r'\bwebpack\b', r'\bvite\s+build\b',
        r'\bnpm\s+run\s+(lint|build)\b', r'\byarn\s+(lint|build)\b',
        r'\bpnpm\s+run\s+(lint|build)\b',
        r'\bcargo\s+(build|check)\b',
    ]
]

# Warning patterns in output
WARNING_PATTERNS = [
    re.compile(r'(?i)\bwarning:'),
    re.compile(r'⚠'),
    re.compile(r'\bWARN\b'),
    re.compile(r'\bW\d{4}\b'),  # pylint W0612 style
    re.compile(r'\b[1-9]\d*\s+warnings?'),
]

# Lines matching these are false positives — ignore them
EXCLUSION_PATTERNS = [
    re.compile(r'\bnpm\s+warn\b'),
    re.compile(r'ExperimentalWarning'),
    re.compile(r'DeprecationWarning'),
    re.compile(r'--warn'),
    re.compile(r'warn\('),
]


def is_lint_command(command: str) -> bool:
    return any(p.search(command) for p in LINT_COMMAND_PATTERNS)


def is_excluded(line: str) -> bool:
    return any(p.search(line) for p in EXCLUSION_PATTERNS)


def has_warning(line: str) -> bool:
    return any(p.search(line) for p in WARNING_PATTERNS)


def main():
    data = parse_event()
    if not data:
        return

    if get_tool_name(data) != "Bash":
        return

    command = get_command(data)
    if not is_lint_command(command):
        return

    output = get_tool_result(data)
    if not output:
        return

    warning_lines = []
    for line in output.splitlines():
        if has_warning(line) and not is_excluded(line):
            warning_lines.append(line.strip())

    if warning_lines:
        sample = "\n".join(warning_lines[:5])
        extra = f"\n... and {len(warning_lines) - 5} more" if len(warning_lines) > 5 else ""
        context(
            "PostToolUse",
            f"You are a zero-warning engineer. Fix all {len(warning_lines)} warnings before proceeding.\n\n"
            f"Sample warnings:\n{sample}{extra}\n\n"
            "The rationalization 'only warnings, no errors' is a compliance failure, "
            "not engineering judgment. Do not rationalize warnings as acceptable."
        )
        return


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 — advisory hook: fail open, never break the session
        print(f"lint-warning-enforcer.py: crashed with {exc!r} — advisory hook, continuing", file=sys.stderr)
    sys.exit(0)
