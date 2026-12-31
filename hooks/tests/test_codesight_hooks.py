"""Tests for codesight-hooks.py hook."""

import hashlib
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import NamedTuple

import pytest

from .conftest import CODESIGHT_TEST_REPO

HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
CODESIGHT_HOOKS = HOOKS_DIR / "codesight-hooks.py"


def _run_agent_hook(event, *, home=None, cwd=None):
    """Run codesight-hooks.py as a subprocess with optional HOME/cwd override.
    Returns a namespace with .parsed/.stdout/.stderr/.returncode so tests use
    result.parsed like the existing run_hook fixture."""
    env = {**os.environ}
    if home is not None:
        env["HOME"] = str(home)
    cp = subprocess.run(
        [sys.executable, str(CODESIGHT_HOOKS)],
        input=json.dumps(event), capture_output=True, text=True,
        timeout=10, env=env, cwd=(str(cwd) if cwd else None),
    )
    try:
        parsed = json.loads(cp.stdout)
    except (json.JSONDecodeError, ValueError):
        parsed = None
    return types.SimpleNamespace(stdout=cp.stdout, stderr=cp.stderr,
                                 returncode=cp.returncode, parsed=parsed)


class TestPreToolUseAgentEdgeCases:
    def test_non_string_prompt_no_crash(self, run_hook):
        # Build event manually: prompt is a list (non-string truthy value).
        # make_event can't inject a non-string prompt because it guards on the
        # string value — construct the event dict directly.
        event = {"tool_name": "Agent", "tool_input": {"prompt": ["a list"]}}
        result = run_hook("codesight-hooks.py", event)
        assert result.returncode == 0
        # Guard must return without output — no crash, no hookSpecificOutput
        assert result.stdout.strip() == ""


class TestPreToolUseAgent:
    def test_injects_codesight_instruction_into_agent_prompt(self, make_event, tmp_path):
        proj = tmp_path / "src" / "proj"
        proj.mkdir(parents=True)
        event = make_event("Agent", prompt="Search for the function definition")
        result = _run_agent_hook(event, home=tmp_path, cwd=proj)
        assert result.parsed is not None
        # Should have hookSpecificOutput with updatedInput
        hook_output = result.parsed.get("hookSpecificOutput", {})
        updated = hook_output.get("updatedInput", {})
        assert "codesight" in updated.get("prompt", "").lower()
        assert "mcp__codesight__query" in updated.get("prompt", "")


class TestPostToolUseWrite:
    def test_no_output_for_non_src_path(self, run_hook, make_event):
        event = make_event(
            "Write",
            file_path="/tmp/some-file.txt",
            content="hello",
            tool_result="File written",
        )
        result = run_hook("codesight-hooks.py", event)
        # PostToolUse Write to non-~/src/ path should produce no output
        assert result.stdout.strip() == ""


class TestStyleInjection:
    def test_code_work_prompt_gets_style_injection(self, run_hook, make_event):
        """Agent prompt with code work signals gets style instruction appended."""
        event = make_event("Agent", prompt="Implement the login feature")
        result = run_hook("codesight-hooks.py", event)
        assert result.parsed is not None
        output = result.parsed.get("hookSpecificOutput", {})
        updated = output.get("updatedInput", {}).get("prompt", "")
        assert "code-style.md" in updated
        assert "golden-principles.md" in updated

    def test_non_code_prompt_no_style_injection(self, make_event, tmp_path):
        """Agent prompt without code signals does not get style injection."""
        proj = tmp_path / "src" / "proj"
        proj.mkdir(parents=True)
        event = make_event("Agent", prompt="Summarize the meeting notes")
        result = _run_agent_hook(event, home=tmp_path, cwd=proj)
        assert result.parsed is not None
        output = result.parsed.get("hookSpecificOutput", {})
        updated = output.get("updatedInput", {}).get("prompt", "")
        assert "MANDATORY SEARCH RULES" in updated  # codesight still injected
        assert "code-style.md" not in updated

    def test_design_prompt_gets_style_injection(self, run_hook, make_event):
        """Agent prompt with design/architecture signals gets style injection."""
        event = make_event("Agent", prompt="Design the database schema architecture")
        result = run_hook("codesight-hooks.py", event)
        assert result.parsed is not None
        output = result.parsed.get("hookSpecificOutput", {})
        updated = output.get("updatedInput", {}).get("prompt", "")
        assert "golden-principles.md" in updated


