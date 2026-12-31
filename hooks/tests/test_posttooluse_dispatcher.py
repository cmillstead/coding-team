"""Tests for posttooluse-dispatcher.py.

Acceptance tests that verify the consolidation invariants:
  1. codesight query logging: mcp__codesight__query → TSV line appended to usage.log.
  2. Bash route: a Bash PostToolUse starts lint-warning-enforcer.py and
     ci-watch-arm.py and no other hook file.
  3. lint-warning-enforcer: Bash with lint warnings → advisory emitted.
  4. coding-team-lifecycle: non-coding-team Skill passes through silently.
  5. Write route: Write or Edit PostToolUse no crash; only codesight-hooks.py runs.
  6. Multiple-handler merging: the advisories of two handlers (stand-in scripts
     in TestRunAndEmit) are combined into one response.
  7. Disable escape hatch: CT_POSTTOOLUSE_DISPATCHER_DISABLE=1 → exit 0 no output.
  8. Unknown tool name: exits 0 silently.
"""

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from .conftest import CODESIGHT_TEST_REPO
from .test_coding_team_lifecycle import _active_plan, _init_repo, _write_plan

HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
POSTTOOLUSE_DISPATCHER = HOOKS_DIR / "posttooluse-dispatcher.py"

# Load dispatcher module for unit tests
_spec = importlib.util.spec_from_file_location("pod", POSTTOOLUSE_DISPATCHER)
_pod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_pod)


def _run_script(
    script: Path,
    event: dict,
    env: dict | None = None,
    cwd: Path | None = None,
) -> tuple[str, int]:
    """Run hook script via subprocess with event on stdin. Return (stdout, returncode).

    `cwd` defaults to None (inherit the test process's cwd), matching every
    pre-existing caller. Pass it explicitly for hooks that resolve state from
    the working directory (e.g. coding-team-lifecycle.py's active-plan lookup
    via git) — see `test_coding_team_lifecycle.py`'s `_run_hook`, which this
    mirrors.
    """
    merged_env = {**os.environ, **(env or {})}
    result = subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=20,
        env=merged_env,
        cwd=str(cwd) if cwd is not None else None,
    )
    return result.stdout, result.returncode


# ---------------------------------------------------------------------------
# Unit tests for internal helpers
# ---------------------------------------------------------------------------

class TestClassifyOutput:
    def test_empty_string_returns_empty(self):
        assert _pod._classify_output("") == ("", "")

    def test_whitespace_only_returns_empty(self):
        assert _pod._classify_output("   \n  ") == ("", "")

    def test_block_decision_classified(self):
        raw = json.dumps({"decision": "block", "reason": "BLOCKED: test"})
        kind, content = _pod._classify_output(raw)
        assert kind == "block"
        assert content == "BLOCKED: test"

    def test_advisory_classified(self):
        raw = json.dumps({"decision": "allow", "reason": "Some warning"})
        kind, content = _pod._classify_output(raw)
        assert kind == "advisory"
        assert content == "Some warning"

    def test_allow_with_no_reason_returns_empty(self):
        raw = json.dumps({"decision": "allow"})
        kind, content = _pod._classify_output(raw)
        assert kind == ""
        assert content == ""

    def test_malformed_json_returns_empty(self):
        assert _pod._classify_output("{not valid}") == ("", "")

    def test_unknown_json_shape_returns_empty(self):
        assert _pod._classify_output('{"something": "else"}') == ("", "")


