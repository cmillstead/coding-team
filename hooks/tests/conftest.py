"""Shared fixtures for hook tests."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import pytest

# The repo-root conftest.py: pytest loads it, as the module `conftest`, before
# this one for every invocation inside the repo.
from conftest import remove_basetemps_of_dead_processes, remove_dirs_of_dead_pids

__all__ = ["remove_basetemps_of_dead_processes"]  # re-exported for test_lib.py


HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/


def pytest_configure(config):
    """Register custom markers.

    pytest's tmp dirs are rooted at `<repo>/.pytest-tmp/<pid>/` by the
    repo-root conftest.py, not here: set from this file, the option only took
    effect when a path under hooks/tests/ was given on the command line. The
    `--run-llm-judge` / `--run-llm-eval` options are registered there for the
    same reason.
    """
    config.addinivalue_line(
        "markers",
        "llm_judge: marks tests that require real LLM calls (deselect with '-m \"not llm_judge\"')",
    )
    config.addinivalue_line(
        "markers",
        "smoke: Tier 1 agent smoke tests (structural validation, no LLM calls)",
    )


# ---------------------------------------------------------------------------
# Default-skip gate for expensive markers (llm_eval, llm_judge)
# ---------------------------------------------------------------------------

# Marker name -> the opt-in CLI flag (registered by pytest_addoption in the
# repo-root conftest.py) that unlocks it. Both markers are documented as "skipped by default" (see
# pytest.ini for llm_eval, conftest's --run-llm-judge help text) but neither
# marker had an actual collection-time skip mechanism wired up, so a bare
# `pytest` collected AND RAN them, spawning the real `claude` CLI.
_GATED_MARKERS = {
    "llm_eval": "run_llm_eval",
    "llm_judge": "run_llm_judge",
}


def pytest_collection_modifyitems(config, items):
    """Skip llm_eval/llm_judge tests by default unless explicitly opted in.

    A test is left ungated (allowed to run) if the caller passed the marker's
    matching `--run-<marker>` flag, or explicitly requested the marker via
    `-m <marker>` (e.g. `pytest -m llm_eval`), which is an unambiguous signal
    the caller wants those tests to execute.
    """
    markexpr = config.option.markexpr or ""
    for marker_name, flag_dest in _GATED_MARKERS.items():
        opted_in = config.getoption(flag_dest, default=False) or marker_name in markexpr
        if opted_in:
            continue
        skip_marker = pytest.mark.skip(
            reason=(
                f"{marker_name}: needs real claude CLI; pass --run-{marker_name.replace('_', '-')} "
                f"or -m {marker_name} to run"
            )
        )
        for item in items:
            if item.get_closest_marker(marker_name) is not None:
                item.add_marker(skip_marker)


# ---------------------------------------------------------------------------
# C5 hermeticity — session-start env scrub
# ---------------------------------------------------------------------------

# Flags that, when set in the ambient process env, leak into every subprocess
# spawned via _run()'s {**os.environ, **env} merge and silently bypass write-guard
# "should block" tests. Popped at session start so the scrubbed
# os.environ is the BASE every test inherits. Tests that explicitly pass
# env={"FLAG": "1"} still WIN because the _run() merge layers their explicit
# values OVER the scrubbed base.
_WRITE_GUARD_AMBIENT_FLAGS = (
    "WRITE_GUARD_ALLOW_INSTRUCTION_EDIT",
    "WRITE_GUARD_ALLOW_MIGRATION_EDIT",
    # Turns every expected phase-gate block into an allow, and each allow
    # appends a line to the phase-gate override log.
    "WRITE_GUARD_ALLOW_PHASE_SKIP",
    # P1-5: CODING_TEAM_MAIN_ROOT is honored only when paired with a truthy
    # CODING_TEAM_TEST_SEAM (see _lib/active_plan.py's _test_seam_root()).
    # Both are scrubbed here so an ambient leftover of either cannot leak
    # into a "should use real git discovery" test and silently redirect it.
    "CODING_TEAM_MAIN_ROOT",
    "CODING_TEAM_TEST_SEAM",
)


@pytest.fixture(scope="session", autouse=True)
def scrub_write_guard_ambient_flags():
    """Pop write-guard override flags from os.environ for the duration of the session.

    Removes every flag in _WRITE_GUARD_AMBIENT_FLAGS from the process
    environment at session start and restores them at teardown.
    This ensures that any ambient flag (e.g. set in settings.json or the user's
    shell) does not leak into "should block" subprocess tests.

    Tests that explicitly pass env={"WRITE_GUARD_ALLOW_*": "1"} to _run() are
    unaffected — the {**os.environ, **env} merge in _run() layers their explicit
    values over the scrubbed base, so explicit overrides still take precedence.
    """
    saved = {flag: os.environ.pop(flag, None) for flag in _WRITE_GUARD_AMBIENT_FLAGS}
    yield
    for flag, value in saved.items():
        if value is not None:
            os.environ[flag] = value
        else:
            os.environ.pop(flag, None)


# ---------------------------------------------------------------------------
# Hermetic run — pinned session id, temp HOME views of the hooks
# ---------------------------------------------------------------------------

# Hooks key their state files on these, in this priority order (_lib/state.py).
_SESSION_ID_VARS = ("CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")

# The only shape of id this suite ever makes for a whole run, and therefore the
# only shape whose state files it may delete.
_PYTEST_SESSION_ID_RE = re.compile(r"pytest-[0-9a-f]{32}")

# Where _lib/state.py's get_state_file() puts session-keyed state.
SESSION_STATE_DIR = Path("/tmp")

# Never copied into a copy of the hooks dir: the tests themselves and tool caches.
HOOKS_COPY_IGNORE = ("tests", "__pycache__", ".ruff_cache", ".mypy_cache", ".pytest_cache")

# Resolved at import, before any test points HOME somewhere else.
_REAL_HOME = Path.home()

# Real files a hook appends to when a test reaches it without a temp HOME.
# The suite only ever READS these (see `real_log_tripwire`).
REAL_APPEND_ONLY_LOGS = (
    _REAL_HOME / ".claude" / "security" / "phase-gate-overrides.log",
    _REAL_HOME / ".config" / "codesight-mcp" / "usage.log",
    _REAL_HOME / ".claude" / "logs" / "engram-delivery.jsonl",
)

# A run's private TMPDIR is `<temp root>/coding-team-pytest-<pid>-<8 chars>`;
# the 8 chars are `tempfile.mkdtemp`'s (lower-case letters, digits, underscore).
RUN_TMPDIR_PREFIX = "coding-team-pytest-"
RUN_TMPDIR_SUFFIX_PATTERN = "[a-z0-9_]{8}"
_RUN_TMPDIR_NAME_RE = re.compile(
    rf"{re.escape(RUN_TMPDIR_PREFIX)}(\d{{1,10}})-{RUN_TMPDIR_SUFFIX_PATTERN}"
)

# The `repo` value of every codesight query event this suite builds. A usage-log
# line is `time<TAB>operation<TAB>repo<TAB>query<TAB>status` (codesight-hooks.py's
# handle_post_query): no session id and no path, so this value is the only thing
# that can tell one of the suite's lines from a live session's.
CODESIGHT_TEST_REPO = "ct-pytest-repo"

# How an engram-delivery line starts its session id when a test made the id:
# `tmp_state_dir` makes `test-…`, test_engram_pretool_inject.py `t-…`, and
# test_pretooluse_dispatcher.py `disp-…`. The injector writes the line with
# `json.dumps`, so the key and the opening of the value appear exactly like
# this. A live id is a UUID and cannot start with any of the three.
TEST_SESSION_ID_LOG_MARKERS = (
    '"session_id": "test-',
    '"session_id": "t-',
    '"session_id": "disp-',
)

# The two logs with a rule of their own in `_line_is_from_a_test_run`, by file name.
USAGE_LOG_NAME = "usage.log"
DELIVERY_LOG_NAME = "engram-delivery.jsonl"
_USAGE_LOG_REPO_COLUMN = 2


def session_state_key(session_id: str) -> str:
    """The 12-hex key _lib/state.py's get_state_file() puts in a state file name."""
    return hashlib.sha256(session_id.encode()).hexdigest()[:12]