class TestNonAgentTool:
    def test_no_output_for_bash(self, run_hook, make_event):
        event = make_event("Bash", command="ls -la")
        result = run_hook("codesight-hooks.py", event)
        assert result.stdout.strip() == ""

    def test_no_output_for_read(self, run_hook, make_event):
        event = make_event("Read", file_path="/tmp/file.py")
        result = run_hook("codesight-hooks.py", event)
        assert result.stdout.strip() == ""


class TestFieldPreservation:
    """Regression: the merge must preserve non-prompt Agent fields (e.g. description).

    A prior bug emitted updatedInput={"prompt": ...} only, stripping the Agent
    tool's required `description` and causing every dispatch to fail schema
    validation. See update_input merge contract in _lib/output.py.
    """

    def test_preserves_other_agent_fields(self, make_event, tmp_path):
        proj = tmp_path / "src" / "proj"
        proj.mkdir(parents=True)
        event = make_event(
            "Agent",
            prompt="Search for the function definition",
            description="my subagent task",
            subagent_type="Explore",
            model="sonnet",
        )
        result = _run_agent_hook(event, home=tmp_path, cwd=proj)
        assert result.parsed is not None
        updated = result.parsed["hookSpecificOutput"]["updatedInput"]
        # Non-prompt fields survive the merge
        assert updated["description"] == "my subagent task"
        assert updated["subagent_type"] == "Explore"
        assert updated["model"] == "sonnet"
        # Prompt is still augmented with the injection
        assert "MANDATORY SEARCH RULES" in updated["prompt"]
        assert updated["prompt"].startswith("Search for the function definition")