class TestRunHandler:
    def test_silent_script_returns_empty(self, tmp_path):
        script = tmp_path / "silent.py"
        script.write_text("import sys\nsys.exit(0)\n")
        stdout, stderr, rc = _pod._run_handler([sys.executable, str(script)], "{}")
        assert stdout == ""
        assert rc == 0

    def test_output_propagated(self, tmp_path):
        script = tmp_path / "output.py"
        script.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"warn"}))\n'
        )
        stdout, stderr, rc = _pod._run_handler([sys.executable, str(script)], "{}")
        assert '"decision"' in stdout

    def test_crash_returns_empty_stdout(self, tmp_path):
        crash = tmp_path / "crash.py"
        crash.write_text("raise RuntimeError('boom')\n")
        stdout, stderr, rc = _pod._run_handler([sys.executable, str(crash)], "{}")
        assert stdout == ""
        # rc reflects the subprocess exit code (non-zero on crash);
        # isolation is at routing level: empty stdout means dispatcher skips.

    def test_stderr_captured(self, tmp_path):
        """Handler stderr is captured and returned as the second element."""
        script = tmp_path / "stderr_writer.py"
        script.write_text(
            'import sys\nsys.stderr.write("blocked via exit 2")\nsys.exit(2)\n'
        )
        stdout, stderr, rc = _pod._run_handler([sys.executable, str(script)], "{}")
        assert stdout == ""
        assert "blocked via exit 2" in stderr
        assert rc == 2


