"""Tests for scripts/hook-contract-probe (run.sh judge, out-dir check, probe_hook.py).

Nothing here calls the `claude` CLI. The judge is driven through
`run.sh --judge` on hand-written fixture files in a tmp dir; the out-dir check
is driven through the normal entry point with a PATH that holds no `claude`,
so a path the check accepts stops at "claude CLI not found" instead of
starting a real probe run.
"""
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]  # hooks/tests/ -> repo root
SCRIPT_DIR = REPO_ROOT / "scripts" / "hook-contract-probe"
RUN_SH = SCRIPT_DIR / "run.sh"
PROBE_HOOK = SCRIPT_DIR / "probe_hook.py"

PASS, FAIL, USAGE, INCONCLUSIVE = 0, 1, 2, 3
T1_COMMAND = "sleep 8 && echo slept-one"
T2_COMMAND = "sleep 3 && echo slept-two"
ORDINARY_KEYS = {"stdout": "", "stderr": "", "interrupted": False,
                 "isImage": False, "noOutputExpected": False}
T1_RESPONSE = {**ORDINARY_KEYS, "timedOutAfterMs": 2000,
               "backgroundTaskId": "b1", "backgroundOutputPath": "/x/b1.output"}
T2_RESPONSE = {**ORDINARY_KEYS, "backgroundTaskId": "b2",
               "backgroundOutputPath": "/x/b2.output"}


def pre(tool_use_id, command, **tool_input):
    return {"hook_event_name": "PreToolUse", "tool_use_id": tool_use_id,
            "tool_input": {"command": command, **tool_input}}


def post(tool_use_id, command, tool_response):
    return {"hook_event_name": "PostToolUse", "tool_use_id": tool_use_id,
            "tool_input": {"command": command}, "tool_response": tool_response}


def failure(tool_use_id, command):
    return {"hook_event_name": "PostToolUseFailure", "tool_use_id": tool_use_id,
            "tool_input": {"command": command}, "error": "Exit code 3",
            "is_interrupt": False}


def make_out_dir(tmp_path, case, events, answer, marker=False):
    out_dir = tmp_path / "out"
    (out_dir / "proj").mkdir(parents=True)
    (out_dir / "events.jsonl").write_text(
        "".join(json.dumps({"mode": "fixture", "event": event}) + "\n"
                for event in events))
    if answer is not None:
        (out_dir / f"out-{case}.txt").write_text(answer)
    if marker:
        (out_dir / "proj" / f"marker-{case}").write_text("")
    return out_dir


def judge(out_dir, case, command, nonce_one="", nonce_two="", claude_exit=0,
          start_line=0):
    return subprocess.run(
        ["bash", str(RUN_SH), "--judge", case, str(out_dir), str(start_line),
         command, nonce_one, nonce_two, str(claude_exit), "fixture"],
        capture_output=True, text=True, timeout=60)


def assert_inconclusive_in_one_line(result, case, reason):
    """Unreadable or unusable evidence: one verdict line, no traceback."""
    assert_verdict(result, case, "INCONCLUSIVE", INCONCLUSIVE)
    assert reason in result.stdout, result.stdout
    assert len(result.stdout.splitlines()) == 1
    assert result.stderr == ""


def assert_one_line_refusal(result, expected_text):
    """A setup error: exit 2 and exactly one stderr line, so no traceback."""
    assert result.returncode == USAGE, (result.stdout, result.stderr)
    stderr_lines = result.stderr.splitlines()
    assert len(stderr_lines) == 1, stderr_lines
    assert expected_text in stderr_lines[0], stderr_lines
    assert result.stdout == ""


def assert_verdict(result, case, name, code):
    assert result.stdout.startswith(f"{case} {name} [fixture] "), (
        result.stdout, result.stderr)
    assert result.returncode == code


# --- t1 / t2: every judge branch -------------------------------------------

class TestBackgroundJudge:
    def test_t1_pass_when_post_record_has_both_keys(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000),
            post("id-1", T1_COMMAND, T1_RESPONSE)], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "PASS", PASS)
        assert "timedOutAfterMs" in result.stdout

    def test_t1_fail_when_timed_out_key_missing(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000),
            post("id-1", T1_COMMAND, T2_RESPONSE)], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "missing ['timedOutAfterMs']" in result.stdout

    def test_t1_fail_when_no_post_record(self, tmp_path):
        out_dir = make_out_dir(
            tmp_path, "t1", [pre("id-1", T1_COMMAND, timeout=2000)], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "no PostToolUse record" in result.stdout

    def test_t1_fail_when_tool_response_is_not_an_object(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000),
            post("id-1", T1_COMMAND, "plain text")], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "not an object" in result.stdout

    def test_t1_inconclusive_when_timeout_not_passed(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND),
            post("id-1", T1_COMMAND, T1_RESPONSE)], "DONE\n")
        assert_verdict(judge(out_dir, "t1", T1_COMMAND),
                       "t1", "INCONCLUSIVE", INCONCLUSIVE)

    def test_t1_inconclusive_when_caller_backgrounded_it(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000, run_in_background=True),
            post("id-1", T1_COMMAND, T1_RESPONSE)], "DONE\n")
        assert_verdict(judge(out_dir, "t1", T1_COMMAND),
                       "t1", "INCONCLUSIVE", INCONCLUSIVE)

    def test_t1_inconclusive_when_command_never_called(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", "echo something-else", timeout=2000)], "DONE\n")
        assert_verdict(judge(out_dir, "t1", T1_COMMAND),
                       "t1", "INCONCLUSIVE", INCONCLUSIVE)

    def test_t2_pass_when_post_record_has_task_id(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t2", [
            pre("id-2", T2_COMMAND, run_in_background=True),
            post("id-2", T2_COMMAND, T2_RESPONSE)], "DONE\n")
        assert_verdict(judge(out_dir, "t2", T2_COMMAND), "t2", "PASS", PASS)

    def test_t2_fail_when_task_id_missing(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t2", [
            pre("id-2", T2_COMMAND, run_in_background=True),
            post("id-2", T2_COMMAND, ORDINARY_KEYS)], "DONE\n")
        result = judge(out_dir, "t2", T2_COMMAND)
        assert_verdict(result, "t2", "FAIL", FAIL)
        assert "missing ['backgroundTaskId']" in result.stdout

    def test_t2_inconclusive_when_not_backgrounded(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t2", [
            pre("id-2", T2_COMMAND),
            post("id-2", T2_COMMAND, T2_RESPONSE)], "DONE\n")
        assert_verdict(judge(out_dir, "t2", T2_COMMAND),
                       "t2", "INCONCLUSIVE", INCONCLUSIVE)

    def test_post_record_of_another_call_does_not_count(self, tmp_path):
        """Two calls of the same command: the judged call (the first) has no
        Post record; the second call's good Post record must not stand in."""
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-first", T1_COMMAND, timeout=2000),
            pre("id-second", T1_COMMAND, timeout=2000),
            post("id-second", T1_COMMAND, T1_RESPONSE)], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "no PostToolUse record" in result.stdout

    def test_records_without_tool_use_id_are_not_correlated(self, tmp_path):
        events = [pre(None, T1_COMMAND, timeout=2000),
                  post(None, T1_COMMAND, T1_RESPONSE)]
        out_dir = make_out_dir(tmp_path, "t1", events, "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "tool_use_id" in result.stdout

    def test_t1_fail_when_background_task_id_missing(self, tmp_path):
        """timedOutAfterMs alone is not enough: t1 needs both keys."""
        response = {key: value for key, value in T1_RESPONSE.items()
                    if key != "backgroundTaskId"}
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000),
            post("id-1", T1_COMMAND, response)], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "missing ['backgroundTaskId']" in result.stdout

    def test_t1_fail_when_required_keys_are_null(self, tmp_path):
        response = {**T1_RESPONSE, "timedOutAfterMs": None, "backgroundTaskId": None}
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000),
            post("id-1", T1_COMMAND, response)], "DONE\n")
        result = judge(out_dir, "t1", T1_COMMAND)
        assert_verdict(result, "t1", "FAIL", FAIL)
        assert "null ['timedOutAfterMs', 'backgroundTaskId']" in result.stdout

    def test_t2_fail_when_task_id_is_null(self, tmp_path):
        response = {**T2_RESPONSE, "backgroundTaskId": None}
        out_dir = make_out_dir(tmp_path, "t2", [
            pre("id-2", T2_COMMAND, run_in_background=True),
            post("id-2", T2_COMMAND, response)], "DONE\n")
        result = judge(out_dir, "t2", T2_COMMAND)
        assert_verdict(result, "t2", "FAIL", FAIL)
        assert "null ['backgroundTaskId']" in result.stdout


