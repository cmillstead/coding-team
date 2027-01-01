#!/usr/bin/env python3
"""Check one run record and add it to the harness metrics log.

Reads a JSON file, checks every field, works out the totals, and appends one
line to ~/.claude/harness-metrics.jsonl. How to fill the file is described in
phases/completion.md, section "Harness Metrics Capture".

Usage:
  python3 scripts/log-run.py <record.json> [--log <path>]

The totals (DERIVED below) come from `findings_by_source`, so they cannot
disagree with it, and a record that brings its own is refused. Each source is
one of:
  - an object with a count per outcome: it ran; all zeros means it raised nothing
  - "not_run": it did not run, so it adds nothing to the totals
  - null: unknown, so every total that needs it is null too

The readers are ~/.claude/bin/harness and ~/.claude/bin/harness_pulse.py. Keep
the names and types of the fields they read: harness_pulse.py calls int() on
the three totals and crashes on other text.

Exit code 0 = the line was added. Exit code 1 = nothing was written, and stderr
lists every wrong field.
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_LOG = "~/.claude/harness-metrics.jsonl"

SOURCES = ("reviewer", "fix_look", "qa", "codex")
# The triage outcomes of phases/audit-loop.md, plus findings that were wrong. A
# real defect counts once: as real_defect if it was fixed, as real_defect_open if not.
OUTCOMES = ("real_defect", "real_defect_open", "hardening_or_older", "nit", "false")
NOT_RUN = "not_run"

# The harness-map dashboard reads these names (PHASE_ALIAS in its render_html.py)
# and skips any other name without a word, so a run with other names would show no
# phase activity. It does not know "dialogue" either; an older row uses that one.
PHASES = (
    "dialogue",
    "design",
    "spec",
    "plan",
    "execute",
    "audit",
    "post-exec-review",
    "complete",
)

AGENTS = ("builder", "reviewer", "qa")
# These agents no longer exist. Older rows count them, so new rows say 0.
RETIRED_AGENTS = ("harden", "simplify", "prompt")

DERIVED = ("audit_rounds", "audit_exit", "findings_total", "findings_fixed", "findings_deferred")

RAN_OUTCOMES = ("completed-with-changes", "completed-no-changes", "declined", None)


def is_count(value):
    # type() and not isinstance(): True is an int to isinstance().
    return value is None or (type(value) is int and value >= 0)


def is_bool(value):
    return value is None or isinstance(value, bool)


def is_text(value):
    return isinstance(value, str) and bool(value.strip())


def is_date(value):
    if not isinstance(value, str):
        return False
    try:
        # The comparison refuses 2027-1-1, which would sort wrongly as text.
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat() == value
    except ValueError:
        return False


def is_phase_list(value):
    return isinstance(value, list) and all(phase in PHASES for phase in value)


def is_second_opinion(value):
    return value in ("ran", "skipped", "unavailable", None)


COUNT = (is_count, "a whole number, 0 or more, or null if unknown")
BOOL = (is_bool, "true, false or null")
TEXT = (is_text, "text that is not empty")

PLAIN_FIELDS = {
    "date": (is_date, "a date written as YYYY-MM-DD"),
    "project": TEXT,
    "task": TEXT,
    "phases_used": (is_phase_list, f"an array of phase names, each one of: {', '.join(PHASES)}"),
    "rework_iterations": COUNT,
    "build_minutes": COUNT,
    "review_loop_minutes": COUNT,
    "lines_added_build": COUNT,
    "lines_added_fixes": COUNT,
    "test_pass_first_try": BOOL,
    "ci_pass_first_push": BOOL,
    "second_opinion": (is_second_opinion, "ran, skipped, unavailable or null"),
}
ELAPSED_EXPECTED = 'an object keyed by phase, with text or null, such as {"plan": "30m"}'
NESTED_FIELDS = ("agents_dispatched", "findings_by_source", "elapsed_phases")
SECOND_OPINION_OUTCOME = "second_opinion_outcome"
FIELDS = (*PLAIN_FIELDS, *NESTED_FIELDS, SECOND_OPINION_OUTCOME)


def wrong(name, value, expected):
    return f"{name}: is {json.dumps(value)}, should be {expected}"


def check_keys(value, keys, prefix=""):
    """Report keys that are missing from an object or do not belong in it."""
    problems = [
        f"{prefix}{key}: missing; every field is needed, and an unknown number is null"
        for key in keys
        if key not in value
    ]
    for key in value:
        if key in keys:
            continue
        if not prefix and key in DERIVED:
            problems.append(f"{key}: leave it out; it is worked out from findings_by_source")
        else:
            problems.append(f"{prefix}{key}: not a field; expected only {', '.join(keys)}")
    return problems


def check_counts(name, value, keys, expected):
    """Check an object that holds one count per key."""
    if not isinstance(value, dict):
        return [wrong(name, value, expected)]
    valid, count_expected = COUNT
    problems = check_keys(value, keys, f"{name}.")
    problems += [
        wrong(f"{name}.{key}", value[key], count_expected)
        for key in keys
        if key in value and not valid(value[key])
    ]
    return problems


def check_findings(breakdown):
    name = "findings_by_source"
    if not isinstance(breakdown, dict):
        return [wrong(name, breakdown, f"an object with {', '.join(SOURCES)}")]
    problems = check_keys(breakdown, SOURCES, f"{name}.")
    expected = f'an object with {", ".join(OUTCOMES)}, or "{NOT_RUN}", or null if unknown'
    for source in SOURCES:
        value = breakdown.get(source)
        if value is not None and value != NOT_RUN:
            problems += check_counts(f"{name}.{source}", value, OUTCOMES, expected)
    return problems


def check_elapsed(phases):
    name = "elapsed_phases"
    if not isinstance(phases, dict):
        return [wrong(name, phases, ELAPSED_EXPECTED)]
    problems = [
        f"{name}.{phase}: not a phase name; expected only {', '.join(PHASES)}"
        for phase in phases
        if phase not in PHASES
    ]
    problems += [
        wrong(f"{name}.{phase}", value, f"text or null ({name} is {ELAPSED_EXPECTED})")
        for phase, value in phases.items()
        if value is not None and not is_text(value)
    ]
    return problems


def check_second_opinion_outcome(opinion, outcome):
    if opinion == "ran":
        allowed = RAN_OUTCOMES
    elif opinion is None:
        allowed = (None,)
    else:
        allowed = ("n/a",)
    if outcome in allowed:
        return []
    values = " or ".join(json.dumps(value) for value in allowed)
    expected = f"{values} when second_opinion is {json.dumps(opinion)}"
    return [wrong(SECOND_OPINION_OUTCOME, outcome, expected)]


def find_problems(record):
    """Return one line per wrong field. An empty list means the record is good."""
    if not isinstance(record, dict):
        return ["the file should hold one JSON object"]
    problems = check_keys(record, FIELDS)
    for name, (valid, expected) in PLAIN_FIELDS.items():
        if name in record and not valid(record[name]):
            problems.append(wrong(name, record[name], expected))
    if "agents_dispatched" in record:
        expected = f"an object with {', '.join(AGENTS)}"
        problems += check_counts(
            "agents_dispatched", record["agents_dispatched"], AGENTS, expected
        )
    if "findings_by_source" in record:
        problems += check_findings(record["findings_by_source"])
    if "elapsed_phases" in record:
        problems += check_elapsed(record["elapsed_phases"])
    opinion = record.get("second_opinion")
    if SECOND_OPINION_OUTCOME in record and is_second_opinion(opinion):
        problems += check_second_opinion_outcome(opinion, record[SECOND_OPINION_OUTCOME])
    return problems


def work_out_totals(breakdown):
    """Return the DERIVED fields. What cannot be known exactly is null."""
    unknown = dict.fromkeys(OUTCOMES)
    ran = [unknown if value is None else value for value in breakdown.values() if value != NOT_RUN]

    def add_up(*outcomes):
        counts = [source[outcome] for source in ran for outcome in outcomes]
        return None if None in counts else sum(counts)

    def any_known(*outcomes):
        return any(source[outcome] for source in ran for outcome in outcomes)

    total = add_up(*OUTCOMES)
    fixed = add_up("real_defect")

    # One open defect settles it. Without one, an unknown open count could still
    # turn any other value into "open", so then nothing is certain.
    if any_known("real_defect_open"):
        audit_exit = "open"
    elif add_up("real_defect_open") is None:
        audit_exit = None
    elif any_known("real_defect"):
        audit_exit = "fixed"
    elif fixed == 0 and any_known(*OUTCOMES):
        audit_exit = "low-only"
    elif total == 0:
        audit_exit = "clean"
    else:
        audit_exit = None

    if any(isinstance(value, dict) for value in breakdown.values()):
        audit_rounds = 1
    elif None in breakdown.values():
        audit_rounds = None
    else:
        audit_rounds = 0

    return {
        "audit_rounds": audit_rounds,
        "audit_exit": audit_exit,
        "findings_total": total,
        "findings_fixed": fixed,
        "findings_deferred": add_up("real_defect_open", "hardening_or_older"),
    }


def build_row(record):
    agents = record["agents_dispatched"] | dict.fromkeys(RETIRED_AGENTS, 0)
    return record | {"agents_dispatched": agents} | work_out_totals(record["findings_by_source"])


def append_line(log_path, line):
    """Append one line, also when the last line in the log has no newline."""
    with log_path.open("ab+") as log:
        if log.tell() > 0:
            log.seek(-1, os.SEEK_END)
            if log.read(1) != b"\n":
                line = f"\n{line}"
        log.write(f"{line}\n".encode())


def stop(message):
    sys.exit(f"log-run.py: nothing was written. {message}")


def main():
    parser = argparse.ArgumentParser(
        description="Check one run record and add it to the harness metrics log."
    )
    parser.add_argument("record", type=Path, help="JSON file that holds the record")
    parser.add_argument(
        "--log", default=DEFAULT_LOG, help=f"log file to append to (default: {DEFAULT_LOG})"
    )
    args = parser.parse_args()
    log_path = Path(args.log).expanduser()

    try:
        record = json.loads(args.record.read_text(encoding="utf-8"))
    except OSError as error:
        stop(f"Cannot read {args.record}: {error.strerror}. Give the path of the record file.")
    except ValueError as error:
        stop(f"{args.record} is not valid JSON: {error}. Correct it and run this again.")

    problems = find_problems(record)
    if problems:
        listed = "\n".join(f"  - {problem}" for problem in problems)
        stop(f"Correct these in {args.record} and run this again:\n{listed}")

    # json.dumps escapes non-ASCII by default, and that matters here: readers
    # that use str.splitlines() would break a line at a raw U+2028.
    line = json.dumps(build_row(record))
    try:
        append_line(log_path, line)
    except OSError as error:
        stop(f"Cannot write to {log_path}: {error.strerror}. Check that its directory exists.")

    print(f"log-run.py: added to {log_path}\n{line}")


if __name__ == "__main__":
    main()