class TestRunAndEmit:
    """Unit tests for _run_and_emit output merging logic."""

    def test_all_silent_produces_no_output(self, tmp_path, capsys):
        silent = tmp_path / "silent.py"
        silent.write_text("import sys\nsys.exit(0)\n")
        _pod._run_and_emit([str(silent)], "{}", set())
        captured = capsys.readouterr()
        assert captured.out == ""

    def test_single_advisory_emitted(self, tmp_path, capsys):
        advisor = tmp_path / "advisor.py"
        advisor.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"Warning A"}))\n'
        )
        _pod._run_and_emit([str(advisor)], "{}", set())
        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert parsed["decision"] == "allow"
        assert "Warning A" in parsed["reason"]

    def test_two_advisories_merged(self, tmp_path, capsys):
        a = tmp_path / "a.py"
        a.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"Warning A"}))\n'
        )
        b = tmp_path / "b.py"
        b.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"Warning B"}))\n'
        )
        _pod._run_and_emit([str(a), str(b)], "{}", set())
        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert parsed["decision"] == "allow"
        assert "Warning A" in parsed["reason"]
        assert "Warning B" in parsed["reason"]

    def test_block_takes_priority_over_advisory(self, tmp_path, capsys):
        advisor = tmp_path / "advisor.py"
        advisor.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"Warning"}))\n'
        )
        blocker = tmp_path / "blocker.py"
        blocker.write_text(
            'import json\nprint(json.dumps({"decision":"block","reason":"BLOCKED"}))\n'
        )
        _pod._run_and_emit([str(advisor), str(blocker)], "{}", set())
        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert parsed["decision"] == "block"
        assert "BLOCKED" in parsed["reason"]

    def test_skipped_handler_not_run(self, tmp_path, capsys):
        blocker = tmp_path / "blocker.py"
        blocker.write_text(
            'import json\nprint(json.dumps({"decision":"block","reason":"BLOCKED"}))\n'
        )
        _pod._run_and_emit([str(blocker)], "{}", {"blocker.py"})
        captured = capsys.readouterr()
        assert captured.out == ""

    def test_exit2_block_raises_systemexit_2(self, tmp_path, capsys):
        """Handler exiting with code 2 causes dispatcher to sys.exit(2)."""
        exit2 = tmp_path / "exit2.py"
        exit2.write_text(
            'import sys\nsys.stderr.write("blocked via exit 2")\nsys.exit(2)\n'
        )
        with pytest.raises(SystemExit) as exc_info:
            _pod._run_and_emit([str(exit2)], "{}", set())
        assert exc_info.value.code == 2

    def test_exit2_stderr_forwarded(self, tmp_path, capsys):
        """Handler exit-2 stderr is written to the dispatcher's real stderr."""
        exit2 = tmp_path / "exit2.py"
        exit2.write_text(
            'import sys\nsys.stderr.write("blocked via exit 2\\n")\nsys.exit(2)\n'
        )
        with pytest.raises(SystemExit):
            _pod._run_and_emit([str(exit2)], "{}", set())
        captured = capsys.readouterr()
        assert "blocked via exit 2" in captured.err

    def test_exit2_first_handler_wins_remaining_not_run(self, tmp_path, capsys):
        """First exit-2 handler wins; subsequent handlers are not executed."""
        exit2 = tmp_path / "exit2.py"
        exit2.write_text(
            'import sys\nsys.stderr.write("first block")\nsys.exit(2)\n'
        )
        # Second handler would emit a stdout-JSON block if reached.
        second = tmp_path / "second.py"
        second.write_text(
            'import json\nprint(json.dumps({"decision":"block","reason":"SECOND"}))\n'
        )
        with pytest.raises(SystemExit) as exc_info:
            _pod._run_and_emit([str(exit2), str(second)], "{}", set())
        assert exc_info.value.code == 2
        captured = capsys.readouterr()
        assert "first block" in captured.err
        # The second handler's stdout-JSON must NOT appear
        assert "SECOND" not in captured.out

    def test_exit2_takes_priority_over_stdout_json_advisory(self, tmp_path, capsys):
        """Exit-2 handler takes priority when it appears after an advisory."""
        advisor = tmp_path / "advisor.py"
        advisor.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"advisory"}))\n'
        )
        exit2 = tmp_path / "exit2.py"
        exit2.write_text(
            'import sys\nsys.stderr.write("exit2 block")\nsys.exit(2)\n'
        )
        with pytest.raises(SystemExit) as exc_info:
            _pod._run_and_emit([str(advisor), str(exit2)], "{}", set())
        assert exc_info.value.code == 2

    def test_stdout_json_block_still_emits_json_exit0(self, tmp_path, capsys):
        """Stdout-JSON block (mechanism a) still emits JSON and exits 0."""
        blocker = tmp_path / "blocker.py"
        blocker.write_text(
            'import json\nprint(json.dumps({"decision":"block","reason":"BLOCKED"}))\n'
        )
        _pod._run_and_emit([str(blocker)], "{}", set())
        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert parsed["decision"] == "block"
        assert "BLOCKED" in parsed["reason"]

    def test_advisories_still_merge_when_no_exit2(self, tmp_path, capsys):
        """Multiple advisories still merge when no handler exits 2."""
        a = tmp_path / "a.py"
        a.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"Warning A"}))\n'
        )
        b = tmp_path / "b.py"
        b.write_text(
            'import json\nprint(json.dumps({"decision":"allow","reason":"Warning B"}))\n'
        )
        _pod._run_and_emit([str(a), str(b)], "{}", set())
        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert parsed["decision"] == "allow"
        assert "Warning A" in parsed["reason"]
        assert "Warning B" in parsed["reason"]


# ---------------------------------------------------------------------------
# Acceptance tests (subprocess)
# ---------------------------------------------------------------------------

def _usage_log(home: Path) -> Path:
    """The codesight usage log as resolved under the given HOME."""
    return home / ".config" / "codesight-mcp" / "usage.log"


def _plant_stale_ci_watch_lock(home: Path) -> Path:
    """Put a day-old armed-lock under `home`, where ci-watch-arm.py sweeps stale ones.

    Every Bash PostToolUse runs that sweep against `$HOME/.claude/ci-watch/armed`.
    A dispatcher run that really got `home` as HOME removes this file; one that
    ran under the real HOME leaves it (and swept the real directory instead).
    """
    armed_dir = home / ".claude" / "ci-watch" / "armed"
    armed_dir.mkdir(parents=True)
    lock = armed_dir / "planted-by-test.lock"
    lock.write_text("stale")
    a_day_ago = time.time() - 24 * 60 * 60
    os.utime(lock, (a_day_ago, a_day_ago))
    return lock