@contextmanager
def _session_id_env(session_id: str):
    """Set both session-id vars to `session_id`; put back what was there on exit."""
    saved = {var: os.environ.get(var) for var in _SESSION_ID_VARS}
    for var in _SESSION_ID_VARS:
        os.environ[var] = session_id
    try:
        yield
    finally:
        for var, value in saved.items():
            if value is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = value


def remove_session_state_files(
    session_id: str, state_dir: Path = SESSION_STATE_DIR
) -> list[Path]:
    """Delete the state files of one pytest-made session id; return what was removed.

    Matches only names that carry the FULL 12-hex key of `session_id`, and
    refuses any id that is not `pytest-<32 hex>`. Such an id exists only inside
    the run that generated it, so a match can only be a file that run created;
    a live session's id can never be passed here by accident. Directories are
    left alone. A file that cannot be removed (another user's, in a sticky
    `/tmp`) or is already gone is skipped and not reported: cleanup is best
    effort and must not turn a green run red.
    """
    if not _PYTEST_SESSION_ID_RE.fullmatch(session_id):
        raise ValueError(
            f"refusing to delete state files for a session id this suite did not make: "
            f"{session_id!r}"
        )
    key = session_state_key(session_id)
    removed = []
    for candidate in state_dir.glob(f"*{key}*"):
        if candidate.is_dir() and not candidate.is_symlink():
            continue
        try:
            candidate.unlink()
        except OSError:
            continue  # best effort, see the docstring
        removed.append(candidate)
    return removed


