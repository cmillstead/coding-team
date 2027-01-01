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
    # A count above zero. The digit may follow a letter or a colour code
    # ("x3 warnings", "\x1b[33m3 warnings"), and may be comma-grouped
    # ("1,000 warnings"); it may not continue a number ("10" is not "0",
    # "1.0 warnings" is not a count).
    re.compile(r'(?<![\d.,])[1-9][\d,]*\s+warnings?'),
]

# Sample lines come from command output: at most this many are quoted, and
# each is cut to this many characters, so one huge line cannot flood the
# context given to the model.
MAX_SAMPLE_LINES = 5
MAX_SAMPLE_LINE_CHARS = 300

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
        sample = "\n".join(
            line if len(line) <= MAX_SAMPLE_LINE_CHARS else line[:MAX_SAMPLE_LINE_CHARS] + "…"
            for line in warning_lines[:MAX_SAMPLE_LINES]
        )
        hidden = len(warning_lines) - MAX_SAMPLE_LINES
        extra = f"\n... and {hidden} more" if hidden > 0 else ""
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