class TestCodesightQueryLogging:
    """Test 5: mcp__codesight__query PostToolUse → usage.log TSV appended.

    Every run passes HOME=<hermetic_home>, so the dispatcher finds the real
    hooks through the temp home's symlink and codesight-hooks.py appends to
    the temp home's usage log, never the real one.
    """

    @pytest.fixture
    def query_event(self):
        return {
            "tool_name": "mcp__codesight__query",
            "tool_input": {
                "operation": "search-symbols",
                "params": {"repo": CODESIGHT_TEST_REPO, "query": "dispatcher"},
            },
            "tool_result": {},
        }

    def test_dispatcher_exits_0(self, query_event, hermetic_home):
        _, rc = _run_script(
            POSTTOOLUSE_DISPATCHER, query_event, env={"HOME": str(hermetic_home)}
        )
        assert rc == 0
        assert _usage_log(hermetic_home).exists()

    def test_usage_log_grows(self, query_event, hermetic_home):
        usage_log = _usage_log(hermetic_home)
        assert not usage_log.exists()
        _run_script(POSTTOOLUSE_DISPATCHER, query_event, env={"HOME": str(hermetic_home)})
        assert len(usage_log.read_text().splitlines()) == 1
        _run_script(POSTTOOLUSE_DISPATCHER, query_event, env={"HOME": str(hermetic_home)})
        assert len(usage_log.read_text().splitlines()) == 2

    def test_logged_line_is_tsv_with_5_fields(self, query_event, hermetic_home):
        _run_script(POSTTOOLUSE_DISPATCHER, query_event, env={"HOME": str(hermetic_home)})
        lines = _usage_log(hermetic_home).read_text().splitlines()
        last = lines[-1]
        fields = last.split("\t")
        assert len(fields) == 5, f"Expected 5 TSV fields, got {len(fields)}: {last!r}"

    def test_logged_line_contains_operation(self, query_event, hermetic_home):
        _run_script(POSTTOOLUSE_DISPATCHER, query_event, env={"HOME": str(hermetic_home)})
        last = _usage_log(hermetic_home).read_text().splitlines()[-1]
        assert "search-symbols" in last


class TestLintWarningEnforcer:
    """Test 7b: lint-warning-enforcer — advisory on lint warnings."""

    @pytest.fixture
    def lint_event(self):
        return {
            "tool_name": "Bash",
            "tool_input": {"command": "eslint src/"},
            "tool_result": {
                "exit_code": 1,
                "stdout": "warning: unused variable 'x'",
                "stderr": "",
            },
        }

    def test_exits_0(self, lint_event, hermetic_home):
        stale_lock = _plant_stale_ci_watch_lock(hermetic_home)
        _, rc = _run_script(POSTTOOLUSE_DISPATCHER, lint_event, env={"HOME": str(hermetic_home)})
        assert rc == 0
        assert not stale_lock.exists(), "the Bash chain did not run under the temp HOME"

    def test_advisory_emitted_for_warnings(self, lint_event, hermetic_home):
        stale_lock = _plant_stale_ci_watch_lock(hermetic_home)
        out, _ = _run_script(
            POSTTOOLUSE_DISPATCHER, lint_event, env={"HOME": str(hermetic_home)}
        )
        assert not stale_lock.exists(), "the Bash chain did not run under the temp HOME"
        assert out.strip(), "Expected advisory output for warnings"
        parsed = json.loads(out)
        assert parsed["decision"] == "allow"
        assert "warning" in parsed["reason"].lower()