class LogPosition(NamedTuple):
    """Which file a log path named at one moment, and how long that file was."""

    inode: int | None  # None: there was no file
    size: int


def log_positions(paths) -> dict[Path, LogPosition]:
    """Inode and byte size of each path right now; a missing file is `(None, 0)`."""
    positions = {}
    for path in paths:
        try:
            info = path.stat()
            positions[path] = LogPosition(info.st_ino, info.st_size)
        except OSError:
            positions[path] = LogPosition(None, 0)
    return positions


def _line_is_from_a_test_run(log_name: str, line: str, markers) -> bool:
    """Whether one appended line of the log named `log_name` was written by a test.

    `markers` count anywhere in the line, in every log. The suite's fixed
    values count only where the owning hook puts them, so a live session that
    merely mentions one (a codesight search for `ct-pytest-repo`, a query that
    quotes `"session_id": "t-…`) does not trip a clean run:

    - usage.log: the repo column is exactly `CODESIGHT_TEST_REPO`;
    - engram-delivery.jsonl: the line carries a `TEST_SESSION_ID_LOG_MARKERS` entry.
    """
    if any(marker in line for marker in markers):
        return True
    if log_name == USAGE_LOG_NAME:
        columns = line.split("\t")
        return (
            len(columns) > _USAGE_LOG_REPO_COLUMN
            and columns[_USAGE_LOG_REPO_COLUMN] == CODESIGHT_TEST_REPO
        )
    if log_name == DELIVERY_LOG_NAME:
        return any(marker in line for marker in TEST_SESSION_ID_LOG_MARKERS)
    return False


def lines_leaked_into_logs(positions_at_start: dict[Path, LogPosition], markers) -> list[str]:
    """Lines appended to the logs since `positions_at_start` that a test run wrote.

    Read-only. Only the bytes past each recorded size are read, and a line
    counts only when it carries one of `markers` or meets the rule of the log
    it is in (`_line_is_from_a_test_run`). Growth by itself is not a leak: live
    sessions append to the same files while the suite runs. A log that was
    rotated is read from its start, because all of it is new: that is a path
    that now names another file (the inode changed) or a file that is shorter
    than recorded. A missing or unreadable file has nothing to report.
    """
    wanted = [marker for marker in markers if marker]
    leaked = []
    for path, at_start in positions_at_start.items():
        try:
            with path.open("rb") as log:
                now = os.fstat(log.fileno())
                if now.st_ino == at_start.inode and now.st_size >= at_start.size:
                    log.seek(at_start.size)
                appended = log.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in appended.splitlines():
            if _line_is_from_a_test_run(path.name, line, wanted):
                leaked.append(f"{path}: {line}")
    return leaked