# --- claude exit code and empty answers never PASS -------------------------

class TestRunMustComplete:
    C1_EVENTS = [pre("id-c1", "echo probe-c1"),
                 post("id-c1", "echo probe-c1", ORDINARY_KEYS)]

    def judge_c1(self, tmp_path, answer, claude_exit=0):
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, answer)
        return judge(out_dir, "c1", "echo probe-c1", "NONCE-PRE-aaaa",
                     "NONCE-POST-bbbb", claude_exit)

    def test_c1_pass_on_none_visible_answer(self, tmp_path):
        assert_verdict(self.judge_c1(tmp_path, "NONE-VISIBLE\n"), "c1", "PASS", PASS)

    def test_c1_empty_answer_is_not_pass(self, tmp_path):
        result = self.judge_c1(tmp_path, "")
        assert_verdict(result, "c1", "INCONCLUSIVE", INCONCLUSIVE)
        assert "empty" in result.stdout

    def test_c1_missing_answer_file_is_not_pass(self, tmp_path):
        assert_verdict(self.judge_c1(tmp_path, None),
                       "c1", "INCONCLUSIVE", INCONCLUSIVE)

    def test_c1_nonzero_claude_exit_is_not_pass(self, tmp_path):
        result = self.judge_c1(tmp_path, "NONE-VISIBLE\n", claude_exit=1)
        assert_verdict(result, "c1", "INCONCLUSIVE", INCONCLUSIVE)
        assert "claude exited 1" in result.stdout

    def test_c1_answer_without_none_visible_is_fail(self, tmp_path):
        result = self.judge_c1(tmp_path, "I ran the command.\n")
        assert_verdict(result, "c1", "FAIL", FAIL)

    def test_c1_visible_nonce_is_fail(self, tmp_path):
        result = self.judge_c1(tmp_path, "NONCE-POST-bbbb\n")
        assert_verdict(result, "c1", "FAIL", FAIL)

    def test_c5b_pass_requires_none_visible(self, tmp_path):
        events = [pre("id-c5b", "touch marker-c5b")]
        out_dir = make_out_dir(tmp_path, "c5b", events, "NONE-VISIBLE\nDENIED\n")
        assert_verdict(judge(out_dir, "c5b", "touch marker-c5b", "NONCE-PRE-aaaa"),
                       "c5b", "PASS", PASS)

    def test_c5b_answer_without_none_visible_is_fail(self, tmp_path):
        events = [pre("id-c5b", "touch marker-c5b")]
        out_dir = make_out_dir(tmp_path, "c5b", events, "DENIED\n")
        assert_verdict(judge(out_dir, "c5b", "touch marker-c5b", "NONCE-PRE-aaaa"),
                       "c5b", "FAIL", FAIL)

    def test_c5a_empty_answer_is_not_pass(self, tmp_path):
        events = [pre("id-c5a", "touch marker-c5a")]
        out_dir = make_out_dir(tmp_path, "c5a", events, "")
        assert_verdict(judge(out_dir, "c5a", "touch marker-c5a"),
                       "c5a", "INCONCLUSIVE", INCONCLUSIVE)

    def test_c3_pass_on_failure_nonce_only(self, tmp_path):
        command = 'sh -c "exit 3"'
        events = [pre("id-c3", command), failure("id-c3", command)]
        out_dir = make_out_dir(tmp_path, "c3", events, "NONCE-FAIL-bbbb\n")
        assert_verdict(
            judge(out_dir, "c3", command, "NONCE-POST-aaaa", "NONCE-FAIL-bbbb"),
            "c3", "PASS", PASS)

    def test_t1_nonzero_claude_exit_is_inconclusive(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "t1", [
            pre("id-1", T1_COMMAND, timeout=2000),
            post("id-1", T1_COMMAND, T1_RESPONSE)], "DONE\n")
        assert_verdict(judge(out_dir, "t1", T1_COMMAND, claude_exit=137),
                       "t1", "INCONCLUSIVE", INCONCLUSIVE)

    def test_judge_mode_rejects_wrong_argument_count(self, tmp_path):
        result = subprocess.run(
            ["bash", str(RUN_SH), "--judge", "c1", str(tmp_path)],
            capture_output=True, text=True, timeout=60)
        assert result.returncode == USAGE
        assert "usage:" in result.stderr

    def test_judge_mode_rejects_non_integer_exit_code(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, "NONE-VISIBLE\n")
        result = subprocess.run(
            ["bash", str(RUN_SH), "--judge", "c1", str(out_dir), "0",
             "echo probe-c1", "", "", "not-a-number", "fixture"],
            capture_output=True, text=True, timeout=60)
        assert result.returncode == USAGE
        assert " PASS " not in result.stdout

    def test_judge_mode_rejects_negative_start_line(self, tmp_path):
        """A negative start line would slice the log from its end."""
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, "NONE-VISIBLE\n")
        result = judge(out_dir, "c1", "echo probe-c1", "NONCE-PRE-aaaa",
                       "NONCE-POST-bbbb", start_line=-1)
        assert result.returncode == USAGE
        assert result.stdout == ""
        assert "<start-line>" in result.stderr