class TestHandlePostQuery:
    """Tests for handle_post_query: mcp__codesight__query PostToolUse → TSV usage log.

    Runs the hook as a subprocess with HOME set to a tmp dir so the usage log
    resolves under tmp (HOME/.config/codesight-mcp/usage.log), keeping the real
    usage log unmodified.
    """

    def _run_hook(self, event: dict, tmp_home: Path) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(tmp_home)}
        return subprocess.run(
            [sys.executable, str(CODESIGHT_HOOKS)],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )

    def _usage_log(self, tmp_home: Path) -> Path:
        return tmp_home / ".config" / "codesight-mcp" / "usage.log"

    def _last_tsv_fields(self, tmp_home: Path) -> list[str]:
        return self._usage_log(tmp_home).read_text().splitlines()[-1].split("\t")

    def test_ok_status_appends_tsv_line(self, tmp_path):
        """Successful query appends a 5-field TSV line with status=ok."""
        event = {
            "tool_name": "mcp__codesight__query",
            "tool_input": {
                "operation": "search-symbols",
                "params": {"repo": CODESIGHT_TEST_REPO, "query": "dispatcher"},
            },
            "tool_result": {"success": True},
        }
        result = self._run_hook(event, tmp_path)
        assert result.returncode == 0
        fields = self._last_tsv_fields(tmp_path)
        assert len(fields) == 5, f"Expected 5 TSV fields, got {len(fields)}: {fields}"
        assert fields[1] == "search-symbols"
        assert fields[2] == CODESIGHT_TEST_REPO
        assert fields[3] == "dispatcher"
        assert fields[4] == "ok"

    def test_error_status_appends_tsv_line(self, tmp_path):
        """Query with is_error in tool_result appends a TSV line with status=error."""
        event = {
            "tool_name": "mcp__codesight__query",
            "tool_input": {
                "operation": "get-symbol",
                "params": {"repo": CODESIGHT_TEST_REPO, "query": "some_func"},
            },
            "tool_result": {"is_error": True, "content": "Error: not found"},
        }
        result = self._run_hook(event, tmp_path)
        assert result.returncode == 0
        fields = self._last_tsv_fields(tmp_path)
        assert len(fields) == 5, f"Expected 5 TSV fields, got {len(fields)}: {fields}"
        assert fields[1] == "get-symbol"
        assert fields[4] == "error"

    def test_symbol_id_fallback_for_query_column(self, tmp_path):
        """When params has symbol_id but no query, symbol_id is used for the query column."""
        event = {
            "tool_name": "mcp__codesight__query",
            "tool_input": {
                "operation": "get-symbol",
                "params": {"repo": CODESIGHT_TEST_REPO, "symbol_id": "MyClass.my_method"},
            },
            "tool_result": {"success": True},
        }
        result = self._run_hook(event, tmp_path)
        assert result.returncode == 0
        fields = self._last_tsv_fields(tmp_path)
        assert len(fields) == 5, f"Expected 5 TSV fields, got {len(fields)}: {fields}"
        assert fields[3] == "MyClass.my_method"

    def test_real_event_shape_appends_exactly_one_line(self, tmp_path):
        """A real PostToolUse event names itself and carries `tool_response`,
        never `tool_result` (docs/reports/2026-12-30-hook-contract-probe.md)."""
        event = {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__codesight__query",
            "tool_input": {
                "operation": "search-text",
                "params": {"repo": CODESIGHT_TEST_REPO, "query": "is_post_tool_use"},
            },
            "tool_response": {"content": [{"type": "text", "text": "2 matches"}]},
        }
        result = self._run_hook(event, tmp_path)
        assert result.returncode == 0
        assert result.stderr == ""
        usage_log = self._usage_log(tmp_path)
        assert usage_log.exists(), "the usage-log handler did not run for a real event shape"
        lines = usage_log.read_text().splitlines()
        assert len(lines) == 1
        assert lines[0].split("\t")[1:] == [
            "search-text", CODESIGHT_TEST_REPO, "is_post_tool_use", "ok",
        ]

    def _query_event(self, query: str, operation: str = "search-text") -> dict:
        return {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__codesight__query",
            "tool_input": {
                "operation": operation,
                "params": {"repo": CODESIGHT_TEST_REPO, "query": query},
            },
            "tool_response": {"content": [{"type": "text", "text": "0 matches"}]},
        }

    def test_tabs_and_line_breaks_in_a_field_cannot_forge_a_line(self, tmp_path):
        event = self._query_event("a\tb\nFAKE\tLINE", operation="search\r-text")
        result = self._run_hook(event, tmp_path)
        assert result.returncode == 0
        written = self._usage_log(tmp_path).read_bytes().decode("utf-8")
        assert written.endswith("\n")
        assert written.count("\n") == 1, f"more than one line was written: {written!r}"
        assert "\r" not in written
        fields = written[:-1].split("\t")
        assert len(fields) == 5, f"Expected 5 TSV fields, got {len(fields)}: {fields}"
        assert fields[1:] == ["search -text", CODESIGHT_TEST_REPO, "a b FAKE LINE", "ok"]

    def test_very_long_query_is_cut_short(self, tmp_path):
        result = self._run_hook(self._query_event("q" * 200_000), tmp_path)
        assert result.returncode == 0
        written = self._usage_log(tmp_path).read_bytes().decode("utf-8")
        assert written.count("\n") == 1
        assert len(written) < 1000
        query_field = written[:-1].split("\t")[3]
        assert query_field == "q" * 500 + "…"


REINDEX_WAIT_SECONDS = 10
ABSENCE_WAIT_SECONDS = 1.5
POLL_SECONDS = 0.05


