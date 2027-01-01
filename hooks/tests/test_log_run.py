"""Tests for scripts/log-run.py — the writer of the run record.

Every test runs the real script as a subprocess, with HOME set to a temp
directory. Without that, a test that forgot `--log` would add a line to the
user's real ~/.claude/harness-metrics.jsonl.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent  # tests/ -> hooks/ -> repo
SCRIPT = REPO_ROOT / "scripts" / "log-run.py"

OLD_LINE = '{"date":"2026-06-12","project":"old","audit_exit":"cap","findings_total":4}\n'
SOURCES = ("reviewer", "fix_look", "qa", "codex")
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


def _counts(real_defect=0, real_defect_open=0, hardening_or_older=0, nit=0, false=0):
    return {
        "real_defect": real_defect,
        "real_defect_open": real_defect_open,
        "hardening_or_older": hardening_or_older,
        "nit": nit,
        "false": false,
    }


def _breakdown(**overrides):
    """Every source ran and raised nothing, except the ones given."""
    return {source: _counts() for source in SOURCES} | overrides


def _record(**overrides):
    return {
        "date": "2027-01-01",
        "project": "sample-repo",
        "task": "sample-task",
        "phases_used": ["plan", "execute", "audit", "complete"],
        "agents_dispatched": {"builder": 3, "reviewer": 2, "qa": 1},
        "findings_by_source": {
            "reviewer": _counts(real_defect=2, hardening_or_older=3, nit=4, false=1),
            "fix_look": _counts(nit=1),
            "qa": _counts(real_defect=1, hardening_or_older=1),
            "codex": "not_run",
        },
        "rework_iterations": 2,
        "build_minutes": 24,
        "review_loop_minutes": 40,
        "lines_added_build": 614,
        "lines_added_fixes": 80,
        "test_pass_first_try": True,
        "ci_pass_first_push": False,
        "second_opinion": "skipped",
        "second_opinion_outcome": "n/a",
        "elapsed_phases": {"plan": "30m", "execute": "64m"},
    } | overrides


def _with_value(path, value):
    """A good record with one value replaced; `path` is the keys joined by dots."""
    record = _record()
    *parents, last = path.split(".")
    target = record
    for key in parents:
        target = target[key]
    target[last] = value
    return record


class Runner:
    """Runs the script against a temp log that already holds one old row."""

    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.default_log = self.home / ".claude" / "harness-metrics.jsonl"
        self.input = tmp_path / "record.json"
        self.log = tmp_path / "log.jsonl"
        self.log.write_text(OLD_LINE, encoding="utf-8")

    def call(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, args)],
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(self.home)},
            timeout=30,
        )

    def add(self, record):
        """Log a record that should be accepted and return the row written."""
        self.input.write_text(json.dumps(record), encoding="utf-8")
        result = self.call(self.input, "--log", self.log)
        assert result.returncode == 0, result.stderr
        return json.loads(self.log.read_text(encoding="utf-8").splitlines()[-1])

    def refuse(self, record):
        """Log a record that should be refused and return the error text."""
        self.input.write_text(json.dumps(record), encoding="utf-8")
        result = self.call(self.input, "--log", self.log)
        assert result.returncode == 1, result.stdout + result.stderr
        assert self.log.read_text(encoding="utf-8") == OLD_LINE
        return result.stderr


@pytest.fixture
def runner(tmp_path):
    return Runner(tmp_path)


class TestAppend:
    def test_good_record_becomes_one_new_line(self, runner):
        runner.add(_record())

        lines = runner.log.read_text(encoding="utf-8").splitlines(keepends=True)
        assert len(lines) == 2
        assert lines[0] == OLD_LINE
        assert lines[1].endswith("}\n")
        assert not runner.default_log.exists()

    def test_given_values_are_written_unchanged(self, runner):
        record = _record()

        row = runner.add(record)

        agents = record.pop("agents_dispatched")
        assert {key: row[key] for key in record} == record
        assert row["agents_dispatched"] == agents | {"harden": 0, "simplify": 0, "prompt": 0}

    def test_without_log_option_writes_under_home(self, runner):
        runner.input.write_text(json.dumps(_record()), encoding="utf-8")

        result = runner.call(runner.input)

        assert result.returncode == 0, result.stderr
        assert json.loads(runner.default_log.read_text(encoding="utf-8"))["task"] == "sample-task"
        assert runner.log.read_text(encoding="utf-8") == OLD_LINE

    def test_last_line_without_newline_is_not_joined_to_the_new_one(self, runner):
        runner.log.write_text(OLD_LINE.rstrip("\n"), encoding="utf-8")

        row = runner.add(_record())

        assert row["task"] == "sample-task"
        assert runner.log.read_text(encoding="utf-8").startswith(OLD_LINE)

    def test_unusual_line_break_in_text_stays_on_one_line(self, runner):
        """bin/harness splits with str.splitlines(), which also breaks on U+2028."""
        row = runner.add(_record(task="first\u2028second"))

        assert row["task"] == "first\u2028second"
        assert len(runner.log.read_text(encoding="utf-8").splitlines()) == 2


class TestTotals:
    def test_totals_are_the_sums_of_the_breakdown(self, runner):
        row = runner.add(_record())

        assert row["findings_total"] == 13
        assert row["findings_fixed"] == 3
        assert row["findings_deferred"] == 4

    @pytest.mark.parametrize("source", SOURCES)
    def test_every_source_counts(self, runner, source):
        counts = _counts(real_defect=1, hardening_or_older=2, nit=4, false=8, real_defect_open=16)

        row = runner.add(_record(findings_by_source=_breakdown(**{source: counts})))

        assert row["findings_total"] == 31
        assert row["findings_fixed"] == 1
        assert row["findings_deferred"] == 18

    def test_defects_left_open_when_the_user_declined_are_not_fixed(self, runner):
        record = _record(
            findings_by_source=_breakdown(codex=_counts(real_defect_open=2)),
            second_opinion="ran",
            second_opinion_outcome="declined",
            rework_iterations=0,
        )

        row = runner.add(record)

        assert row["findings_total"] == 2
        assert row["findings_fixed"] == 0
        assert row["findings_deferred"] == 2
        assert row["audit_exit"] == "open"

    def test_unknown_open_count_leaves_the_fixed_count_known(self, runner):
        reviewer = _counts(real_defect=2, real_defect_open=None, hardening_or_older=3)

        row = runner.add(_record(findings_by_source=_breakdown(reviewer=reviewer)))

        assert row["findings_total"] is None
        assert row["findings_fixed"] == 2
        assert row["findings_deferred"] is None

    def test_one_unknown_outcome_makes_only_its_own_totals_unknown(self, runner):
        reviewer = _counts(real_defect=2, hardening_or_older=3, nit=None)

        row = runner.add(_record(findings_by_source=_breakdown(reviewer=reviewer)))

        assert row["findings_total"] is None
        assert row["findings_fixed"] == 2
        assert row["findings_deferred"] == 3

    def test_unknown_source_makes_every_total_unknown(self, runner):
        breakdown = _breakdown(reviewer=_counts(real_defect=2, hardening_or_older=1), codex=None)

        row = runner.add(_record(findings_by_source=breakdown))

        assert row["findings_total"] is None
        assert row["findings_fixed"] is None
        assert row["findings_deferred"] is None

    def test_source_that_did_not_run_differs_from_one_that_raised_nothing(self, runner):
        breakdown = _breakdown(codex="not_run")

        row = runner.add(_record(findings_by_source=breakdown))

        assert row["findings_total"] == 0
        assert row["findings_by_source"]["codex"] == "not_run"
        assert row["findings_by_source"]["qa"] == _counts()

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({}, "clean"),
            ({"qa": _counts(hardening_or_older=1)}, "low-only"),
            ({"qa": _counts(nit=1)}, "low-only"),
            ({"qa": _counts(false=1)}, "low-only"),
            ({"qa": _counts(real_defect=1, nit=5)}, "fixed"),
            ({"qa": _counts(real_defect_open=1)}, "open"),
            ({"qa": _counts(real_defect=3, real_defect_open=1)}, "open"),
            ({"reviewer": _counts(real_defect=3), "qa": _counts(real_defect_open=1)}, "open"),
            # A known open defect settles it, whatever the unknown part holds.
            ({"reviewer": _counts(real_defect_open=1), "codex": None}, "open"),
            ({"reviewer": _counts(real_defect=None, real_defect_open=1)}, "open"),
            # A known fixed defect settles it once no defect can be open.
            ({"reviewer": _counts(real_defect=1, nit=None)}, "fixed"),
            ({"reviewer": _counts(real_defect=1), "qa": _counts(real_defect=None)}, "fixed"),
            ({"reviewer": _counts(hardening_or_older=1, nit=None)}, "low-only"),
            # The unknown part could hold an open defect.
            ({"reviewer": _counts(real_defect=1), "codex": None}, None),
            ({"reviewer": _counts(real_defect=1, real_defect_open=None)}, None),
            ({"reviewer": _counts(nit=1, real_defect_open=None)}, None),
            ({"reviewer": _counts(real_defect_open=None)}, None),
            ({"reviewer": _counts(nit=1), "codex": None}, None),
            # The unknown part could hold a fixed defect or a smaller finding.
            ({"reviewer": _counts(real_defect=None, nit=1)}, None),
            ({"reviewer": _counts(nit=None)}, None),
        ],
    )
    def test_audit_exit(self, runner, overrides, expected):
        row = runner.add(_record(findings_by_source=_breakdown(**overrides)))

        assert row["audit_exit"] == expected

    @pytest.mark.parametrize(
        ("breakdown", "expected"),
        [
            (_breakdown(), 1),
            (dict.fromkeys(SOURCES, "not_run") | {"qa": _counts()}, 1),
            (dict.fromkeys(SOURCES, "not_run"), 0),
            (dict.fromkeys(SOURCES, "not_run") | {"reviewer": None}, None),
        ],
    )
    def test_audit_rounds(self, runner, breakdown, expected):
        row = runner.add(_record(findings_by_source=breakdown))

        assert row["audit_rounds"] == expected


class TestNullAccepted:
    @pytest.mark.parametrize(
        "path",
        [
            "agents_dispatched.builder",
            "agents_dispatched.reviewer",
            "agents_dispatched.qa",
            "findings_by_source.reviewer",
            "findings_by_source.reviewer.false",
            "findings_by_source.reviewer.real_defect_open",
            "rework_iterations",
            "build_minutes",
            "review_loop_minutes",
            "lines_added_build",
            "lines_added_fixes",
            "test_pass_first_try",
            "ci_pass_first_push",
            "elapsed_phases.plan",
        ],
    )
    def test_null_is_written_as_null(self, runner, path):
        value = runner.add(_with_value(path, None))

        for key in path.split("."):
            value = value[key]
        assert value is None


class TestRefused:
    @pytest.mark.parametrize(
        ("path", "value", "expected"),
        [
            ("date", None, "YYYY-MM-DD"),
            ("date", "1 January 2027", "YYYY-MM-DD"),
            ("date", "2027-1-1", "YYYY-MM-DD"),
            ("date", "2027-02-30", "YYYY-MM-DD"),
            ("project", None, "text"),
            ("project", " ", "text"),
            ("task", 7, "text"),
            ("phases_used", 4, "array of phase names"),
            ("phases_used", None, "array of phase names"),
            ("phases_used", "plan", "array of phase names"),
            ("phases_used", ["plan", 2], "array of phase names"),
            ("elapsed_phases", "64m", "object keyed by phase"),
            ("elapsed_phases", None, "object keyed by phase"),
            ("elapsed_phases", ["64m"], "object keyed by phase"),
            ("elapsed_phases.plan", 30, "object keyed by phase"),
            ("agents_dispatched", 6, "object"),
            ("agents_dispatched.builder", "3", "whole number"),
            ("findings_by_source", None, "object"),
            ("findings_by_source.reviewer", 4, "not_run"),
            ("findings_by_source.reviewer", "skipped", "not_run"),
            ("findings_by_source.qa.nit", "2", "whole number"),
            ("findings_by_source.qa.nit", True, "whole number"),
            ("findings_by_source.qa.nit", -1, "whole number"),
            ("findings_by_source.qa.nit", 1.5, "whole number"),
            ("rework_iterations", False, "whole number"),
            ("build_minutes", "24m", "whole number"),
            ("review_loop_minutes", float("nan"), "whole number"),
            ("lines_added_build", -3, "whole number"),
            ("lines_added_fixes", [], "whole number"),
            ("test_pass_first_try", 1, "true, false or null"),
            ("ci_pass_first_push", "true", "true, false or null"),
            ("second_opinion", "codex", "ran, skipped, unavailable or null"),
            ("second_opinion", ["ran"], "ran, skipped, unavailable or null"),
        ],
    )
    def test_wrong_value_names_the_field_and_what_it_should_be(
        self, runner, path, value, expected
    ):
        error = runner.refuse(_with_value(path, value))

        problem = next(line for line in error.splitlines() if f"{path}:" in line)
        assert expected in problem

    @pytest.mark.parametrize("field", sorted(_record()))
    def test_missing_field(self, runner, field):
        record = _record()
        del record[field]

        assert f"{field}: missing" in runner.refuse(record)

    @pytest.mark.parametrize(
        ("parent", "key"),
        [
            ("agents_dispatched", "qa"),
            ("findings_by_source", "codex"),
            ("findings_by_source.reviewer", "false"),
            ("findings_by_source.reviewer", "real_defect_open"),
        ],
    )
    def test_missing_nested_field(self, runner, parent, key):
        record = _record()
        target = record
        for name in parent.split("."):
            target = target[name]
        del target[key]

        assert f"{parent}.{key}: missing" in runner.refuse(record)

    @pytest.mark.parametrize(
        "field",
        ["findings_total", "findings_fixed", "findings_deferred", "audit_rounds", "audit_exit"],
    )
    def test_total_from_the_caller(self, runner, field):
        correct_value = runner.add(_record())[field]
        runner.log.write_text(OLD_LINE, encoding="utf-8")

        error = runner.refuse(_record(**{field: correct_value}))

        assert f"{field}: leave it out" in error

    @pytest.mark.parametrize(
        "path",
        ["build_minuts", "agents_dispatched.harden", "findings_by_source.qa.nits"],
    )
    def test_unknown_field(self, runner, path):
        assert f"{path}: not a field" in runner.refuse(_with_value(path, 1))

    def test_all_problems_are_listed_at_once(self, runner):
        error = runner.refuse(_record(date="today", rework_iterations="two", task=None))

        for field in ("date", "rework_iterations", "task"):
            assert f"{field}:" in error


class TestPhaseNames:
    """The harness-map dashboard skips a phase name it does not know, without a word."""

    @pytest.mark.parametrize("phase", PHASES)
    def test_known_name_is_accepted(self, runner, phase):
        row = runner.add(_record(phases_used=[phase], elapsed_phases={phase: "30m"}))

        assert row["phases_used"] == [phase]
        assert row["elapsed_phases"] == {phase: "30m"}

    @pytest.mark.parametrize("phase", ["planning", "execution", "review loop", "Plan", ""])
    def test_unknown_name_in_phases_used_is_refused(self, runner, phase):
        error = runner.refuse(_record(phases_used=["plan", phase]))

        problem = next(line for line in error.splitlines() if "phases_used:" in line)
        assert ", ".join(PHASES) in problem

    @pytest.mark.parametrize("phase", ["planning", "execution", "review loop", "Plan", ""])
    @pytest.mark.parametrize("elapsed", ["30m", None])
    def test_unknown_name_in_elapsed_phases_is_refused(self, runner, phase, elapsed):
        error = runner.refuse(_record(elapsed_phases={"plan": "30m", phase: elapsed}))

        problem = next(line for line in error.splitlines() if f"elapsed_phases.{phase}:" in line)
        assert ", ".join(PHASES) in problem


class TestSecondOpinion:
    @pytest.mark.parametrize(
        ("opinion", "outcome"),
        [
            ("ran", "completed-with-changes"),
            ("ran", "completed-no-changes"),
            ("ran", "declined"),
            ("ran", None),
            ("skipped", "n/a"),
            ("unavailable", "n/a"),
            (None, None),
        ],
    )
    def test_matching_outcome_is_accepted(self, runner, opinion, outcome):
        row = runner.add(_record(second_opinion=opinion, second_opinion_outcome=outcome))

        assert row["second_opinion"] == opinion
        assert row["second_opinion_outcome"] == outcome

    @pytest.mark.parametrize(
        ("opinion", "outcome", "expected"),
        [
            ("ran", "n/a", "completed-with-changes"),
            ("ran", "approved", "completed-with-changes"),
            ("skipped", "declined", '"n/a"'),
            ("unavailable", None, '"n/a"'),
            (None, "declined", "null"),
        ],
    )
    def test_other_outcome_is_refused(self, runner, opinion, outcome, expected):
        error = runner.refuse(_record(second_opinion=opinion, second_opinion_outcome=outcome))

        problem = next(line for line in error.splitlines() if "second_opinion_outcome:" in line)
        assert expected in problem


class TestUnusableFiles:
    @pytest.mark.parametrize("content", ["", "{'date': 1}", "[]", "null"])
    def test_input_that_is_not_a_json_object(self, runner, content):
        runner.input.write_text(content, encoding="utf-8")

        result = runner.call(runner.input, "--log", runner.log)

        assert result.returncode == 1
        assert "JSON" in result.stderr
        assert "Traceback" not in result.stderr
        assert runner.log.read_text(encoding="utf-8") == OLD_LINE

    def test_input_file_that_does_not_exist(self, runner, tmp_path):
        missing = tmp_path / "missing.json"

        result = runner.call(missing, "--log", runner.log)

        assert result.returncode == 1
        assert str(missing) in result.stderr
        assert "Traceback" not in result.stderr

    def test_log_that_cannot_be_written(self, runner, tmp_path):
        runner.input.write_text(json.dumps(_record()), encoding="utf-8")
        log = tmp_path / "no-such-directory" / "log.jsonl"

        result = runner.call(runner.input, "--log", log)

        assert result.returncode == 1
        assert str(log) in result.stderr
        assert "Traceback" not in result.stderr