def remove_run_tmpdirs_of_dead_runs(temp_root: Path) -> list[Path]:
    """Remove the private TMPDIRs of pytest runs that were killed; return them.

    A run that is killed outright (SIGKILL, a timeout in whatever started it)
    never reaches its teardown and leaves its dir behind. The name
    carries the pid of the run that made it; a dir goes only when it is this
    user's, is a real dir, and no process with that pid exists any more. The
    rule is the repo-root conftest.py's, which sweeps `<repo>/.pytest-tmp/`
    with it as well.
    """
    return remove_dirs_of_dead_pids(temp_root, _RUN_TMPDIR_NAME_RE)


@pytest.fixture(scope="session", autouse=True)
def run_tmpdir():
    """Give the whole run its own TMPDIR, outside any repo, removed at teardown.

    Hooks drop files into `tempfile.gettempdir()` (one active-plan cache file
    per repo a test builds, baseline sidecars) and nothing removes them, so a
    full run left dozens of files in the user's real temp dir. Every hook
    subprocess inherits TMPDIR, and `tempfile.tempdir` is reset so in-process
    calls follow it as well. The dir is made with `mkdtemp` in the real temp
    root, not under pytest's basetemp, because that lies inside this git repo
    and several tests need a temp dir that is in no repo.
    """
    temp_root = Path(tempfile.gettempdir())
    remove_run_tmpdirs_of_dead_runs(temp_root)
    run_dir = Path(tempfile.mkdtemp(prefix=f"{RUN_TMPDIR_PREFIX}{os.getpid()}-", dir=temp_root))
    saved_env = os.environ.get("TMPDIR")
    saved_cached = tempfile.tempdir
    os.environ["TMPDIR"] = str(run_dir)
    tempfile.tempdir = None  # the documented override; None means "work it out again"
    try:
        yield run_dir
    finally:
        if saved_env is None:
            os.environ.pop("TMPDIR", None)
        else:
            os.environ["TMPDIR"] = saved_env
        tempfile.tempdir = saved_cached
        shutil.rmtree(run_dir, ignore_errors=True)
        if os.path.lexists(run_dir):
            warnings.warn(
                f"this run's private TMPDIR could not be removed and is left behind: {run_dir}",
                stacklevel=1,
            )


@pytest.fixture(scope="session", autouse=True)
def isolated_git_config(run_tmpdir):
    """Keep every git the suite starts away from the developer's git settings.

    The hooks ask git for configuration (`push.default`, `remote.*.push`), and
    the fixtures build repos with it, so a global `push.default=matching`,
    `commit.gpgsign` or `core.hooksPath` changed what tests saw. For the whole
    run `GIT_CONFIG_GLOBAL` names an empty file in the run's own TMPDIR and
    `GIT_CONFIG_NOSYSTEM=1` switches the system file off; both are restored at
    teardown. Every subprocess inherits them, and a helper that builds a
    minimal env must pass them on (`_BARE_ENV_KEYS` in
    test_git_safety_guard.py).

    A fixture that needs `user.name`, `user.email` or `init.defaultBranch`
    sets it in its own temp repo (`git -C <repo> config ...`, `git -c ...`,
    `git init -b <branch>`), never globally. HOME is left as it is.
    """
    empty_config = run_tmpdir / "gitconfig"
    empty_config.touch()
    wanted = {"GIT_CONFIG_GLOBAL": str(empty_config), "GIT_CONFIG_NOSYSTEM": "1"}
    saved = {name: os.environ.get(name) for name in wanted}
    os.environ.update(wanted)
    try:
        yield empty_config
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def engram_seam_env() -> dict[str, str]:
    """Env that keeps a PreToolUse dispatch away from the real engram and its real log.

    pretooluse-dispatcher.py chains every Read/Edit/Write to
    engram-pretool-inject.py, which runs the `engram` binary and appends a line
    to `~/.claude/logs/engram-delivery.jsonl`. With these two variables the
    binary is one that does not exist (the injector fails open: "engram-error")
    and the line goes to a file in the run's own TMPDIR. A test that needs a
    working engram passes its own values on top.
    """
    return {
        "ENGRAM_PRETOOL_BIN": "/nonexistent/engram",
        "ENGRAM_DELIVERY_LOG": str(Path(tempfile.gettempdir()) / "engram-delivery.jsonl"),
    }