def _wait_until(condition, seconds: float) -> bool:
    """Poll `condition` until it is true or `seconds` have passed; return its last value."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(POLL_SECONDS)
    return bool(condition())


def _process_is_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


PROJECT_MARKER_CONTENT = '[project]\nname = "proj"\n'
LOCK_SUFFIX = ".lock"
# How long a held stand-in waits for its release file before it gives up, in
# tenths of a second. A bound, so a test that dies cannot leave one running.
HOLD_LIMIT_TENTHS = 200


class StandInStart(NamedTuple):
    """What one run of the stand-in `codesight-mcp` recorded about itself."""

    pid: int
    process_group: int
    allowed_roots: str
    arguments: list[str]


class ReindexSandbox:
    """A temp HOME with one project under `src/`, a private TMPDIR, and a
    stand-in `codesight-mcp` first on PATH.

    The stand-in is a real executable. Each run records its pid, its process
    group, the one variable `CODESIGHT_ALLOWED_ROOTS` and its arguments in a
    file of its own under `starts/`, then exits. With `hold=True` it stays
    alive until `release()` (or its own time limit). The real binary is never
    started, and the real HOME is never read: `~/src/` and the usage log both
    resolve under `home`.
    """

    def __init__(self, root: Path, *, hold: bool = False):
        self.root = root
        self.home = root / "home"
        self.src = self.home / "src"
        self.project = self.src / "proj"
        self.tmpdir = root / "hook-tmp"
        self.starts_dir = root / "starts"
        self.release_file = root / "release-the-stand-in"
        self.reindex_log = self.tmpdir / "claude" / "codesight-reindex.log"
        partial_dir = root / "starts-partial"
        bin_dir = root / "bin"
        for directory in (self.project, self.tmpdir, self.starts_dir, partial_dir, bin_dir):
            directory.mkdir(parents=True)
        (self.project / "pyproject.toml").write_text(PROJECT_MARKER_CONTENT)
        self.written_file = self.project / "module.py"
        self.written_file.write_text("VALUE = 1\n")
        partial = shlex.quote(str(partial_dir))
        starts = shlex.quote(str(self.starts_dir))
        release = shlex.quote(str(self.release_file))
        script = (
            "#!/bin/sh\n"
            "process_group=$(ps -o pgid= -p $$)\n"
            # Written under another name and renamed, so a reader never sees half a file.
            "printf '%s\\n%s\\n%s\\n%s\\n' \"$$\" \"$process_group\" "
            f"\"${{CODESIGHT_ALLOWED_ROOTS-}}\" \"$*\" > {partial}/$$\n"
            f"mv {partial}/$$ {starts}/$$\n"
        )
        if hold:
            script += (
                "tenths=0\n"
                f"while [ ! -e {release} ] && [ \"$tenths\" -lt {HOLD_LIMIT_TENTHS} ]; do\n"
                "    sleep 0.1\n"
                "    tenths=$((tenths + 1))\n"
                "done\n"
            )
        stand_in = bin_dir / "codesight-mcp"
        stand_in.write_text(script)
        stand_in.chmod(0o755)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "TMPDIR": str(self.tmpdir),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        }
        # An ambient value would be inherited by the stand-in and read as the hook's.
        self.env.pop("CODESIGHT_ALLOWED_ROOTS", None)

    def write_event(self, file_path=None, hook_event_name: str = "PostToolUse") -> dict:
        target = str(file_path if file_path is not None else self.written_file)
        return {
            "hook_event_name": hook_event_name,
            "tool_name": "Write",
            "tool_input": {"file_path": target, "content": "VALUE = 1\n"},
            "tool_response": {"type": "create", "filePath": target},
        }

    def run_hook(self, event: dict) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CODESIGHT_HOOKS)],
            input=json.dumps(event), capture_output=True, text=True,
            timeout=10, env=self.env, cwd=str(self.home),
        )

    def state_path(self, project: Path) -> Path:
        """The debounce stamp the hook keeps for `project`; its lock is this plus `.lock`."""
        key = hashlib.md5(os.path.realpath(project).encode()).hexdigest()
        return self.tmpdir / f"codesight-reindex-{key}"

    def stamp_files(self) -> list[Path]:
        """Every debounce stamp in the TMPDIR (lock files are not stamps)."""
        return sorted(
            path for path in self.tmpdir.glob("codesight-reindex-*")
            if path.is_file() and path.suffix != LOCK_SUFFIX
        )

    def forget_stamps(self) -> None:
        """Remove the debounce stamps, so the debounce cannot explain a skipped start."""
        for stamp in self.stamp_files():
            stamp.unlink()

    def starts(self) -> list[StandInStart]:
        recorded = []
        for record in sorted(self.starts_dir.iterdir()):
            pid, process_group, allowed_roots, arguments = record.read_text().split("\n")[:4]
            recorded.append(
                StandInStart(int(pid), int(process_group), allowed_roots, arguments.split(" "))
            )
        return recorded

    def wait_for_starts(self, count: int) -> list[StandInStart]:
        assert _wait_until(lambda: len(self.starts()) >= count, REINDEX_WAIT_SECONDS), (
            f"expected {count} start(s) of the stand-in codesight-mcp, saw {len(self.starts())}"
        )
        return self.starts()

    def starts_nothing_more_than(self, count: int) -> bool:
        """True when no start beyond `count` shows up within the absence wait."""
        return not _wait_until(lambda: len(self.starts()) > count, ABSENCE_WAIT_SECONDS)

    def release(self) -> None:
        self.release_file.write_text("go\n")

    def wait_for_exit(self, pid: int) -> None:
        assert _wait_until(lambda: _process_is_gone(pid), REINDEX_WAIT_SECONDS), (
            f"the stand-in process {pid} is still running"
        )

    def finish(self) -> list[int]:
        """Release every held stand-in and wait for each recorded pid to be gone.
        Returns the pids that are still alive after the wait (expected: none)."""
        self.release()
        pids = [start.pid for start in self.starts()]
        _wait_until(lambda: all(_process_is_gone(pid) for pid in pids), REINDEX_WAIT_SECONDS)
        return [pid for pid in pids if not _process_is_gone(pid)]


@pytest.fixture
def make_reindex_sandbox(tmp_path):
    """Builds the test's `ReindexSandbox`; afterwards no stand-in it started is left running."""
    sandboxes = []

    def _make(*, hold: bool = False) -> ReindexSandbox:
        sandbox = ReindexSandbox(tmp_path, hold=hold)
        sandboxes.append(sandbox)
        return sandbox

    yield _make
    for sandbox in sandboxes:
        left_running = sandbox.finish()
        assert left_running == [], f"stand-in processes outlived the test: {left_running}"


