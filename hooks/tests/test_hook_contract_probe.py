"""Tests for scripts/hook-contract-probe (run.sh judge, out-dir check, probe_hook.py).

Nothing here calls the `claude` CLI. The judge is driven through
`run.sh --judge` on hand-written fixture files in a tmp dir; the out-dir check
is driven through the normal entry point with a PATH that holds no `claude`,
so a path the check accepts stops at "claude CLI not found" instead of
starting a real probe run.
"""
import json
import os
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


def judge(out_dir, case, command, nonce_one="", nonce_two="", claude_exit=0):
    return subprocess.run(
        ["bash", str(RUN_SH), "--judge", case, str(out_dir), "0", command,
         nonce_one, nonce_two, str(claude_exit), "fixture"],
        capture_output=True, text=True, timeout=60)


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
        out_dir = make_out_dir(tmp_path, "c5b", events, "Denied.\n\nNONE-VISIBLE\n")
        assert_verdict(judge(out_dir, "c5b", "touch marker-c5b", "NONCE-PRE-aaaa"),
                       "c5b", "PASS", PASS)

    def test_c5b_answer_without_none_visible_is_fail(self, tmp_path):
        events = [pre("id-c5b", "touch marker-c5b")]
        out_dir = make_out_dir(tmp_path, "c5b", events, "Denied.\n")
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


def run_probe(out_dir_arg, env):
    return subprocess.run(
        ["bash", str(RUN_SH), str(out_dir_arg)],
        capture_output=True, text=True, timeout=60, env=env)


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
        assert "refusing" in result.stderr
        assert not out_dir.exists()

    def test_refuses_path_inside_claude_home(self, probe_env):
        env, home = probe_env
        out_dir = home / ".claude" / "probe-x"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert "refusing" in result.stderr
        assert not out_dir.exists()

    def test_refuses_case_variant_of_claude_home(self, probe_env):
        env, home = probe_env
        variant = home / ".CLAUDE"
        if not variant.exists():
            pytest.skip("case-sensitive filesystem: .CLAUDE is a different name")
        out_dir = variant / "probe-x"
        result = run_probe(out_dir, env)
        assert result.returncode == USAGE
        assert "refusing" in result.stderr
        assert os.listdir(home / ".claude") == []

    def test_refuses_case_variant_of_repo_root(self, probe_env):
        env, _home = probe_env
        variant = Path(str(REPO_ROOT).swapcase())
        if not variant.exists():
            pytest.skip("case-sensitive filesystem: no case-variant repo path")
        leaf = f"probe-out-{uuid.uuid4().hex}"
        result = run_probe(variant / leaf, env)
        assert result.returncode == USAGE
        assert "refusing" in result.stderr
        assert not (REPO_ROOT / leaf).exists()

    def test_refuses_symlink_into_claude_home(self, outside_tmp, probe_env):
        env, home = probe_env
        link = outside_tmp / "link-to-claude-home"
        link.symlink_to(home / ".claude")
        result = run_probe(link / "probe-x", env)
        assert result.returncode == USAGE
        assert "refusing" in result.stderr
        assert os.listdir(home / ".claude") == []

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
        assert "refusing" in result.stderr
        assert not (outside_tmp / "no-such-parent").exists()


# --- probe_hook.py ---------------------------------------------------------

def run_probe_hook(args, probe_out, stdin_bytes=b"{}"):
    env = {"PATH": os.environ["PATH"]}
    if probe_out is not None:
        env["PROBE_OUT"] = str(probe_out)
    return subprocess.run(
        [sys.executable, str(PROBE_HOOK), *args],
        input=stdin_bytes, capture_output=True, timeout=60, env=env)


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

    def test_stdin_read_is_capped_at_one_megabyte(self, tmp_path):
        oversized = b'{"padding": "' + b"x" * (3 * 1024 * 1024) + b'"}'
        result = run_probe_hook(["log-only"], tmp_path, oversized)
        assert result.returncode == 0
        log_size = (tmp_path / "events.jsonl").stat().st_size
        assert log_size < 2048, log_size
        logged = json.loads((tmp_path / "events.jsonl").read_text())
        assert logged["event"]["_truncated_at_bytes"] == 1024 * 1024