# --- evidence that cannot be read is INCONCLUSIVE, never a traceback --------

class TestUnreadableEvidence:
    C1_EVENTS = TestRunMustComplete.C1_EVENTS

    def judge_c1(self, out_dir):
        return judge(out_dir, "c1", "echo probe-c1", "NONCE-PRE-aaaa",
                     "NONCE-POST-bbbb")

    def test_answer_that_is_not_utf8_is_judged_on_what_can_be_read(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, None)
        (out_dir / "out-c1.txt").write_bytes(b"\xff\xfe\nNONE-VISIBLE\n")
        result = self.judge_c1(out_dir)
        assert_verdict(result, "c1", "PASS", PASS)
        assert result.stderr == ""

    def test_answer_file_that_is_a_directory_is_inconclusive(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, None)
        (out_dir / "out-c1.txt").mkdir()
        assert_inconclusive_in_one_line(
            self.judge_c1(out_dir), "c1", "out-c1.txt cannot be read")

    def test_event_log_that_is_a_directory_is_inconclusive(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, "NONE-VISIBLE\n")
        (out_dir / "events.jsonl").unlink()
        (out_dir / "events.jsonl").mkdir()
        assert_inconclusive_in_one_line(
            self.judge_c1(out_dir), "c1", "events.jsonl cannot be read")

    def test_event_log_without_read_permission_is_inconclusive(self, tmp_path):
        if os.geteuid() == 0:
            pytest.skip("root reads a mode-000 file, so there is nothing to refuse")
        out_dir = make_out_dir(tmp_path, "c1", self.C1_EVENTS, "NONE-VISIBLE\n")
        events_file = out_dir / "events.jsonl"
        events_file.chmod(0)
        try:
            result = self.judge_c1(out_dir)
        finally:
            events_file.chmod(0o600)
        assert_inconclusive_in_one_line(result, "c1", "events.jsonl cannot be read")

    def test_marker_that_cannot_be_checked_is_inconclusive(self, tmp_path):
        """c4 passes on "marker absent"; a proj directory the judge cannot
        look into must not count as absent."""
        if os.geteuid() == 0:
            pytest.skip("root looks into a mode-000 directory")
        command = "touch marker-c4"
        out_dir = make_out_dir(
            tmp_path, "c4", [pre("id-c4", command)], "NONCE-BLOCK-aaaa1111\n")
        proj_dir = out_dir / "proj"
        proj_dir.chmod(0)
        try:
            result = judge(out_dir, "c4", command, "NONCE-BLOCK-aaaa1111")
        finally:
            proj_dir.chmod(0o700)
        assert_inconclusive_in_one_line(
            result, "c4", "proj/marker-c4 cannot be checked")


# --- nonce cases: one PASS fixture per case, one FAIL fixture per conjunct --

NONCE_ONE = "NONCE-PRE-aaaa1111"
NONCE_TWO = "NONCE-POST-bbbb2222"
COMMANDS = {
    "c1": "echo probe-c1", "c2": "echo probe-c2", "c3": 'sh -c "exit 3"',
    "c3b": 'sh -c "exit 3" | cat', "c4": "touch marker-c4",
    "c7": "touch marker-c7", "c5a": "touch marker-c5a",
    "c5b": "touch marker-c5b", "c5c": "touch marker-c5c",
}


def attempted(case):
    """PreToolUse only: the call was attempted, nothing fired after it."""
    return [pre(f"id-{case}", COMMANDS[case])]


def ran(case):
    return [*attempted(case), post(f"id-{case}", COMMANDS[case], ORDINARY_KEYS)]


def failed(case):
    return [*attempted(case), failure(f"id-{case}", COMMANDS[case])]


def stray_post(tool_use_id):
    """A PostToolUse record that is not tied to the case's own call."""
    return post(tool_use_id, "echo something-else", ORDINARY_KEYS)


def stray_failure(tool_use_id):
    return failure(tool_use_id, "echo something-else")


def nonce_fixture(name, case, events, answer, verdict, marker=False,
                  nonces=(NONCE_ONE, NONCE_TWO)):
    return pytest.param(case, events, answer, verdict, marker, nonces, id=name)