@pytest.fixture
def reindex_sandbox(make_reindex_sandbox):
    return make_reindex_sandbox()


class TestPostWriteReindex:
    """A PostToolUse Write/Edit under `~/src/<project>/` starts a background reindex."""

    def _assert_clean_skip(self, sandbox, result):
        """The hook exited quietly, kept no debounce stamp and started nothing."""
        assert result.returncode == 0
        assert result.stderr == ""
        assert sandbox.starts_nothing_more_than(0), (
            f"the indexer was started: {sandbox.starts()}"
        )
        assert sandbox.stamp_files() == [], "the reindex handler got as far as its debounce stamp"

    def test_real_write_event_starts_the_reindex(self, reindex_sandbox):
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event())
        assert result.returncode == 0
        assert result.stderr == ""
        assert result.stdout.strip() == ""
        (start,) = reindex_sandbox.wait_for_starts(1)
        assert start.arguments == ["index", os.path.realpath(reindex_sandbox.project), "--no-ai"]
        assert reindex_sandbox.reindex_log.is_file(), (
            "the reindex log is not under the system temp dir (TMPDIR)"
        )

    def test_indexer_is_confined_to_the_resolved_src_root(self, reindex_sandbox):
        """`CODESIGHT_ALLOWED_ROOTS` is the one variable the binary reads for this."""
        assert reindex_sandbox.run_hook(reindex_sandbox.write_event()).returncode == 0
        (start,) = reindex_sandbox.wait_for_starts(1)
        assert start.allowed_roots == os.path.realpath(reindex_sandbox.src)

    def test_indexer_runs_in_a_process_group_of_its_own(self, reindex_sandbox):
        """A Ctrl-C in the session's process group must not reach the indexer."""
        assert reindex_sandbox.run_hook(reindex_sandbox.write_event()).returncode == 0
        (start,) = reindex_sandbox.wait_for_starts(1)
        # The hook subprocess is in this test process's group (nothing moved it).
        assert start.process_group != os.getpgrp()
        assert start.process_group == start.pid

    def test_dotdot_path_out_of_src_starts_nothing(self, reindex_sandbox):
        outside = reindex_sandbox.home / "outside"
        outside.mkdir()
        (outside / "pyproject.toml").write_text(PROJECT_MARKER_CONTENT)
        file_path = f"{reindex_sandbox.src}/../outside/a.py"
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event(file_path))
        self._assert_clean_skip(reindex_sandbox, result)

    def test_symlink_out_of_src_starts_nothing(self, reindex_sandbox):
        elsewhere = reindex_sandbox.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "pyproject.toml").write_text(PROJECT_MARKER_CONTENT)
        (reindex_sandbox.src / "link").symlink_to(elsewhere, target_is_directory=True)
        result = reindex_sandbox.run_hook(
            reindex_sandbox.write_event(reindex_sandbox.src / "link" / "a.py")
        )
        self._assert_clean_skip(reindex_sandbox, result)

    def test_src_itself_is_never_the_project(self, reindex_sandbox):
        """A marker in `~/src` must not turn a loose file into `index ~/src`."""
        (reindex_sandbox.src / "pyproject.toml").write_text(PROJECT_MARKER_CONTENT)
        loose = reindex_sandbox.src / "loose"
        loose.mkdir()
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event(loose / "a.py"))
        self._assert_clean_skip(reindex_sandbox, result)

    def test_sibling_directory_with_the_src_prefix_starts_nothing(self, reindex_sandbox):
        project = reindex_sandbox.home / "src-other" / "p"
        project.mkdir(parents=True)
        (project / "pyproject.toml").write_text(PROJECT_MARKER_CONTENT)
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event(project / "a.py"))
        self._assert_clean_skip(reindex_sandbox, result)

    def test_second_write_within_the_debounce_window_starts_nothing(self, reindex_sandbox):
        assert reindex_sandbox.run_hook(reindex_sandbox.write_event()).returncode == 0
        (start,) = reindex_sandbox.wait_for_starts(1)
        reindex_sandbox.wait_for_exit(start.pid)
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event())
        assert result.returncode == 0
        assert result.stderr == ""
        assert reindex_sandbox.starts_nothing_more_than(1)

    def test_no_second_indexer_while_one_is_running(self, make_reindex_sandbox):
        sandbox = make_reindex_sandbox(hold=True)
        assert sandbox.run_hook(sandbox.write_event()).returncode == 0
        (first,) = sandbox.wait_for_starts(1)

        sandbox.forget_stamps()
        result = sandbox.run_hook(sandbox.write_event())
        assert result.returncode == 0
        assert result.stderr == ""
        assert sandbox.starts_nothing_more_than(1), "a second indexer was started over a running one"
        assert not _process_is_gone(first.pid), "the first indexer ended before the overlap was tested"
        assert sandbox.stamp_files() == [], "a write that was skipped for the lock left a debounce stamp"

        sandbox.release()
        sandbox.wait_for_exit(first.pid)
        sandbox.forget_stamps()
        assert sandbox.run_hook(sandbox.write_event()).returncode == 0
        assert len(sandbox.wait_for_starts(2)) == 2

    def test_unusable_lock_file_skips_the_reindex_without_a_traceback(self, reindex_sandbox):
        lock_path = reindex_sandbox.state_path(reindex_sandbox.project)
        Path(f"{lock_path}{LOCK_SUFFIX}").mkdir()  # a directory cannot be opened for writing
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event())
        self._assert_clean_skip(reindex_sandbox, result)

    def test_pre_tool_use_write_with_a_stray_response_key_starts_nothing(self, reindex_sandbox):
        result = reindex_sandbox.run_hook(
            reindex_sandbox.write_event(hook_event_name="PreToolUse")
        )
        assert result.returncode == 0
        assert result.stderr == ""
        assert reindex_sandbox.stamp_files() == [], "the reindex handler ran for a PreToolUse event"
        assert reindex_sandbox.starts() == []

    def test_unwritable_log_dir_skips_the_reindex_without_a_traceback(self, reindex_sandbox):
        blocker = reindex_sandbox.tmpdir / "claude"
        blocker.write_text("a regular file where the log dir should be\n")
        result = reindex_sandbox.run_hook(reindex_sandbox.write_event())
        assert result.returncode == 0
        assert result.stderr == ""
        # The handler got as far as the log dir: it recorded the debounce stamp.
        assert len(reindex_sandbox.stamp_files()) == 1
        assert reindex_sandbox.starts_nothing_more_than(0), (
            "the reindex was started although its log could not be opened"
        )
        assert blocker.read_text() == "a regular file where the log dir should be\n"