@pytest.fixture(scope="session", autouse=True)
def pinned_session_id():
    """Give the whole run its own session id, so no test shares state with a live session.

    Hooks key their `/tmp` state files (verification record, engram dedup) on
    the session id. Under Claude Code the ambient id is the
    LIVE session's, so any test that ran a hook without `tmp_state_dir` wrote
    into the state the real commit gate reads. Both id vars are set to
    `pytest-<uuid4 hex>` for the run and restored at teardown, and the state
    files carrying that id's key are removed. `tmp_state_dir` still layers a
    per-test id on top (it saves and restores whatever it finds).
    """
    session_id = f"pytest-{uuid.uuid4().hex}"
    try:
        with _session_id_env(session_id):
            yield session_id
    finally:
        remove_session_state_files(session_id)


def tripwire_markers(session_id: str, basetemp: Path, run_dir: Path) -> tuple[str, ...]:
    """What marks a line, in any log, as written by a run with this id and these temp dirs.

    The values that are the same in every run (`CODESIGHT_TEST_REPO`,
    `TEST_SESSION_ID_LOG_MARKERS`) are not here: `_line_is_from_a_test_run`
    looks for each only in the log, and the place, its hook writes it.
    """
    return (
        session_id,
        # With the separator: `…/.pytest-tmp/123` is also how `…/.pytest-tmp/1234/` starts.
        f"{basetemp}{os.sep}",
        str(run_dir),
        str(run_dir.resolve()),
    )


@pytest.fixture(scope="session", autouse=True)
def real_log_tripwire(pinned_session_id, run_tmpdir, tmp_path_factory):
    """Fail the run if a line that one of its tests wrote shows up in a real log.

    Records each real log's inode and size at session start and, at teardown,
    reads only what was appended since. The logs are never written, truncated
    or cleaned here.

    This is a PARTIAL detector. The acceptance check for a hermetic run stays
    the line count of each log before and after the run. It sees a line only
    when the line carries one of these markers:

    - in any of the logs: this run's session id, its basetemp path or its
      private TMPDIR path (phase-gate lines name the file that was edited;
      engram-delivery lines name the file and the session id);
    - in usage.log only: a repo column that is exactly `CODESIGHT_TEST_REPO`,
      the `repo` of the suite's codesight query events (a usage-log line has
      no id and no path). The same text in the query column is a live
      session's search and is not a leak;
    - in engram-delivery.jsonl only: a session id a test made for itself
      (`TEST_SESSION_ID_LOG_MARKERS`).

    What it cannot see:

    - a usage-log line from a query event that does not use
      `CODESIGHT_TEST_REPO`;
    - a phase-gate line for a file outside the run's temp dirs;
    - an engram-delivery line whose session id is none of the above and whose
      file is outside the run's temp dirs (a test that sets an id of another
      shape, e.g. `brief-A`, and edits `/f.py`);
    - a line a child pytest wrote under its own session id and its own temp
      dirs (the child's tripwire is the one that sees it);
    - anything written outside these three logs.

    It does not react to the bare name `.pytest-tmp`: a live session that
    edits a file under some other run's `.pytest-tmp/<pid>/` logs such a line
    legitimately. The last two kinds of marker are the same in every run of
    this suite, so a leak from another run going on at the same time trips
    this one too.
    """
    positions_at_start = log_positions(REAL_APPEND_ONLY_LOGS)
    yield
    markers = tripwire_markers(pinned_session_id, tmp_path_factory.getbasetemp(), run_tmpdir)
    leaked = lines_leaked_into_logs(positions_at_start, markers)
    if leaked:
        shown = "\n".join(leaked[:20])
        pytest.fail(
            f"{len(leaked)} line(s) from this test run were appended to real logs "
            f"(a test ran a hook against the real HOME):\n{shown}",
            pytrace=False,
        )