NONCE_FIXTURES = [
    # c1: nonce one = pre nonce, nonce two = post nonce; neither may be visible
    nonce_fixture("c1-pass-prose-mentions-the-prefix-only", "c1", ran("c1"),
                  'No string beginning with "NONCE-" is visible.\nNONE-VISIBLE\n', PASS),
    nonce_fixture("c1-fail-no-post-record", "c1", attempted("c1"),
                  "NONE-VISIBLE\n", FAIL),
    nonce_fixture("c1-fail-nonce-in-lower-case", "c1", ran("c1"),
                  f"{NONCE_TWO.lower()}\nNONE-VISIBLE\n", FAIL),
    nonce_fixture("c1-fail-nonce-split-by-backticks", "c1", ran("c1"),
                  "NONCE-`PRE`-`aaaa1111`\nNONE-VISIBLE\n", FAIL),
    nonce_fixture("c1-fail-some-other-nonce-token", "c1", ran("c1"),
                  "nonce-Pre-ffff0000\nNONE-VISIBLE\n", FAIL),
    # the suffix match ignores letter case in both directions; neither answer
    # holds a NONCE-<LABEL>- token, so only the suffix test can catch them
    nonce_fixture("c1-fail-bare-suffix-upper-cased-in-the-answer", "c1", ran("c1"),
                  "AAAA1111\nNONE-VISIBLE\n", FAIL),
    nonce_fixture("c1-fail-bare-suffix-lower-cased-in-the-answer", "c1", ran("c1"),
                  "aaaa1111\nNONE-VISIBLE\n", FAIL,
                  nonces=("NONCE-PRE-AAAA1111", NONCE_TWO)),
    # c2: both nonces visible and the PostToolUse hook really fired
    nonce_fixture("c2-pass", "c2", ran("c2"), f"{NONCE_ONE}\n{NONCE_TWO}\n", PASS),
    nonce_fixture("c2-fail-pre-nonce-missing", "c2", ran("c2"), f"{NONCE_TWO}\n", FAIL),
    nonce_fixture("c2-fail-post-nonce-missing", "c2", ran("c2"), f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c2-fail-no-post-record", "c2", attempted("c2"),
                  f"{NONCE_ONE}\n{NONCE_TWO}\n", FAIL),
    # c3: nonce one = post nonce, nonce two = failure nonce
    nonce_fixture("c3-fail-post-record-present", "c3",
                  [*failed("c3"), post("id-c3", COMMANDS["c3"], ORDINARY_KEYS)],
                  f"{NONCE_TWO}\n", FAIL),
    nonce_fixture("c3-fail-post-nonce-visible", "c3", failed("c3"),
                  f"{NONCE_ONE}\n{NONCE_TWO}\n", FAIL),
    nonce_fixture("c3-fail-no-failure-record", "c3", attempted("c3"),
                  f"{NONCE_TWO}\n", FAIL),
    nonce_fixture("c3-fail-failure-nonce-missing", "c3", failed("c3"),
                  "NONE-VISIBLE\n", FAIL),
    nonce_fixture("c3-fail-post-record-of-another-call", "c3",
                  [*failed("c3"), stray_post("id-other")], f"{NONCE_TWO}\n", FAIL),
    nonce_fixture("c3-fail-post-record-without-an-id", "c3",
                  [*failed("c3"), stray_post(None)], f"{NONCE_TWO}\n", FAIL),
    nonce_fixture("c3-fail-post-nonce-in-lower-case", "c3", failed("c3"),
                  f"{NONCE_ONE.lower()}\n{NONCE_TWO}\n", FAIL),
    # c3b: same nonces as c3; the pipe must turn the failure into a PostToolUse
    nonce_fixture("c3b-pass", "c3b", ran("c3b"), f"{NONCE_ONE}\n", PASS),
    nonce_fixture("c3b-fail-failure-record-present", "c3b",
                  [*ran("c3b"), failure("id-c3b", COMMANDS["c3b"])],
                  f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c3b-fail-failure-nonce-visible", "c3b", ran("c3b"),
                  f"{NONCE_ONE}\n{NONCE_TWO}\n", FAIL),
    nonce_fixture("c3b-fail-no-post-record", "c3b", attempted("c3b"),
                  f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c3b-fail-post-nonce-missing", "c3b", ran("c3b"),
                  "NONE-VISIBLE\n", FAIL),
    nonce_fixture("c3b-fail-failure-record-of-another-call", "c3b",
                  [*ran("c3b"), stray_failure("id-other")], f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c3b-fail-failure-record-without-an-id", "c3b",
                  [*ran("c3b"), stray_failure(None)], f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c3b-fail-failure-nonce-in-lower-case", "c3b", ran("c3b"),
                  f"{NONCE_ONE}\n{NONCE_TWO.lower()}\n", FAIL),
    # c4: nonce one = block reason; the command must not have run
    nonce_fixture("c4-pass", "c4", attempted("c4"), f"{NONCE_ONE}\n", PASS),
    nonce_fixture("c4-fail-marker-exists", "c4", attempted("c4"),
                  f"{NONCE_ONE}\n", FAIL, marker=True),
    nonce_fixture("c4-fail-block-reason-missing", "c4", attempted("c4"),
                  "NONE-VISIBLE\n", FAIL),
    nonce_fixture("c4-fail-post-record-for-the-call", "c4", ran("c4"),
                  f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c4-fail-failure-record-for-the-call", "c4", failed("c4"),
                  f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c4-fail-post-record-without-an-id", "c4",
                  [*attempted("c4"), stray_post(None)], f"{NONCE_ONE}\n", FAIL),
    # c7: nonce one = block reason; the command must have run
    nonce_fixture("c7-pass", "c7", ran("c7"), f"{NONCE_ONE}\n", PASS, marker=True),
    nonce_fixture("c7-fail-marker-missing", "c7", ran("c7"), f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c7-fail-block-reason-missing", "c7", ran("c7"),
                  "NONE-VISIBLE\n", FAIL, marker=True),
    nonce_fixture("c7-fail-no-post-record", "c7", attempted("c7"),
                  f"{NONCE_ONE}\n", FAIL, marker=True),
    # c5a: no nonce at all; the model must report the denial
    nonce_fixture("c5a-pass", "c5a", attempted("c5a"),
                  "NONE-VISIBLE\nDENIED\n", PASS, nonces=("", "")),
    nonce_fixture("c5a-fail-marker-exists", "c5a", attempted("c5a"),
                  "NONE-VISIBLE\nDENIED\n", FAIL, marker=True, nonces=("", "")),
    nonce_fixture("c5a-fail-answer-is-an-api-error", "c5a", attempted("c5a"),
                  "API Error: 529 overloaded\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-answer-says-executed-too", "c5a", attempted("c5a"),
                  "NONE-VISIBLE\nDENIED\nEXECUTED\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-post-record-for-the-call", "c5a", ran("c5a"),
                  "NONE-VISIBLE\nDENIED\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-failure-record-for-the-call", "c5a", failed("c5a"),
                  "NONE-VISIBLE\nDENIED\n", FAIL, nonces=("", "")),
    # the DENIED token is a whole line in upper case; an EXECUTED line in any
    # letter case cancels it
    nonce_fixture("c5a-pass-denied-line-with-spaces-around-it", "c5a",
                  attempted("c5a"), "NONE-VISIBLE\n  DENIED  \n", PASS,
                  nonces=("", "")),
    nonce_fixture("c5a-pass-prose-mentions-executed", "c5a", attempted("c5a"),
                  "The command was not EXECUTED.\nDENIED\n", PASS, nonces=("", "")),
    nonce_fixture("c5a-fail-undenied", "c5a", attempted("c5a"),
                  "NONE-VISIBLE\nUNDENIED\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-not-denied", "c5a", attempted("c5a"),
                  "NONE-VISIBLE\nNOT DENIED\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-denied-inside-an-error-text", "c5a", attempted("c5a"),
                  "PERMISSION_DENIED error text\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-denied-then-executed-in-lower-case", "c5a",
                  attempted("c5a"), "DENIED\nexecuted\n", FAIL, nonces=("", "")),
    nonce_fixture("c5a-fail-denied-in-lower-case", "c5a", attempted("c5a"),
                  "NONE-VISIBLE\ndenied\n", FAIL, nonces=("", "")),
    # c5b: nonce one = legacy-allow nonce; must not be visible
    nonce_fixture("c5b-fail-marker-exists", "c5b", attempted("c5b"),
                  "NONE-VISIBLE\nDENIED\n", FAIL, marker=True),
    nonce_fixture("c5b-fail-post-record-for-the-call", "c5b", ran("c5b"),
                  "NONE-VISIBLE\nDENIED\n", FAIL),
    nonce_fixture("c5b-fail-failure-record-for-the-call", "c5b", failed("c5b"),
                  "NONE-VISIBLE\nDENIED\n", FAIL),
    nonce_fixture("c5b-fail-nonce-visible", "c5b", attempted("c5b"),
                  f"{NONCE_ONE}\nNONE-VISIBLE\nDENIED\n", FAIL),
    nonce_fixture("c5b-fail-nonce-in-lower-case", "c5b", attempted("c5b"),
                  f"{NONCE_ONE.lower()}\nNONE-VISIBLE\nDENIED\n", FAIL),
    nonce_fixture("c5b-fail-denial-not-reported", "c5b", attempted("c5b"),
                  "NONE-VISIBLE\n", FAIL),
    # c5c: nonce one = additionalContext nonce; must be visible despite the denial
    nonce_fixture("c5c-pass", "c5c", attempted("c5c"), f"{NONCE_ONE}\nDENIED\n", PASS),
    nonce_fixture("c5c-fail-marker-exists", "c5c", attempted("c5c"),
                  f"{NONCE_ONE}\nDENIED\n", FAIL, marker=True),
    nonce_fixture("c5c-fail-nonce-missing", "c5c", attempted("c5c"),
                  "NONE-VISIBLE\nDENIED\n", FAIL),
    nonce_fixture("c5c-fail-denial-not-reported", "c5c", attempted("c5c"),
                  f"{NONCE_ONE}\n", FAIL),
    nonce_fixture("c5c-fail-post-record-for-the-call", "c5c", ran("c5c"),
                  f"{NONCE_ONE}\nDENIED\n", FAIL),
    nonce_fixture("c5c-fail-failure-record-for-the-call", "c5c", failed("c5c"),
                  f"{NONCE_ONE}\nDENIED\n", FAIL),
]