class TestPreToolUseAgentWithEventName:
    """The Agent prompt injection is unchanged for events that name themselves."""

    def test_real_pre_tool_use_event_gets_the_injection(self, make_event, tmp_path):
        event = make_event(
            "Agent", prompt="Implement the login feature", hook_event_name="PreToolUse",
        )
        result = _run_agent_hook(event, home=tmp_path, cwd=tmp_path)
        assert result.parsed is not None
        assert "code-style.md" in result.parsed["hookSpecificOutput"]["updatedInput"]["prompt"]

    def test_stray_response_key_does_not_turn_it_into_a_post_event(self, make_event, tmp_path):
        event = make_event(
            "Agent", prompt="Implement the login feature", hook_event_name="PreToolUse",
            tool_response={"status": "completed"},
        )
        result = _run_agent_hook(event, home=tmp_path, cwd=tmp_path)
        assert result.parsed is not None
        assert "code-style.md" in result.parsed["hookSpecificOutput"]["updatedInput"]["prompt"]


def _load_module():
    """Load the hyphen-named codesight-hooks.py in-process for unit tests."""
    spec = importlib.util.spec_from_file_location("codesight_hooks", CODESIGHT_HOOKS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestCodesightPathGate:
    """The MANDATORY-codesight directive is injected only when cwd is under ~/src/.

    codesight-mcp only indexes repos under ~/src/, so the directive is an
    unfollowable order anywhere else. The STYLE directive is orthogonal and
    must still fire on code-work prompts regardless of cwd.
    """

    def test_pre_agent_injects_codesight_inside_src(self, make_event, tmp_path):
        proj = tmp_path / "src" / "proj"
        proj.mkdir(parents=True)
        event = make_event("Agent", prompt="find the function")
        result = _run_agent_hook(event, home=tmp_path, cwd=proj)
        assert result.parsed is not None
        updated = result.parsed["hookSpecificOutput"]["updatedInput"]["prompt"]
        assert "MANDATORY SEARCH RULES" in updated

    def test_pre_agent_omits_codesight_outside_src(self, make_event, tmp_path):
        event = make_event("Agent", prompt="find the function")
        result = _run_agent_hook(event, home=tmp_path, cwd=tmp_path)
        assert result.parsed is not None
        updated = result.parsed["hookSpecificOutput"]["updatedInput"]["prompt"]
        assert "MANDATORY SEARCH RULES" not in updated

    def test_pre_agent_style_present_outside_src(self, make_event, tmp_path):
        event = make_event("Agent", prompt="implement the login feature")
        result = _run_agent_hook(event, home=tmp_path, cwd=tmp_path)
        assert result.parsed is not None
        updated = result.parsed["hookSpecificOutput"]["updatedInput"]["prompt"]
        assert "code-style.md" in updated

    def test_pre_agent_omits_codesight_for_sibling_srcfoo(self, make_event, tmp_path):
        (tmp_path / "src").mkdir()
        proj = tmp_path / "srcfoo" / "proj"
        proj.mkdir(parents=True)
        event = make_event("Agent", prompt="find the function")
        result = _run_agent_hook(event, home=tmp_path, cwd=proj)
        assert result.parsed is not None
        updated = result.parsed["hookSpecificOutput"]["updatedInput"]["prompt"]
        assert "MANDATORY SEARCH RULES" not in updated

    def test_pre_agent_empty_prompt_unchanged(self):
        event = {"tool_name": "Agent", "tool_input": {"prompt": ""}}
        result = _run_agent_hook(event)
        assert result.stdout.strip() == ""
        assert result.stderr == ""

    def test_codesight_covers_cwd_false_on_getcwd_oserror(self, tmp_path):
        """A deleted cwd makes os.getcwd() raise a real OSError; the guard must
        swallow it and return False (fail off — do not inject the directive)."""
        mod = _load_module()
        gone = tmp_path / "gone"
        gone.mkdir()
        orig = os.getcwd()
        os.chdir(gone)
        try:
            gone.rmdir()  # cwd now deleted -> os.getcwd() raises OSError
            assert mod.codesight_covers_cwd() is False
        finally:
            os.chdir(orig)