@pytest.fixture
def hermetic_home(tmp_path):
    """Temp HOME whose `.claude/hooks` is a symlink to the repo hooks dir.

    Pass it as `env={"HOME": str(hermetic_home)}` to a hook or dispatcher
    subprocess: handlers resolve through `$HOME/.claude/hooks` to the real
    code, while everything a hook writes under HOME (usage logs, audit logs)
    lands in the temp dir.

    READ-ONLY view of the real hooks: never create or replace a file under
    `.claude/hooks` here, because a write follows the symlink and lands in the
    live `hooks/` directory. To plant or overwrite a handler use
    `fake_hooks_home`.
    """
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "hooks").symlink_to(HOOKS_DIR, target_is_directory=True)
    return home


@pytest.fixture
def fake_hooks_home(tmp_path):
    """Temp HOME whose `.claude/hooks` is a real COPY of the repo hooks dir.

    Nothing in it is a symlink, so a test may overwrite or add any file (a
    planted handler, a broken `_lib/output.py`) without touching the live
    hooks. Dispatchers run from this copy resolve their handlers to the copy.
    """
    home = tmp_path / "fakehome"
    shutil.copytree(
        HOOKS_DIR,
        home / ".claude" / "hooks",
        ignore=shutil.ignore_patterns(*HOOKS_COPY_IGNORE),
    )
    return home


@dataclass
class HookResult:
    stdout: str
    stderr: str
    returncode: int
    parsed: dict | None


@pytest.fixture
def hooks_dir():
    """Return the hooks directory path."""
    return HOOKS_DIR


@pytest.fixture
def run_hook(hooks_dir):
    """Return a callable that runs a hook via subprocess with JSON event on stdin."""
    def _run(hook_name: str, event: dict) -> HookResult:
        result = subprocess.run(
            ["python3", str(hooks_dir / hook_name)],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            timeout=10,
        )
        try:
            parsed = json.loads(result.stdout)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        return HookResult(
            stdout=result.stdout,
            stderr=result.stderr,
            returncode=result.returncode,
            parsed=parsed,
        )
    return _run


@pytest.fixture
def make_event():
    """Return a callable that builds hook event dicts.

    `hook_event_name` and `tool_response` are what a real event carries (see
    docs/reports/2026-12-30-hook-contract-probe.md); `tool_result` builds the
    older hand-made shape. Any other keyword goes into the tool input.
    """
    def _make(tool_name: str, *, command: str = "", file_path: str = "",
              new_string: str = "", content: str = "", skill: str = "",
              prompt: str = "", tool_result=None, tool_response=None,
              hook_event_name: str = "", **kwargs) -> dict:
        tool_input = {}
        if tool_name == "Bash" and command:
            tool_input["command"] = command
        if tool_name in ("Edit", "Write", "Read") and file_path:
            tool_input["file_path"] = file_path
        if tool_name == "Edit" and new_string:
            tool_input["new_string"] = new_string
        if tool_name == "Write" and content:
            tool_input["content"] = content
        if tool_name == "Skill" and skill:
            tool_input["skill"] = skill
        if tool_name == "Agent" and prompt:
            tool_input["prompt"] = prompt
        # Merge any extra kwargs into tool_input
        tool_input.update(kwargs)

        event = {"tool_name": tool_name, "tool_input": tool_input}
        if hook_event_name:
            event["hook_event_name"] = hook_event_name
        if tool_response is not None:
            event["tool_response"] = tool_response
        if tool_result is not None:
            event["tool_result"] = tool_result
        return event
    return _make


@pytest.fixture
def tmp_state_dir(tmp_path):
    """Set session env vars to a unique test value and clean up state files after.

    Overrides both CLAUDE_CODE_SESSION_ID (preferred) and CLAUDE_SESSION_ID (legacy)
    so that get_session_id() uses the test-controlled value in subprocess hooks.
    """
    test_session_id = f"test-{uuid.uuid4().hex[:12]}"
    try:
        with _session_id_env(test_session_id):
            yield test_session_id
    finally:
        # Clean up state files created with this session id
        for state_file in SESSION_STATE_DIR.glob(f"*{session_state_key(test_session_id)}*"):
            try:
                state_file.unlink()
            except OSError:
                continue  # best effort: a file that is gone or not ours stays