class TestCodingTeamLifecycle:
    """Test 7c: coding-team-lifecycle — non-coding-team Skill passes through.

    Hermeticity note: these tests pass no `cwd`, so they run against
    whatever repo the test process's cwd happens to be. That is safe ONLY
    because coding-team-lifecycle.py's skill-name check
    (`skill_name != "coding-team"` at :78-79) returns before any plan
    resolution runs — reordering the hook so plan resolution precedes that
    early return would make these tests start reading the REAL
    docs/plans/ directory (where an armed plan currently sits) and their
    results would become repo-state-dependent. If you move that early
    return, add `cwd=` here (see `TestLifecycleDeadKeyEndToEnd` below for
    the pattern).
    """

    @pytest.fixture
    def non_ct_skill_event(self):
        return {
            "hook_event_name": "PostToolUse",
            "tool_name": "Skill",
            "tool_input": {"skill": "some-other-skill"},
            "tool_response": {"success": True},
        }

    def test_exits_0(self, non_ct_skill_event):
        _, rc = _run_script(POSTTOOLUSE_DISPATCHER, non_ct_skill_event)
        assert rc == 0

    def test_silent_for_non_ct_skill(self, non_ct_skill_event):
        out, _ = _run_script(POSTTOOLUSE_DISPATCHER, non_ct_skill_event)
        assert '"decision": "block"' not in out


class TestLifecycleDeadKeyEndToEnd:
    """T1b: real dispatcher + real coding-team-lifecycle.py, dead-key regression.

    Unlike TestCodingTeamLifecycle above (which stubs nothing but only checks
    silence for a non-coding-team skill), this class runs the actual
    second-opinion BLOCK path end-to-end: real subprocess dispatcher, real
    subprocess lifecycle hook, real temp git repo with an unchecked
    in-progress plan. No stub handlers — see `_run_handler` unit tests above
    for that pattern; it does not apply here.

    The CONTROL (legacy `tool_result` key, already recognized by shipped
    code) must block on its own — that is what proves the fixture (git init,
    plan file, cwd wiring) is genuinely exercised via the real discovery path,
    not silently falling through for an unrelated reason (missing git init,
    wrong cwd, ambiguous plan). Only once the control is trusted do the two
    EXPERIMENTS below mean anything: both empty before T2, both blocking
    after — one exercising the `hook_event_name` path, the other isolating
    the `tool_response` key alone (QA F2 — see each test's docstring).
    """

    @pytest.fixture
    def repo_and_plan(self, tmp_path: Path):
        _init_repo(tmp_path)
        plan = _write_plan(tmp_path, "plan.md", _active_plan("[ ]"))
        return tmp_path, plan

    def test_control_legacy_tool_result_key_blocks(self, repo_and_plan):
        """CONTROL: shipped code recognizes `tool_result` and blocks via the
        second-opinion branch, naming the temp plan path.

        By design this is INVARIANT across the dead-key fix — it passes both
        BEFORE and AFTER T2, since `tool_result` was always recognized. It
        proves the fixture is wired (git init, cwd, plan discovery), nothing
        more. Liveness evidence for the fix itself lives solely in
        `test_experiment_hook_event_name_path_blocks` and
        `test_experiment_tool_response_key_only_blocks` below — do not read
        "the control passes" as evidence the fix works."""
        repo, plan = repo_and_plan
        event = {
            "hook_event_name": "PostToolUse",
            "tool_name": "Skill",
            "tool_input": {"skill": "coding-team"},
            "tool_result": "done",
        }
        out, rc = _run_script(POSTTOOLUSE_DISPATCHER, event, cwd=repo)
        assert rc == 0
        parsed = json.loads(out) if out.strip() else None
        assert parsed is not None, f"CONTROL failed — expected block, got {out!r}"
        assert parsed.get("decision") == "block"
        reason = parsed.get("reason", "")
        assert "second-opinion" in reason.lower()
        assert str(plan) in reason

    def test_experiment_hook_event_name_path_blocks(self, repo_and_plan):
        """EXPERIMENT (event-name path): `hook_event_name: PostToolUse` with
        `tool_response` present must block, with a reason naming the
        second-opinion branch and plan path.

        QA F2 correction: at T1b authoring time this event genuinely
        exercised the `tool_response` KEY, because production then only
        checked `"tool_result" in event`. After T2 added the
        `event_name == "PostToolUse"` disjunct, that clause short-circuits
        BEFORE the result key is ever consulted (coding-team-lifecycle.py's
        `is_post` check) — so this event now pins the EVENT-NAME path, not
        the key. It still has value end-to-end through the real dispatcher
        (kept, not removed) but the docstring must say what it actually
        exercises. See `test_experiment_tool_response_key_only_blocks` below
        for the case that genuinely isolates the key.

        Empty stdout before T2 (the dead-key defect this task fixed); blocks
        after T2."""
        repo, plan = repo_and_plan
        event = {
            "hook_event_name": "PostToolUse",
            "tool_name": "Skill",
            "tool_input": {"skill": "coding-team"},
            "tool_response": "done",
        }
        out, rc = _run_script(POSTTOOLUSE_DISPATCHER, event, cwd=repo)
        assert rc == 0
        parsed = json.loads(out) if out.strip() else None
        assert parsed is not None, f"expected block, got {out!r}"
        assert parsed.get("decision") == "block"
        reason = parsed.get("reason", "")
        assert "second-opinion" in reason.lower()
        assert str(plan) in reason

    def test_experiment_tool_response_key_only_blocks(self, repo_and_plan):
        """EXPERIMENT (key path): `tool_response` present with NO
        `hook_event_name` at all must block end-to-end through the real
        dispatcher + real hook.

        QA F2: this is the case `test_experiment_hook_event_name_path_blocks`
        no longer covers once T2 added the event-name disjunct — reverting
        `"tool_response"` out of the `has_result` tuple at
        coding-team-lifecycle.py:89 reintroduces the original dead-key
        defect, and only a key-only fixture like this one can catch it;
        the event-name fixture above would still pass."""
        repo, plan = repo_and_plan
        event = {
            "tool_name": "Skill",
            "tool_input": {"skill": "coding-team"},
            "tool_response": "done",
        }
        out, rc = _run_script(POSTTOOLUSE_DISPATCHER, event, cwd=repo)
        assert rc == 0
        parsed = json.loads(out) if out.strip() else None
        assert parsed is not None, f"expected block, got {out!r}"
        assert parsed.get("decision") == "block"
        reason = parsed.get("reason", "")
        assert "second-opinion" in reason.lower()
        assert str(plan) in reason