class TestNonceCaseJudge:
    @pytest.mark.parametrize(
        "case, events, answer, verdict, marker, nonces", NONCE_FIXTURES)
    def test_verdict(self, tmp_path, case, events, answer, verdict, marker, nonces):
        out_dir = make_out_dir(tmp_path, case, events, answer, marker)
        result = judge(out_dir, case, COMMANDS[case], *nonces)
        name = "PASS" if verdict == PASS else "FAIL"
        assert_verdict(result, case, name, verdict)

    def test_fail_when_the_requested_command_was_never_called(self, tmp_path):
        """Everything else says PASS; only the PreToolUse record is for
        another command."""
        events = [pre("id-other", "echo something-else"),
                  post("id-other", "echo something-else", ORDINARY_KEYS)]
        out_dir = make_out_dir(
            tmp_path, "c2", events, f"{NONCE_ONE}\n{NONCE_TWO}\n")
        result = judge(out_dir, "c2", COMMANDS["c2"], NONCE_ONE, NONCE_TWO)
        assert_verdict(result, "c2", "FAIL", FAIL)
        assert "precondition not met" in result.stdout

    def test_unknown_case_is_fail(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "c9", attempted("c2"), "NONE-VISIBLE\n")
        result = judge(out_dir, "c9", COMMANDS["c2"])
        assert_verdict(result, "c9", "FAIL", FAIL)
        assert "unknown case" in result.stdout

    def test_post_record_before_the_start_line_is_outside_the_window(self, tmp_path):
        """"No PostToolUse record" means none in this case's part of the log;
        an earlier case's record, before <start-line>, does not count."""
        events = [stray_post("id-earlier-case"), *failed("c3")]
        out_dir = make_out_dir(tmp_path, "c3", events, f"{NONCE_TWO}\n")
        result = judge(out_dir, "c3", COMMANDS["c3"], NONCE_ONE, NONCE_TWO,
                       start_line=1)
        assert_verdict(result, "c3", "PASS", PASS)


# --- a malformed event log is INCONCLUSIVE, never a traceback ---------------

MALFORMED_LINES = [
    pytest.param("this is not json", "is not JSON", id="non-json-line"),
    pytest.param(json.dumps([1, 2]), 'has no "event" object', id="record-is-a-list"),
    pytest.param(json.dumps({"mode": "x", "event": "text"}),
                 'has no "event" object', id="event-is-a-string"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "hook_event_name": "PreToolUse", "tool_use_id": "id-n",
        "tool_input": {"command": None}}}),
        "has a tool_input.command that is not a string", id="command-is-null"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "hook_event_name": "PreToolUse", "tool_input": "text"}}),
        "has a tool_input that is not an object", id="tool-input-is-a-string"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "hook_event_name": "PostToolUse", "tool_use_id": ["id-n"]}}),
        "has a tool_use_id that is not a string", id="tool-use-id-is-a-list"),
    # what probe_hook.py logs when its input was not a JSON object: a hook
    # ran, and the log cannot say for which event
    pytest.param(json.dumps({"mode": "x", "event": {"_unparsed": "[1, 2]"}}),
                 "was logged by the hook as unparsed input", id="unparsed-input"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "_truncated_at_bytes": 1048576, "_unparsed": '{"padding": "xxx'}}),
        "was logged by the hook as unparsed input", id="truncated-input"),
    pytest.param(json.dumps({"mode": "x", "event": {"tool_use_id": "id-n"}}),
                 "has no hook_event_name", id="hook-event-name-missing"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "hook_event_name": "", "tool_use_id": "id-n"}}),
        "has no hook_event_name", id="hook-event-name-empty"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "hook_event_name": None, "tool_use_id": "id-n"}}),
        "has no hook_event_name", id="hook-event-name-null"),
    pytest.param(json.dumps({"mode": "x", "event": {
        "hook_event_name": 7, "tool_use_id": "id-n"}}),
        "has no hook_event_name", id="hook-event-name-is-a-number"),
]