_RECORDING_HANDLER = """\
import os
import sys
from pathlib import Path

sys.stdin.read()
(Path(os.environ["CT_TEST_HANDLER_RUNS_DIR"]) / Path(__file__).name).write_text("ran")
"""


def _run_with_recording_handlers(
    fake_hooks_home: Path, tmp_path: Path, event: dict
) -> tuple[str, int, list[str]]:
    """Run the copied dispatcher on `event`; return (stdout, returncode, hook files run).

    Every hook file in a real copy of the hooks dir is replaced by a handler
    that records its own name, so whichever files the dispatcher starts for
    the event are the files that leave a record.
    """
    hooks = fake_hooks_home / ".claude" / "hooks"
    dispatcher = hooks / POSTTOOLUSE_DISPATCHER.name
    for hook_file in hooks.glob("*.py"):
        if hook_file != dispatcher:
            hook_file.write_text(_RECORDING_HANDLER)
    runs_dir = tmp_path / "handler-runs"
    runs_dir.mkdir()

    out, rc = _run_script(
        dispatcher,
        event,
        env={"HOME": str(fake_hooks_home), "CT_TEST_HANDLER_RUNS_DIR": str(runs_dir)},
    )
    return out, rc, sorted(path.name for path in runs_dir.iterdir())


class TestBashRoute:
    """A Bash PostToolUse starts exactly the registered Bash handlers."""

    def test_bash_route_runs_only_the_lint_and_ci_watch_handlers(
        self, fake_hooks_home, tmp_path
    ):
        """A Bash event starts the lint and CI-watch handlers and no other hook file."""
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "npm test"},
            "tool_response": {"stdout": "3 passed, 0 failed", "stderr": ""},
        }

        out, rc, ran = _run_with_recording_handlers(fake_hooks_home, tmp_path, event)

        assert rc == 0
        assert out == ""
        assert ran == ["ci-watch-arm.py", "lint-warning-enforcer.py"]