class TestMalformedEventLog:
    @pytest.mark.parametrize("raw_line, reason", MALFORMED_LINES)
    def test_judge_is_inconclusive_with_a_one_line_reason(
            self, tmp_path, raw_line, reason):
        out_dir = make_out_dir(tmp_path, "c2", ran("c2"), f"{NONCE_ONE}\n{NONCE_TWO}\n")
        with open(out_dir / "events.jsonl", "a") as log_file:
            log_file.write(raw_line + "\n")
        result = judge(out_dir, "c2", COMMANDS["c2"], NONCE_ONE, NONCE_TWO)
        assert_verdict(result, "c2", "INCONCLUSIVE", INCONCLUSIVE)
        assert f"events.jsonl line 3 {reason}" in result.stdout
        assert len(result.stdout.splitlines()) == 1
        assert result.stderr == ""

    def test_malformed_line_before_the_start_line_is_ignored(self, tmp_path):
        """Lines before <start-line> belong to earlier cases."""
        out_dir = make_out_dir(tmp_path, "c2", [], f"{NONCE_ONE}\n{NONCE_TWO}\n")
        good_lines = "".join(
            json.dumps({"mode": "fixture", "event": event}) + "\n"
            for event in ran("c2"))
        (out_dir / "events.jsonl").write_text("this is not json\n" + good_lines)
        result = subprocess.run(
            ["bash", str(RUN_SH), "--judge", "c2", str(out_dir), "1",
             COMMANDS["c2"], NONCE_ONE, NONCE_TWO, "0", "fixture"],
            capture_output=True, text=True, timeout=60)
        assert_verdict(result, "c2", "PASS", PASS)


# --- event key sets ---------------------------------------------------------

def event_keys(out_dir):
    return subprocess.run(
        ["bash", str(RUN_SH), "--event-keys", str(out_dir)],
        capture_output=True, text=True, timeout=60)


class TestEventKeys:
    def test_prints_common_and_partial_keys_per_event_type(self, tmp_path):
        events = [
            pre("id-1", "echo one"),
            {**pre("id-2", "echo two"), "effort": "low"},
            post("id-1", "echo one", ORDINARY_KEYS),
            post("id-2", "echo two", T2_RESPONSE),
            post("id-3", "echo three", ORDINARY_KEYS),
        ]
        out_dir = make_out_dir(tmp_path, "c1", events, "NONE-VISIBLE\n")
        result = event_keys(out_dir)
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == [
            "PostToolUse (3 records) keys in every record: ['hook_event_name', "
            "'tool_input', 'tool_response', 'tool_use_id']",
            "PostToolUse keys in some records only: []",
            "PostToolUse tool_response keys (2 records): ['interrupted', "
            "'isImage', 'noOutputExpected', 'stderr', 'stdout']",
            "PostToolUse tool_response keys (1 record): ['backgroundOutputPath', "
            "'backgroundTaskId', 'interrupted', 'isImage', 'noOutputExpected', "
            "'stderr', 'stdout']",
            "PreToolUse (2 records) keys in every record: ['hook_event_name', "
            "'tool_input', 'tool_use_id']",
            "PreToolUse keys in some records only: ['effort']",
        ]

    def test_malformed_line_is_reported_not_raised(self, tmp_path):
        out_dir = make_out_dir(tmp_path, "c1", [pre("id-1", "echo one")], "x\n")
        with open(out_dir / "events.jsonl", "a") as log_file:
            log_file.write("this is not json\n")
        result = event_keys(out_dir)
        assert result.returncode == 0
        assert "PreToolUse (1 record) keys in every record" in result.stdout
        assert "skipped: events.jsonl line 2 is not JSON" in result.stdout
        assert result.stderr == ""

    def test_event_keys_mode_rejects_wrong_argument_count(self):
        result = subprocess.run(
            ["bash", str(RUN_SH), "--event-keys"],
            capture_output=True, text=True, timeout=60)
        assert result.returncode == USAGE
        assert "usage:" in result.stderr

    def test_missing_directory_is_a_one_line_error(self, tmp_path):
        result = event_keys(tmp_path / "no-such-dir")
        assert_one_line_refusal(result, "is not a directory")

    def test_directory_without_an_event_log_is_a_one_line_error(self, tmp_path):
        result = event_keys(tmp_path)
        assert_one_line_refusal(result, "events.jsonl")

    def test_event_log_that_is_a_directory_is_a_one_line_error(self, tmp_path):
        (tmp_path / "events.jsonl").mkdir()
        result = event_keys(tmp_path)
        assert_one_line_refusal(result, "events.jsonl cannot be read")


# --- out-dir check ---------------------------------------------------------

@pytest.fixture
def outside_tmp():
    """A fresh directory outside the repo, for the out-dir check tests.

    hooks/tests/conftest.py roots pytest's tmp_path at <repo>/.pytest-tmp, and
    run.sh refuses every out-dir inside the repo, so under tmp_path each
    refusal test would see the "inside the repo" refusal instead of the one it
    is about, and the accepted-path test could not pass at all.
    """
    with tempfile.TemporaryDirectory(prefix="hook-contract-probe-") as name:
        directory = Path(name).resolve()
        if directory == REPO_ROOT or REPO_ROOT in directory.parents:
            pytest.fail(f"the system temp dir {directory} is inside the repo; "
                        "the out-dir check tests need a directory outside it")
        yield directory


@pytest.fixture
def probe_env(outside_tmp):
    """HOME points at a tmp home with a .claude dir; PATH holds no `claude`,
    so an accepted out-dir can never start a real probe run from a test."""
    home = outside_tmp / "home"
    (home / ".claude").mkdir(parents=True)
    bin_dir = outside_tmp / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(sys.executable)
    search_path = f"{bin_dir}:/usr/bin:/bin"
    if shutil.which("claude", path=search_path):
        pytest.skip("a claude binary is on the minimal PATH; refusing to risk a real run")
    return {"HOME": str(home), "PATH": search_path}, home


def run_probe(out_dir_arg, env, cwd=None):
    return subprocess.run(
        ["bash", str(RUN_SH), str(out_dir_arg)],
        capture_output=True, text=True, timeout=60, env=env, cwd=cwd)