_WRITE_EDIT_TOOL_INPUTS = {
    "Write": {
        "file_path": "/tmp/test_acceptance_builder.py",
        "content": "def foo(): pass\n",
    },
    "Edit": {
        "file_path": "/tmp/test_acceptance_builder.py",
        "old_string": "def foo(): pass\n",
        "new_string": "def bar(): pass\n",
    },
}


class TestWriteRoute:
    """Test 7d: Write PostToolUse — no crash, and only the codesight handler runs."""

    @pytest.fixture
    def write_post_event(self):
        return {
            "tool_name": "Write",
            "tool_input": _WRITE_EDIT_TOOL_INPUTS["Write"],
            "tool_result": {"success": True},
        }

    @pytest.mark.parametrize("tool_name", ["Write", "Edit"])
    def test_write_route_runs_only_codesight(self, tool_name, fake_hooks_home, tmp_path):
        """A Write or Edit event starts codesight-hooks.py and no other hook file."""
        event = {
            "tool_name": tool_name,
            "tool_input": _WRITE_EDIT_TOOL_INPUTS[tool_name],
            "tool_result": {"success": True},
        }

        out, rc, ran = _run_with_recording_handlers(fake_hooks_home, tmp_path, event)

        assert rc == 0
        assert out == ""
        assert ran == ["codesight-hooks.py"]

    # HOME is a temp home in the two tests below so that whatever the Write|Edit
    # handlers write under HOME, now or after a later change, stays out of the
    # real one. (The test above runs a copy of the hooks dir under its own HOME.)
    def test_exits_0(self, write_post_event, hermetic_home):
        _, rc = _run_script(
            POSTTOOLUSE_DISPATCHER, write_post_event, env={"HOME": str(hermetic_home)}
        )
        assert rc == 0

    def test_no_block_decision(self, write_post_event, hermetic_home):
        out, _ = _run_script(
            POSTTOOLUSE_DISPATCHER, write_post_event, env={"HOME": str(hermetic_home)}
        )
        assert '"decision": "block"' not in out


class TestDisableEscapeHatch:
    """CT_POSTTOOLUSE_DISPATCHER_DISABLE=1 bypasses all handlers."""

    def test_disable_produces_no_output(self, hermetic_home):
        query_event = {
            "tool_name": "mcp__codesight__query",
            "tool_input": {"operation": "search-symbols", "params": {"repo": CODESIGHT_TEST_REPO}},
            "tool_result": {},
        }
        out, rc = _run_script(
            POSTTOOLUSE_DISPATCHER,
            query_event,
            env={"HOME": str(hermetic_home), "CT_POSTTOOLUSE_DISPATCHER_DISABLE": "1"},
        )
        assert rc == 0
        assert out == ""
        assert not _usage_log(hermetic_home).exists()


class TestUnknownToolName:
    def test_unknown_tool_exits_0_no_output(self):
        event = {"tool_name": "UnknownTool", "tool_input": {}, "tool_result": {}}
        out, rc = _run_script(POSTTOOLUSE_DISPATCHER, event)
        assert rc == 0
        assert out.strip() == ""

    def test_mcp_non_codesight_exits_0(self):
        event = {
            "tool_name": "mcp__some_other_tool",
            "tool_input": {},
            "tool_result": {},
        }
        out, rc = _run_script(POSTTOOLUSE_DISPATCHER, event)
        assert rc == 0
        assert out.strip() == ""