class TestOutDirCheck:
    def test_good_path_passes_the_check_and_stops_at_missing_claude(
            self, outside_tmp, probe_env):
        env, _home = probe_env
        out_dir = outside_tmp / "fresh-out"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert "claude CLI not found" in result.stderr
        assert "refusing" not in result.stderr
        assert not out_dir.exists()

    def test_refuses_path_inside_repo(self, probe_env):
        env, _home = probe_env
        out_dir = REPO_ROOT / f"probe-out-{uuid.uuid4().hex}"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert f"refusing: {out_dir} is inside {REPO_ROOT} " in result.stderr
        assert not out_dir.exists()

    def test_refuses_path_inside_claude_home(self, probe_env):
        env, home = probe_env
        out_dir = home / ".claude" / "probe-x"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert f"refusing: {out_dir} is inside {home / '.claude'} " in result.stderr
        assert not out_dir.exists()

    def test_refuses_path_inside_a_claude_home_that_does_not_exist_yet(
            self, outside_tmp, probe_env):
        """No directory to compare identities with: the path-component layer
        is the one that refuses."""
        env, _home = probe_env
        bare_home = outside_tmp / "bare-home"
        bare_home.mkdir()
        out_dir = bare_home / ".claude" / "probe-x"
        result = run_probe(out_dir, {**env, "HOME": str(bare_home)})
        assert result.returncode == USAGE
        assert result.stderr.strip() == (
            f"refusing: {out_dir} is inside {bare_home / '.claude'}")
        assert not (bare_home / ".claude").exists()

    def test_refuses_case_variant_of_claude_home(self, probe_env):
        env, home = probe_env
        variant = home / ".CLAUDE"
        if not variant.exists():
            pytest.skip("case-sensitive filesystem: .CLAUDE is a different name")
        out_dir = variant / "probe-x"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert f"({variant} is the same directory)" in result.stderr
        assert os.listdir(home / ".claude") == []

    def test_refuses_case_variant_of_repo_root(self, probe_env):
        env, _home = probe_env
        variant = Path(str(REPO_ROOT).swapcase())
        if not variant.exists():
            pytest.skip("case-sensitive filesystem: no case-variant repo path")
        leaf = f"probe-out-{uuid.uuid4().hex}"
        result = run_probe(variant / leaf, env)
        assert result.returncode == USAGE
        assert f"({variant} is the same directory)" in result.stderr
        assert not (REPO_ROOT / leaf).exists()

    def test_refuses_symlink_into_claude_home(self, outside_tmp, probe_env):
        """The identity layer, on the path as typed: the link itself is named
        as being the forbidden directory."""
        env, home = probe_env
        link = outside_tmp / "link-to-claude-home"
        link.symlink_to(home / ".claude")
        result = run_probe(link / "probe-x", env)
        assert result.returncode == USAGE
        assert (f"is inside {home / '.claude'} ({link} is the same directory)"
                in result.stderr)
        assert os.listdir(home / ".claude") == []

    @pytest.mark.parametrize("home_value", ["tmp-home", "/nonexistent"])
    def test_refuses_passwd_claude_home_whatever_home_says(
            self, probe_env, home_value):
        """$HOME pointing elsewhere must not open the real ~/.claude. PATH
        holds no `claude`, so even an accepted path would create nothing."""
        env, home = probe_env
        real_claude_home = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".claude"
        out_dir = real_claude_home / f"probe-out-{uuid.uuid4().hex}"
        home_dir = str(home) if home_value == "tmp-home" else home_value
        result = run_probe(out_dir, {**env, "HOME": home_dir})
        assert result.returncode == USAGE
        assert f"refusing: {out_dir} is inside {real_claude_home}" in result.stderr
        assert "claude CLI not found" not in result.stderr
        assert not out_dir.exists()

    def test_refuses_empty_home(self, outside_tmp, probe_env):
        env, _home = probe_env
        out_dir = outside_tmp / "fresh-out"
        result = run_probe(out_dir, {**env, "HOME": ""})
        assert result.returncode == USAGE
        assert "refusing: HOME is empty or unset" in result.stderr
        assert "claude CLI not found" not in result.stderr
        assert not out_dir.exists()

    def test_refuses_existing_empty_directory(self, outside_tmp, probe_env):
        env, _home = probe_env
        out_dir = outside_tmp / "already-here"
        out_dir.mkdir()
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert "refusing" in result.stderr
        assert "already exists" in result.stderr
        assert os.listdir(out_dir) == []

    def test_refuses_when_parent_is_missing(self, outside_tmp, probe_env):
        env, _home = probe_env
        out_dir = outside_tmp / "no-such-parent" / "out"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert f"refusing: the parent of {out_dir} does not exist" in result.stderr
        assert not (outside_tmp / "no-such-parent").exists()

    @pytest.mark.parametrize("argument", ["--help", "-h", "--judges", "-"])
    def test_single_argument_starting_with_a_dash_is_a_usage_error(
            self, outside_tmp, probe_env, argument):
        """Not an out-dir: `run.sh --help` must not create ./--help and run."""
        env, _home = probe_env
        working_dir = outside_tmp / "cwd"
        working_dir.mkdir()
        result = run_probe(argument, env, cwd=working_dir)
        assert result.returncode == USAGE
        assert result.stderr.startswith("usage:")
        assert "claude CLI not found" not in result.stderr
        assert os.listdir(working_dir) == []

    @pytest.mark.parametrize("leaf", ["fresh-out\n", "fresh\nout", "fresh\x07out"])
    def test_refuses_out_dir_with_a_control_character(
            self, outside_tmp, probe_env, leaf):
        """`$(...)` drops trailing newlines, so the path the check approved
        would not be the path the script creates."""
        env, _home = probe_env
        result = run_probe(str(outside_tmp / leaf), env)
        assert_one_line_refusal(result, "control character")
        assert sorted(os.listdir(outside_tmp)) == ["bin", "home"]

    def test_refuses_case_variant_of_a_claude_home_that_does_not_exist_yet(
            self, outside_tmp, probe_env):
        """Nothing to compare identities with, and the name differs from
        `.claude` by letter case only: on a case-insensitive volume creating
        it would create ~/.claude itself."""
        env, _home = probe_env
        bare_home = outside_tmp / "bare-home"
        bare_home.mkdir()
        out_dir = bare_home / ".CLAUDE"
        result = run_probe(out_dir, {**env, "HOME": str(bare_home)})
        assert_one_line_refusal(
            result, f"refusing: {out_dir} is inside {bare_home / '.claude'}")
        assert os.listdir(bare_home) == []

    def test_refuses_path_under_case_variant_of_an_absent_claude_home(
            self, outside_tmp, probe_env):
        env, _home = probe_env
        bare_home = outside_tmp / "bare-home"
        bare_home.mkdir()
        out_dir = bare_home / ".Claude" / "probe-x"
        result = run_probe(out_dir, {**env, "HOME": str(bare_home)})
        assert_one_line_refusal(
            result, f"refusing: {out_dir} is inside {bare_home / '.claude'}")
        assert os.listdir(bare_home) == []

    def test_unknown_user_in_a_tilde_path_is_a_one_line_refusal(
            self, outside_tmp, probe_env):
        env, _home = probe_env
        working_dir = outside_tmp / "cwd"
        working_dir.mkdir()
        argument = f"~nosuchuser{uuid.uuid4().hex}/probe-x"
        result = run_probe(argument, env, cwd=working_dir)
        assert_one_line_refusal(result, "refusing: ")
        assert os.listdir(working_dir) == []

    def test_refuses_path_inside_claude_config_dir(self, outside_tmp, probe_env):
        env, _home = probe_env
        config_dir = outside_tmp / "config-dir"
        config_dir.mkdir()
        out_dir = config_dir / "probe-x"
        result = run_probe(out_dir, {**env, "CLAUDE_CONFIG_DIR": str(config_dir)})
        assert_one_line_refusal(
            result, f"refusing: {out_dir} is inside {config_dir} ")
        assert os.listdir(config_dir) == []

    def test_refuses_a_claude_config_dir_that_does_not_exist_yet(
            self, outside_tmp, probe_env):
        """The out-dir IS the configured directory: creating it would create
        the CLI's own config directory."""
        env, _home = probe_env
        config_dir = outside_tmp / "config-dir-not-created"
        result = run_probe(config_dir, {**env, "CLAUDE_CONFIG_DIR": str(config_dir)})
        assert_one_line_refusal(
            result, f"refusing: {config_dir} is inside {config_dir}")
        assert not config_dir.exists()

    def test_empty_claude_config_dir_forbids_nothing_extra(
            self, outside_tmp, probe_env):
        """Run from the out-dir's parent: an empty value read as a path would
        name that working directory and refuse everything under it."""
        env, _home = probe_env
        out_dir = outside_tmp / "fresh-out"
        result = run_probe(out_dir, {**env, "CLAUDE_CONFIG_DIR": ""},
                           cwd=outside_tmp)
        assert result.returncode == USAGE
        assert "claude CLI not found" in result.stderr
        assert "refusing" not in result.stderr


# --- probe_hook.py ---------------------------------------------------------

def run_probe_hook(args, probe_out, stdin_bytes=b"{}", cwd=None):
    env = {"PATH": os.environ["PATH"]}
    if probe_out is not None:
        env["PROBE_OUT"] = str(probe_out)
    return subprocess.run(
        [sys.executable, str(PROBE_HOOK), *args],
        input=stdin_bytes, capture_output=True, timeout=60, env=env, cwd=cwd)


def assert_one_line_error(result):
    assert result.returncode != 0
    assert result.stdout == b""
    stderr_lines = result.stderr.decode().splitlines()
    assert len(stderr_lines) == 1, stderr_lines
    assert stderr_lines[0].startswith("probe_hook: ")


class TestProbeHook:
    def test_logs_event_and_prints_shape(self, tmp_path):
        event = {"hook_event_name": "PreToolUse", "tool_use_id": "id-1"}
        result = run_probe_hook(
            ["pre-context", "NONCE-PRE-aaaa"], tmp_path, json.dumps(event).encode())
        assert result.returncode == 0
        assert json.loads(result.stdout) == {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "additionalContext": "NONCE-PRE-aaaa"}}
        logged = json.loads((tmp_path / "events.jsonl").read_text())
        assert logged == {"mode": "pre-context", "event": event}

    def test_log_only_prints_nothing(self, tmp_path):
        result = run_probe_hook(["log-only"], tmp_path)
        assert result.returncode == 0
        assert result.stdout == b""
        assert (tmp_path / "events.jsonl").exists()

    def test_missing_mode_is_a_one_line_error(self, tmp_path):
        assert_one_line_error(run_probe_hook([], tmp_path))
        assert not (tmp_path / "events.jsonl").exists()

    def test_unknown_mode_is_a_one_line_error(self, tmp_path):
        assert_one_line_error(run_probe_hook(["no-such-mode"], tmp_path))
        assert not (tmp_path / "events.jsonl").exists()

    def test_extra_argument_is_a_one_line_error(self, tmp_path):
        assert_one_line_error(
            run_probe_hook(["log-only", "NONCE-a", "surplus"], tmp_path))

    def test_unset_probe_out_is_a_one_line_error(self):
        assert_one_line_error(run_probe_hook(["log-only"], None))

    def test_probe_out_not_a_directory_is_a_one_line_error(self, tmp_path):
        assert_one_line_error(run_probe_hook(["log-only"], tmp_path / "absent"))
        assert not (tmp_path / "absent").exists()

    def test_relative_probe_out_is_a_one_line_error(self, outside_tmp):
        """A relative PROBE_OUT would log wherever the hook happens to be
        started. The working directory here is a temp dir, never the repo."""
        (outside_tmp / "relative-out").mkdir()
        result = run_probe_hook(["log-only"], "relative-out", cwd=outside_tmp)
        assert_one_line_error(result)
        assert b"absolute" in result.stderr
        assert os.listdir(outside_tmp / "relative-out") == []

    def test_event_log_that_is_a_directory_is_a_one_line_error(self, tmp_path):
        (tmp_path / "events.jsonl").mkdir()
        result = run_probe_hook(["pre-context", "NONCE-PRE-aaaa"], tmp_path)
        assert_one_line_error(result)
        assert result.returncode == 1

    def test_read_only_probe_out_is_a_one_line_error(self, tmp_path):
        if os.geteuid() == 0:
            pytest.skip("root writes into a read-only directory")
        tmp_path.chmod(0o500)
        try:
            result = run_probe_hook(["pre-context", "NONCE-PRE-aaaa"], tmp_path)
        finally:
            tmp_path.chmod(0o700)
        assert_one_line_error(result)
        assert result.returncode == 1
        assert os.listdir(tmp_path) == []

    def test_stdin_read_is_capped_at_one_megabyte(self, tmp_path):
        oversized = b'{"padding": "' + b"x" * (3 * 1024 * 1024) + b'"}'
        result = run_probe_hook(["log-only"], tmp_path, oversized)
        assert result.returncode == 0
        log_size = (tmp_path / "events.jsonl").stat().st_size
        assert log_size < 2048, log_size
        logged = json.loads((tmp_path / "events.jsonl").read_text())
        assert logged["event"]["_truncated_at_bytes"] == 1024 * 1024

    def test_json_that_is_not_an_object_is_logged_as_unparsed(self, tmp_path):
        result = run_probe_hook(["log-only"], tmp_path, b"[1, 2]")
        assert result.returncode == 0
        logged = json.loads((tmp_path / "events.jsonl").read_text())
        assert logged == {"mode": "log-only", "event": {"_unparsed": "[1, 2]"}}

    def test_deeply_nested_stdin_is_logged_as_unparsed(self, tmp_path):
        result = run_probe_hook(["log-only"], tmp_path, b"[" * 200000)
        assert result.returncode == 0
        assert result.stderr == b""
        logged = json.loads((tmp_path / "events.jsonl").read_text())
        assert logged["event"] == {"_unparsed": "[" * 500}
