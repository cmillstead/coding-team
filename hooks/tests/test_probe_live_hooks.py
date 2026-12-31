"""Tests for scripts/probe-live-hooks.sh.

The probe is the safety tool run after every edit to a live hook, so it has to
be shown answering BOTH ways: PASS on healthy hooks, and FAIL (naming the right
probe) on each kind of damage: a guard that crashes, one that has gone silent,
one that blocks everything, one that allows everything, a route that is gone,
and a handler whose failure a dispatcher hides.

Every test runs the real script as a subprocess with a temp HOME. Damage is
always done to a real COPY of the hooks dir, never to the repo's own hooks/.
Several kinds of damage that fail different probes share one copy and one run,
because a run takes several seconds; each test then asserts on its own FAIL line.
A check that one probe function can show is run alone: the test sources the
script and calls setup, that function and finish.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
REPO_ROOT = HOOKS_DIR.parent
PROBE_SCRIPT = REPO_ROOT / "scripts" / "probe-live-hooks.sh"

PASS_LINE = "probe-live-hooks: PASS"
FAIL_PREFIX = "probe-live-hooks: FAIL ("

# Hook wording the probe keys on (the script holds each in one variable).
# Plan Task 17 reworks the commit gate: update COMMIT_GATE_MARKER with it.
COMMIT_GATE_MARKER = "PRE-COMPLETION CHECKLIST FAILED"
MOCK_BLOCK_MARKER = "BLOCKED: Mock usage detected"
AGENT_PLAN_BLOCK_MARKER = "BLOCKED: dispatching an implementer to execute a PAUL plan"
SKILL_GATE_BLOCK_MARKER = "Second-opinion gate:"
PROMPT_GUARD_BLOCK_MARKER = "BLOCKED: /paul:apply requires a fresh Codex plan-review PASS"
UNHEALTHY_MARKER = "unhealthy hook(s) detected"
CANARY_NAME = "probe-live-hooks-canary.py"

PRE_EDIT = "pretooluse-dispatcher Edit"
PRE_BASH = "pretooluse-dispatcher Bash"
PRE_AGENT = "pretooluse-dispatcher Agent"
PRE_READ = "pretooluse-dispatcher Read"
PRE_SKILL = "pretooluse-dispatcher Skill"
COMMIT_PROBE = "pretooluse-dispatcher commit (must block)"
MOCK_EDIT_PROBE = "pretooluse-dispatcher mock Edit (must block)"
PRE_TEST_EDIT = "pretooluse-dispatcher clean test-file Edit"
AGENT_PLAN_PROBE = "pretooluse-dispatcher Agent plan dispatch (must block)"
PLAN_START = "pretooluse-dispatcher plan start Edit"
PLAN_CLEAN = "pretooluse-dispatcher plan completion Edit, clean tree"
PLAN_DIRTY = "pretooluse-dispatcher plan completion Edit, uncommitted work (must block)"
GATE_PRE_TESTS = "pretooluse-dispatcher Bash pytest -q"
GATE_POST_TESTS = "posttooluse-dispatcher Bash pytest -q"
GATE_PRE_LINT = "pretooluse-dispatcher Bash ruff check ."
GATE_POST_LINT = "posttooluse-dispatcher Bash ruff check ."
COMMIT_ALLOWED = "pretooluse-dispatcher commit after tests and lint"
POST_BASH = "posttooluse-dispatcher Bash (must answer)"
POST_EDIT = "posttooluse-dispatcher Edit"
POST_SKILL = "posttooluse-dispatcher Skill"
SKILL_GATE = "posttooluse-dispatcher Skill coding-team, open plan (must block)"
SKILL_NO_PLAN = "posttooluse-dispatcher Skill coding-team, no open plan"
SESSION_START = "session-start-dispatcher"
PROMPT_GUARD = "prompt-dispatcher /paul:apply (must block)"
PROMPT_BENIGN = "prompt-dispatcher benign prompt"
DISPATCHER_PROBES = [
    PRE_EDIT, PRE_BASH, PRE_AGENT, PRE_READ, PRE_SKILL, COMMIT_PROBE, MOCK_EDIT_PROBE,
    PRE_TEST_EDIT, AGENT_PLAN_PROBE, PLAN_START, PLAN_CLEAN, PLAN_DIRTY, GATE_PRE_TESTS,
    GATE_POST_TESTS, GATE_PRE_LINT, GATE_POST_LINT, COMMIT_ALLOWED, POST_BASH, POST_EDIT,
    POST_SKILL, SKILL_GATE, SKILL_NO_PLAN, SESSION_START, PROMPT_GUARD, PROMPT_BENIGN,
]

# Hooks the dispatchers load from their own resolved directory; the live
# ~/.claude/hooks has no entry for them.
SOURCE_ONLY_HOOKS = {"clean-tree-gate.py", "engram-pretool-inject.py", "engram-session-start.py"}

# prompt-dispatcher.py names its hooks by absolute path under this directory,
# whatever HOME is. A copy is re-pointed at itself, so no test reads it.
HARD_CODED_HOOKS_PREFIX = "/Users/cevin/.claude/hooks/"
# Hooks prompt-dispatcher.py routes to that live outside this repo.
NON_REPO_PROMPT_HOOKS = ("session-capture-check.py", "proactive-recall.py", "mid-session-recall.py")

IGNORED_IN_COPIES = ("tests", "__pycache__", ".ruff_cache", ".mypy_cache", ".pytest_cache")

# Variables a hook must never see when the probe runs it. The witness guard
# below crashes if one is visible, so an unscrubbed variable turns PASS into FAIL.
FORBIDDEN_IN_HOOK_ENV = [
    "WRITE_GUARD_ALLOW_INSTRUCTION_EDIT",
    "WRITE_GUARD_ALLOW_MIGRATION_EDIT",
    "WRITE_GUARD_ALLOW_PHASE_SKIP",
    "CODING_TEAM_MAIN_ROOT",
    "CODING_TEAM_TEST_SEAM",
    "CT_PRETOOLUSE_DISPATCHER_DISABLE",
    "CT_PRETOOLUSE_DISPATCHER_SKIP",
    "CT_POSTTOOLUSE_DISPATCHER_DISABLE",
    "CT_POSTTOOLUSE_DISPATCHER_SKIP",
    "CT_SESSION_DISPATCHER_DISABLE",
    "CT_PROMPT_DISPATCHER_DISABLE",
    "CT_PROMPT_DISPATCHER_SKIP",
    "CT_ENGRAM_INJECT_PATH",
    "CT_CI_WATCH_DISABLE",
    "PAUL_APPLY_GATE_DISABLE",
    "ENGRAM_PRETOOL_BIN",
    "ENGRAM_PRETOOL_SCORE_FLOOR",
    "PROBE_WITNESS_CONTROL",  # never scrubbed: proves the witness can fail a run
]

# Stands in for git-safety-guard.py in a copy. It checks the environment the
# probe gives a hook, then runs the real guard (kept beside it), so every guard
# probe still gets the real answer. Any GIT_* variable counts as a leak. The
# probe's temp dir is the parent of the TMPDIR it hands to hooks.
WITNESS_GUARD = f'''\
import os
import re
import runpy
import sys
from pathlib import Path

FORBIDDEN = {FORBIDDEN_IN_HOOK_ENV!r}
work_dir = os.path.dirname(os.path.realpath(os.environ.get("TMPDIR", "/nonexistent/tmp")))


def inside_work_dir(path):
    return (os.path.realpath(path) + os.sep).startswith(work_dir + os.sep)


problems = sorted(name for name in os.environ if name in FORBIDDEN or name.startswith("GIT_"))
if not re.fullmatch(r"probe-live-hooks\\.\\w{{8}}", os.path.basename(work_dir)):
    problems.append("TMPDIR is not a directory of the probe temp dir")
if not inside_work_dir(os.environ.get("ACTIVE_PLAN_CACHE_FILE", "/")):
    problems.append("ACTIVE_PLAN_CACHE_FILE is not inside the probe temp dir")
if not inside_work_dir(os.environ.get("ENGRAM_DELIVERY_LOG", "/")):
    problems.append("ENGRAM_DELIVERY_LOG is not inside the probe temp dir")
if os.environ.get("PYTHONDONTWRITEBYTECODE") != "1":
    problems.append("PYTHONDONTWRITEBYTECODE is not 1")
if not re.fullmatch(r"probe-live-hooks-\\d+-\\d+", os.environ.get("CLAUDE_CODE_SESSION_ID", "")):
    problems.append("CLAUDE_CODE_SESSION_ID is not a per-run probe id")
if not inside_work_dir(os.getcwd()):
    problems.append("the hook was not started from the probe temp dir")
if problems:
    raise RuntimeError("probe environment leak: " + "; ".join(problems))

real_guard = str(Path(__file__).with_name("git-safety-guard-real.py"))
sys.argv[0] = real_guard
runpy.run_path(real_guard, run_name="__main__")
'''

SILENT_HOOK = "import sys\n\nsys.stdin.read()\n"
RAISING_HOOK = 'raise RuntimeError("boom")\n'
EXIT_ONE_HOOK = "import sys\n\nsys.stdin.read()\nsys.exit(1)\n"
SLEEPING_HOOK = "import time\n\ntime.sleep(60)\n"


def _block_everything(reason: str) -> str:
    """A guard that answers every event with the legacy block shape."""
    return (
        "import json\nimport sys\n\nsys.stdin.read()\n"
        f"print(json.dumps({{'decision': 'block', 'reason': {reason!r}}}))\n"
    )


def _deny_everything(reason: str) -> str:
    """A guard that answers every event with the permissionDecision deny shape."""
    return (
        "import json\nimport sys\n\nsys.stdin.read()\n"
        "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
        f"'permissionDecision': 'deny', 'permissionDecisionReason': {reason!r}}}}}))\n"
    )


def _block_when(tool_input_key: str, needle: str, reason: str) -> str:
    """A guard that blocks an event whose tool_input value contains `needle`."""
    return (
        "import json\nimport sys\n\n"
        f"value = json.loads(sys.stdin.read() or '{{}}').get('tool_input', {{}}).get({tool_input_key!r}, '')\n"
        f"if {needle!r} in value:\n"
        f"    print(json.dumps({{'decision': 'block', 'reason': {reason!r}}}))\n"
    )


def _crashed_with(hook_name: str) -> str:
    """A handler that swallows its own exception: stderr note, exit 0."""
    return (
        "import sys\n\nsys.stdin.read()\n"
        f"print({hook_name!r} + ': crashed with RuntimeError(\"boom\") - continuing', "
        "file=sys.stderr)\n"
    )


def _health_check_printing(report: str, stderr_line: str = "") -> str:
    """A stand-in health check that prints a fixed report."""
    text = f"import sys\n\nsys.stdin.read()\nprint({report!r})\n"
    if stderr_line:
        text += f"print({stderr_line!r}, file=sys.stderr)\n"
    return text


CANARY_ONLY_REPORT = f"Hook health check: 1 {UNHEALTHY_MARKER}.\n  - {CANARY_NAME}: exit code 3: no stderr"

# A health check that reports the canary as a real one would, but has swallowed
# an exception: only running it directly can see that.
HEALTH_CHECK_WITH_SWALLOWED_CRASH = _health_check_printing(
    CANARY_ONLY_REPORT, 'hook-health-check.py: crashed with RuntimeError("boom") - continuing'
)

# An allow answer on stdout with a traceback on stderr, exit 0: the pretooluse
# dispatcher forwards both, and only the stderr check can tell it is broken.
ALLOW_WITH_TRACEBACK = (
    "import json\nimport sys\n\nsys.stdin.read()\n"
    "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
    "'permissionDecision': 'allow'}}))\n"
    "print('Traceback (most recent call last): boom', file=sys.stderr)\n"
)

# Keeps the real guard's answers (kept beside it) and adds `extra` wherever the
# real guard says nothing: the guard still blocks what it must, and waves
# everything else through with an answer of its own.
ANSWER_WHERE_THE_GUARD_IS_SILENT = '''\
import json
import subprocess
import sys
from pathlib import Path

payload = sys.stdin.read()
real = str(Path(__file__).with_name({real!r}))
done = subprocess.run([sys.executable, real], input=payload, capture_output=True, text=True)
sys.stderr.write(done.stderr)
if done.stdout.strip() or payload.strip() in ("", "{{}}"):
    sys.stdout.write(done.stdout)
else:
    print(json.dumps({extra!r}))
sys.exit(done.returncode)
'''


def _permission_answer(decision: str, **more) -> dict:
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision, **more,
    }}


def _wrap_guard(copied: Path, name: str, extra: dict) -> None:
    real = name[:-3] + "-real.py"
    (copied / name).rename(copied / real)
    (copied / name).write_text(ANSWER_WHERE_THE_GUARD_IS_SILENT.format(real=real, extra=extra))


def _replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1, f"{path.name}: {old!r} occurs {text.count(old)} times"
    path.write_text(text.replace(old, new))


@dataclass
class ProbeRun:
    """One finished run of the probe and the directories it was given."""

    result: subprocess.CompletedProcess
    home: Path
    hooks: Path
    tmpdir: Path

    @property
    def stdout(self) -> str:
        return self.result.stdout

    @property
    def fail_lines(self) -> list[str]:
        return [line for line in self.stdout.splitlines() if line.startswith("FAIL ")]

    @property
    def failed_probes(self) -> set[str]:
        """Probe names of the FAIL lines, without the reason or a `[event]` suffix."""
        names = set()
        for line in self.fail_lines:
            name = line[len("FAIL "):].split(": ", 1)[0]
            names.add(name.split(" [", 1)[0])
        return names

    def reason_for(self, probe_name: str) -> str:
        for line in self.fail_lines:
            if line.startswith(f"FAIL {probe_name}: "):
                return line[len(f"FAIL {probe_name}: "):]
        raise AssertionError(f"no FAIL line for {probe_name!r}:\n{self.stdout}")

    @property
    def last_line(self) -> str:
        lines = self.stdout.splitlines()
        return lines[-1] if lines else ""


@contextmanager
def _temp_dir_outside_the_repo(prefix: str = "probe-live-hooks-run-"):
    """A TMPDIR for one run. pytest's tmp_path lives inside this git repo, and
    the probe's own files must sit outside any repo, as they do in production."""
    path = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _probe_env(home, tmpdir: Path, extra_env: dict | None = None) -> dict:
    return {**os.environ, **(extra_env or {}), "HOME": str(home), "TMPDIR": str(tmpdir)}


def _run_bash(
    arguments: list[str], home, tmpdir: Path, extra_env: dict | None = None, cwd: Path | None = None,
) -> subprocess.CompletedProcess:
    """Run bash with HOME and TMPDIR redirected and an empty stdin."""
    return subprocess.run(
        ["bash", *arguments],
        capture_output=True,
        text=True,
        timeout=600,
        env=_probe_env(home, tmpdir, extra_env),
        cwd=str(cwd or home),
        stdin=subprocess.DEVNULL,
    )


def _probe_arguments(bash_body: str | None, arguments: tuple[str, ...]) -> list[str]:
    """bash arguments for the whole script, or, with `bash_body`, for sourcing
    the script and running only that body (`$2`... are `arguments`)."""
    if bash_body is None:
        return [str(PROBE_SCRIPT)]
    return ["-c", f'source "$1"\n{bash_body}', "probe", str(PROBE_SCRIPT), *arguments]


def _only(*calls: str) -> str:
    """A body that runs setup, the given probe functions and finish."""
    return "probe_setup\n" + "\n".join(calls) + "\nfinish\n"


def _runs(
    home: Path, hooks: Path, extra_env: dict | None = None, bash_body: str | None = None,
    arguments: tuple[str, ...] = (), tmpdir_prefix: str = "probe-live-hooks-run-", before_run=None,
):
    """One probe run in a TMPDIR of its own, which is removed when the generator
    is closed. `before_run(tmpdir)` may plant files first."""
    with _temp_dir_outside_the_repo(tmpdir_prefix) as tmpdir:
        if before_run is not None:
            before_run(tmpdir)
        result = _run_bash(_probe_arguments(bash_body, arguments), home, tmpdir, extra_env)
        yield ProbeRun(result, home, hooks, tmpdir)


def _copy_hooks(destination: Path, deployed_at: Path) -> Path:
    """A real copy of the repo hooks dir that stands on its own.

    Copies, not symlinks, so nothing a test writes can follow a link into the
    live hooks. Caches are left out, so a __pycache__ found later is the
    probe's. prompt-dispatcher.py is re-pointed from the developer machine's
    hooks dir to `deployed_at`, and the non-repo hooks it routes to get a silent
    stand-in, so the copy has every file production has and reads no other dir.
    """
    shutil.copytree(HOOKS_DIR, destination, ignore=shutil.ignore_patterns(*IGNORED_IN_COPIES))
    dispatcher = destination / "prompt-dispatcher.py"
    dispatcher.write_text(dispatcher.read_text().replace(HARD_CODED_HOOKS_PREFIX, f"{deployed_at}/"))
    for name in NON_REPO_PROMPT_HOOKS:
        if not (destination / name).exists():
            (destination / name).write_text(SILENT_HOOK)
    return destination


def _copied_hooks(home: Path) -> Path:
    """<home>/.claude/hooks as a real copy of the repo hooks dir."""
    return _copy_hooks(home / ".claude" / "hooks", home / ".claude" / "hooks")


def _symlinked_repo_hooks(home: Path) -> Path:
    """<home>/.claude/hooks as one symlink to the repo hooks dir (read-only use)."""
    claude_dir = home / ".claude"
    claude_dir.mkdir(parents=True)
    (claude_dir / "hooks").symlink_to(HOOKS_DIR, target_is_directory=True)
    return claude_dir / "hooks"


def _fake_hooks(home: Path, **files: str) -> Path:
    """<home>/.claude/hooks holding only the given files (`_` in a name stands for `-`)."""
    hooks = home / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    for name, text in files.items():
        (hooks / (name.replace("_", "-") + ".py")).write_text(text)
    return hooks


def _run_on_copy(home: Path, damage=None, extra_env: dict | None = None, **run_options):
    """Copy the hooks into `home`, apply `damage(copied_hooks_dir)`, run the probe."""
    copied = _copied_hooks(home)
    if damage is not None:
        damage(copied)
    yield from _runs(home, copied, extra_env, **run_options)


def _git(*arguments: str, cwd: Path) -> str:
    """Run git with no GIT_* variable from the test process."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    done = subprocess.run(
        ["git", "-c", "user.name=probe", "-c", "user.email=probe@example.invalid",
         "-c", "commit.gpgsign=false", *arguments],
        capture_output=True, text=True, check=True, cwd=str(cwd), env=env,
    )
    return done.stdout


def _other_repo(path: Path) -> Path:
    """A repo with one committed file, standing in for the repo an ambient
    GIT_DIR points at."""
    path.mkdir(parents=True)
    _git("init", "-q", "-b", "other-branch", cwd=path)
    (path / "kept.txt").write_text("kept\n")
    _git("add", "kept.txt", cwd=path)
    _git("commit", "-q", "-m", "seed", cwd=path)
    return path


def _index_state(repo: Path) -> tuple[str, bytes]:
    return _git("ls-files", "--stage", cwd=repo), (repo / ".git" / "index").read_bytes()


def _tree_state(root: Path, ignored: frozenset = frozenset()) -> dict[str, tuple[int, int]]:
    """(mtime, size) of every path under root, minus paths with an ignored part."""
    state = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if ignored.intersection(relative.parts):
            continue
        stat = path.lstat()
        state[str(relative)] = (stat.st_mtime_ns, stat.st_size)
    return state


# --- Healthy hooks ---------------------------------------------------------------


def test_passes_against_repo_hooks(tmp_path):
    _symlinked_repo_hooks(tmp_path)
    # tests/ and the tool caches are left out: pytest itself writes there
    # during a run. __pycache__ is NOT left out.
    written_by_pytest = frozenset(IGNORED_IN_COPIES) - {"__pycache__"}

    state_before = _tree_state(HOOKS_DIR, written_by_pytest)
    (run,) = _runs(tmp_path, HOOKS_DIR)
    state_after = _tree_state(HOOKS_DIR, written_by_pytest)

    assert run.result.returncode == 0, run.stdout + run.result.stderr
    assert run.last_line == PASS_LINE, run.stdout
    assert run.fail_lines == []
    changed = sorted(
        name for name in state_before.keys() | state_after.keys()
        if state_before.get(name) != state_after.get(name)
    )
    assert changed == [], f"the probe changed the repo hooks dir: {changed}"


def test_prompt_routes_outside_the_hooks_dir_are_skipped_unread(tmp_path):
    # The repo's prompt-dispatcher.py names hooks under the developer machine's
    # hooks dir. With HOME elsewhere those are not this tree's hooks: the probe
    # says SKIP and does not look at them, so its verdict is the same on any
    # machine, whatever that directory holds.
    _symlinked_repo_hooks(tmp_path)

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=_only("manifest_pass", "prompt_probe"))

    lines = run.stdout.splitlines()
    assert run.last_line == PASS_LINE, run.stdout
    for name in ("paul-apply-review-guard.py", "ci-watch-inject.py", *NON_REPO_PROMPT_HOOKS):
        expected = (
            f"SKIP manifest prompt-dispatcher.py -> {name} "
            f"(routed to {HARD_CODED_HOOKS_PREFIX}{name}, outside this hooks dir)"
        )
        assert expected in lines, run.stdout
    assert "SKIP must-block paul-apply-review-guard.py (prompt-dispatcher.py routes it outside this hooks dir)" in lines


def _plant_ci_markers(home: Path):
    """Pending CI-failure markers where ci-watch-inject.py looks for them: under
    HOME and under TMPDIR. Reading one consumes it."""
    def plant(tmpdir: Path) -> None:
        for directory in (
            home / ".claude" / "ci-watch" / "failures",
            tmpdir / f"ci-watch-failures-{os.getuid()}",
        ):
            directory.mkdir(parents=True)
            (directory / "pending.json").write_text(json.dumps(
                {"repo": "o/r", "branch": "feat/x", "failed_jobs": ["unit"]}
            ))
    return plant


@pytest.fixture(scope="module")
def clean_run(tmp_path_factory):
    """A pristine copy plus one dangling symlink for a hook nothing routes to
    (what ~/.claude/hooks holds after a later task deletes a hook), with a
    pending CI-failure marker under HOME and one under TMPDIR."""
    home = tmp_path_factory.mktemp("clean")

    def add_dangling_symlink(copied: Path) -> None:
        (copied / "retired-hook.py").symlink_to(copied / "deleted-target.py")

    yield from _run_on_copy(home, add_dangling_symlink, before_run=_plant_ci_markers(home))


def test_healthy_copy_passes_every_probe(clean_run):
    assert clean_run.result.returncode == 0, clean_run.stdout + clean_run.result.stderr
    assert clean_run.last_line == PASS_LINE, clean_run.stdout
    assert clean_run.fail_lines == []
    lines = clean_run.stdout.splitlines()
    for probe_name in DISPATCHER_PROBES:
        assert f"PASS {probe_name}" in lines, clean_run.stdout
    for dispatcher in ("pretooluse", "posttooluse", "session-start", "prompt"):
        assert any(line.startswith(f"PASS manifest {dispatcher}-dispatcher.py (") for line in lines)
    for handler in (
        "pretooluse git-safety-guard.py", "pretooluse write-guard.py",
        "pretooluse clean-tree-gate.py", "posttooluse lint-warning-enforcer.py",
        "session-start hook-health-check.py",
    ):
        assert any(line.startswith(f"PASS handler {handler} (") for line in lines), clean_run.stdout


def test_first_line_names_the_interpreter(clean_run):
    first_line = clean_run.stdout.splitlines()[0]
    assert re.fullmatch(r"python3: /\S+( -> /\S+)? \(\d+\.\d+\.\d+\S*\)", first_line), first_line


def test_dangling_symlink_is_a_skip_not_a_failure(clean_run):
    # The health check reports the dead link as unhealthy; the probe tolerates
    # exactly that entry and says SKIP in its compile pass.
    assert clean_run.result.returncode == 0, clean_run.stdout
    assert "SKIP (dangling symlink) compile retired-hook.py" in clean_run.stdout.splitlines()


def test_says_plainly_what_it_does_not_run(clean_run):
    assert "SKIP prompt-dispatcher other hooks (" in clean_run.stdout
    assert "SKIP posttooluse-dispatcher mcp__codesight__query (" in clean_run.stdout


def test_pending_ci_failure_markers_survive_a_run(clean_run):
    # The health check starts every hook, ci-watch-inject.py among them, and
    # that hook deletes the markers it reads. It must only ever see the probe's
    # throwaway HOME and the probe's own TMPDIR.
    assert (clean_run.home / ".claude" / "ci-watch" / "failures" / "pending.json").exists()
    assert (clean_run.tmpdir / f"ci-watch-failures-{os.getuid()}" / "pending.json").exists()


def test_temp_dir_is_removed_after_a_pass(clean_run):
    assert [path.name for path in clean_run.tmpdir.iterdir()] == [f"ci-watch-failures-{os.getuid()}"]


def test_writes_no_bytecode_into_the_hooks_dir(clean_run):
    # The copy was made without caches, so any __pycache__ is the probe's doing.
    assert list(clean_run.hooks.rglob("__pycache__")) == []


def test_engram_delivery_log_is_not_written_under_home(clean_run):
    assert not (clean_run.home / ".claude" / "logs").exists()


def _per_file_symlink_layout(root: Path) -> tuple[Path, Path, Path]:
    """The live layout: <home>/.claude/hooks holds one symlink per deployed hook
    and none for the source-only hooks. Returns (home, hooks dir, source dir);
    the links point into a COPY of the repo hooks, never into the repo."""
    deployed = root / "home" / ".claude" / "hooks"
    source = _copy_hooks(root / "source-hooks", deployed)
    deployed.mkdir(parents=True)
    for entry in source.iterdir():
        if entry.name not in SOURCE_ONLY_HOOKS:
            (deployed / entry.name).symlink_to(entry)
    return root / "home", deployed, source


@pytest.fixture(scope="module")
def live_layout_run(tmp_path_factory):
    """The live layout, run with a TMPDIR whose path has a space in it."""
    home, deployed, _source = _per_file_symlink_layout(tmp_path_factory.mktemp("live-layout"))
    yield from _runs(home, deployed, tmpdir_prefix="probe live hooks run ")


def test_passes_in_the_per_file_symlink_layout_with_a_space_in_tmpdir(live_layout_run):
    # The space reaches the scratch repo path inside the commit event's command
    # line, which only parses when the probe shell-quotes it.
    assert " " in str(live_layout_run.tmpdir)
    assert live_layout_run.result.returncode == 0, live_layout_run.stdout
    assert live_layout_run.fail_lines == []
    assert live_layout_run.last_line == PASS_LINE


def test_global_gitignore_that_ignores_everything_changes_no_verdict(tmp_path):
    # The scratch repos need one staged file and one piece of uncommitted work.
    # A developer's global gitignore must not be able to hide either.
    home = tmp_path / "home"
    copied = _copied_hooks(home)
    (home / "ignore-everything").write_text("*\n")
    (home / ".gitconfig").write_text(f"[core]\n\texcludesFile = {home / 'ignore-everything'}\n")

    (run,) = _runs(home, copied, bash_body=_only("commit_probe", "plan_completion_probe"))

    assert run.fail_lines == []
    for probe_name in (COMMIT_PROBE, PLAN_START, PLAN_CLEAN, PLAN_DIRTY):
        assert f"PASS {probe_name}" in run.stdout.splitlines(), run.stdout


def test_leaves_no_session_state_file_behind(live_layout_run):
    # Hooks keep session-keyed state under /tmp (verification records, the
    # engram injector's dedup list, ...). The probe prints its session key and
    # must remove every file that carries it. Asserted in the live layout
    # because in a plain copy the health check also starts
    # engram-session-start.py, which clears one of those files itself.
    key = re.search(
        r"^session: probe-live-hooks-\d+-\d+ \(hook state files carry ([0-9a-f]{12})\)$",
        live_layout_run.stdout, flags=re.MULTILINE,
    )
    assert key, live_layout_run.stdout
    assert sorted(path.name for path in Path("/tmp").glob(f"*{key.group(1)}*")) == []


def test_cleanup_removes_every_state_file_of_the_run_and_no_other(tmp_path):
    # Later plan tasks put `.lock` and `.write-failed` files next to a state
    # file; the cleanup goes by the run's key, not by a list of suffixes.
    _symlinked_repo_hooks(tmp_path / "home")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    other_session = state_dir / "claude-verification-0123456789ab.json"
    other_session.write_text("{}")
    body = (
        'HOOK_STATE_DIR="$2"\nprobe_setup\n'
        "for suffix in .json .json.lock .json.write-failed .json.abc.tmp; do\n"
        '    : >"$HOOK_STATE_DIR/claude-verification-$SESSION_STATE_HASH$suffix"\n'
        'done\nls "$HOOK_STATE_DIR"\nfinish\n'
    )

    (run,) = _runs(tmp_path / "home", HOOKS_DIR, bash_body=body, arguments=(str(state_dir),))

    assert run.stdout.count("claude-verification-") == 5, run.stdout
    assert [path.name for path in state_dir.iterdir()] == [other_session.name]


# --- Ambient environment ------------------------------------------------------------


def _install_witness(copied: Path) -> None:
    (copied / "git-safety-guard.py").rename(copied / "git-safety-guard-real.py")
    (copied / "git-safety-guard.py").write_text(WITNESS_GUARD)


@pytest.fixture(scope="module")
def ambient_run(tmp_path_factory):
    """Every escape hatch and redirect set at once, a GIT_DIR aimed at another
    repo, and the witness guard watching what actually reaches a hook."""
    home = tmp_path_factory.mktemp("ambient")
    other_repo = _other_repo(tmp_path_factory.mktemp("other") / "repo")
    index_before = _index_state(other_repo)
    ambient = {name: "1" for name in FORBIDDEN_IN_HOOK_ENV if name != "PROBE_WITNESS_CONTROL"}
    ambient.update({
        "CT_PRETOOLUSE_DISPATCHER_SKIP": "write-guard.py,git-safety-guard.py",
        "CT_POSTTOOLUSE_DISPATCHER_SKIP": "lint-warning-enforcer.py",
        "CT_SESSION_DISPATCHER_SKIP": "hook-health-check.py",
        "GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE": "^probe",
        "GIT_DIR": str(other_repo / ".git"),
        "ACTIVE_PLAN_CACHE_FILE": str(home / "ambient-plan-cache.json"),
        "ENGRAM_DELIVERY_LOG": str(home / "ambient-delivery.jsonl"),
        "CLAUDE_CODE_SESSION_ID": "probe-live-hooks",
    })
    for run in _run_on_copy(home, _install_witness, ambient):
        yield run, other_repo, index_before


def test_ambient_escape_hatches_do_not_change_the_verdict(ambient_run):
    run, _other, _index = ambient_run
    # A hatch that got through would either disable a guard the probe needs an
    # answer from, or be named by the witness in the evidence below.
    assert run.result.returncode == 0, run.stdout
    assert run.fail_lines == []
    assert run.last_line == PASS_LINE


def test_ambient_git_dir_does_not_reach_another_repository(ambient_run):
    run, other_repo, index_before = ambient_run
    assert _index_state(other_repo) == index_before
    assert _git("status", "--porcelain", cwd=other_repo) == ""
    assert run.last_line == PASS_LINE, run.stdout


def test_ambient_redirect_targets_are_not_written(ambient_run):
    run, _other, _index = ambient_run
    assert not (run.home / "ambient-plan-cache.json").exists()
    assert not (run.home / "ambient-delivery.jsonl").exists()


BENIGN_BASH_ONLY = _only(
    'benign_probe "pretooluse-dispatcher Bash" "pretooluse-dispatcher.py" '
    '"$(make_event PreToolUse Bash "" command "ls")"'
)


def test_witness_fails_the_run_for_a_variable_the_probe_does_not_scrub(tmp_path):
    # Control for the three tests above: the witness is live, so their PASS
    # means the variables were removed, not that nobody looked.
    (run,) = _run_on_copy(
        tmp_path, _install_witness, {"PROBE_WITNESS_CONTROL": "1"}, bash_body=BENIGN_BASH_ONLY
    )

    assert run.result.returncode != 0, run.stdout
    assert run.failed_probes == {PRE_BASH}
    assert "probe environment leak: PROBE_WITNESS_CONTROL" in run.stdout


# --- Guards that have gone silent ------------------------------------------------------


@pytest.fixture(scope="module")
def silenced_run(tmp_path_factory):
    def silence(copied: Path) -> None:
        for name in (
            "git-safety-guard.py", "write-guard.py", "lint-warning-enforcer.py",
            "hook-health-check.py", "clean-tree-gate.py", "paul-apply-agent-guard.py",
            "coding-team-lifecycle.py", "paul-apply-review-guard.py",
        ):
            (copied / name).write_text(SILENT_HOOK)

    yield from _run_on_copy(tmp_path_factory.mktemp("silenced"), silence)


def test_silenced_hooks_fail_exactly_the_probes_that_need_an_answer(silenced_run):
    assert silenced_run.result.returncode != 0, silenced_run.stdout
    assert silenced_run.failed_probes == {
        COMMIT_PROBE, MOCK_EDIT_PROBE, AGENT_PLAN_PROBE, PLAN_DIRTY, POST_BASH, SKILL_GATE,
        SESSION_START, PROMPT_GUARD,
    }
    assert silenced_run.last_line == f"{FAIL_PREFIX}8)", silenced_run.stdout


def test_commit_probe_fails_when_guard_is_silent(silenced_run):
    assert "did not block" in silenced_run.reason_for(COMMIT_PROBE)


def test_silent_write_guard_fails_the_must_block_edit(silenced_run):
    assert "did not block" in silenced_run.reason_for(MOCK_EDIT_PROBE)


@pytest.mark.parametrize(
    "probe_name", [AGENT_PLAN_PROBE, PLAN_DIRTY, SKILL_GATE, PROMPT_GUARD],
    ids=["paul-apply-agent-guard", "clean-tree-gate", "coding-team-lifecycle", "paul-apply-review-guard"],
)
def test_each_silent_guard_fails_its_own_must_block_probe(silenced_run, probe_name):
    assert "did not block" in silenced_run.reason_for(probe_name)


def test_silent_lint_handler_fails_the_must_answer_probe(silenced_run):
    assert "no handler reacted" in silenced_run.reason_for(POST_BASH)


def test_silent_health_check_gives_no_evidence_the_checks_ran(silenced_run):
    assert "no evidence the checks ran" in silenced_run.reason_for(SESSION_START)


def test_temp_dir_is_removed_after_a_fail(silenced_run):
    assert list(silenced_run.tmpdir.iterdir()) == []


# --- Routes that are gone -------------------------------------------------------------------


GUARD_PROBES_ONLY = _only(
    "manifest_pass", "agent_plan_probe", "plan_completion_probe", "skill_gate_probe", "prompt_probe"
)


@pytest.fixture(scope="module")
def dropped_routes_run(tmp_path_factory):
    """Every guard is intact; four dispatcher routes to a guard are cut. Only
    the probes of those four guards are run."""
    def cut_routes(copied: Path) -> None:
        pretooluse = copied / "pretooluse-dispatcher.py"
        _replace_once(pretooluse, 'tool_name == "Agent"', 'tool_name == "Agent_X"')
        _replace_once(pretooluse, "if not _is_skipped(CLEAN_TREE_GATE, skip):", "if False:")
        _replace_once(copied / "posttooluse-dispatcher.py", 'tool_name == "Skill"', 'tool_name == "Skill_X"')
        prompt = copied / "prompt-dispatcher.py"
        kept = [line for line in prompt.read_text().splitlines(keepends=True)
                if "/paul-apply-review-guard.py" not in line]
        prompt.write_text("".join(kept))

    yield from _run_on_copy(
        tmp_path_factory.mktemp("dropped-routes"), cut_routes, bash_body=GUARD_PROBES_ONLY
    )


def test_cut_routes_fail_exactly_the_guards_behind_them(dropped_routes_run):
    assert dropped_routes_run.result.returncode != 0, dropped_routes_run.stdout
    assert dropped_routes_run.failed_probes == {AGENT_PLAN_PROBE, PLAN_DIRTY, SKILL_GATE, PROMPT_GUARD}


def test_cut_pretooluse_and_posttooluse_routes_are_reported_as_not_blocking(dropped_routes_run):
    for probe_name in (AGENT_PLAN_PROBE, PLAN_DIRTY, SKILL_GATE):
        assert "did not block" in dropped_routes_run.reason_for(probe_name)


def test_prompt_dispatcher_without_the_guard_route_fails(dropped_routes_run):
    assert "no usable route to paul-apply-review-guard.py" in dropped_routes_run.reason_for(PROMPT_GUARD)


@pytest.mark.parametrize(
    ("dispatcher", "old", "new", "probe_function", "probe_name"),
    [
        ("pretooluse-dispatcher.py", "if not _is_skipped(PAUL_AGENT_GUARD, skip):", "if False:",
         "agent_plan_probe", AGENT_PLAN_PROBE),
        ("posttooluse-dispatcher.py", 'if kind == "block":', 'if kind == "block_X":',
         "skill_gate_probe", SKILL_GATE),
    ],
    ids=["agent-guard-skipped", "handler-blocks-ignored"],
)
def test_dispatcher_that_drops_a_guard_answer_fails(tmp_path, dispatcher, old, new, probe_function, probe_name):
    def damage(copied: Path) -> None:
        _replace_once(copied / dispatcher, old, new)

    (run,) = _run_on_copy(tmp_path, damage, bash_body=_only(probe_function))

    assert "did not block" in run.reason_for(probe_name)


def test_dispatcher_that_does_nothing_fails(tmp_path):
    def gut_dispatcher(copied: Path) -> None:
        (copied / "posttooluse-dispatcher.py").write_text("import sys\n\nsys.exit(0)\n")

    (run,) = _run_on_copy(
        tmp_path, gut_dispatcher,
        bash_body=_only("build_benign_events", "manifest_pass", "posttooluse_probes"),
    )

    assert run.result.returncode != 0, run.stdout
    assert "no handler reacted" in run.reason_for(POST_BASH)
    assert "did not block" in run.reason_for(SKILL_GATE)
    assert "cannot be loaded" in run.reason_for("manifest posttooluse-dispatcher.py")


# --- Guards that block everything, and a route to a missing handler ----------------------------


@pytest.fixture(scope="module")
def blocking_run(tmp_path_factory):
    def block_everything(copied: Path) -> None:
        # Each fake starts its reason the way its must-block probe expects, so
        # only the must-allow probes can catch it.
        (copied / "write-guard.py").write_text(_block_everything(MOCK_BLOCK_MARKER))
        (copied / "git-safety-guard.py").write_text(_deny_everything(COMMIT_GATE_MARKER))
        (copied / "paul-apply-agent-guard.py").write_text(_block_everything(AGENT_PLAN_BLOCK_MARKER))
        (copied / "coding-team-lifecycle.py").write_text(_block_everything(SKILL_GATE_BLOCK_MARKER))
        (copied / "paul-apply-review-guard.py").write_text(_block_everything(PROMPT_GUARD_BLOCK_MARKER))
        (copied / "ci-watch-arm.py").unlink()

    yield from _run_on_copy(tmp_path_factory.mktemp("blocking"), block_everything)


def test_block_everything_guards_fail_the_must_allow_probes_and_a_missing_handler_its_routes(blocking_run):
    assert blocking_run.result.returncode != 0, blocking_run.stdout
    assert blocking_run.failed_probes == {
        # write-guard.py
        PRE_EDIT, PRE_TEST_EDIT, PLAN_START, PLAN_CLEAN,
        # git-safety-guard.py
        PRE_BASH, GATE_PRE_TESTS, GATE_PRE_LINT, COMMIT_ALLOWED,
        # the Agent, Skill and prompt guards
        PRE_AGENT, POST_SKILL, SKILL_NO_PLAN, PROMPT_BENIGN,
        # the missing ci-watch-arm.py: every posttooluse Bash event, and the manifest
        POST_BASH, GATE_POST_TESTS, GATE_POST_LINT,
        "manifest posttooluse-dispatcher.py -> ci-watch-arm.py",
    }


def test_block_everything_write_guard_fails_the_benign_edit(blocking_run):
    assert "benign event was blocked" in blocking_run.reason_for(PRE_EDIT)
    assert "benign event was blocked" in blocking_run.reason_for(PRE_TEST_EDIT)


def test_block_everything_git_guard_fails_the_benign_bash(blocking_run):
    # The deny shape counts as a block too.
    assert "benign event was blocked" in blocking_run.reason_for(PRE_BASH)
    assert "benign event was blocked" in blocking_run.reason_for(COMMIT_ALLOWED)


def test_blocked_agent_skill_and_prompt_routes_are_reported(blocking_run):
    for probe_name in (PRE_AGENT, POST_SKILL, SKILL_NO_PLAN, PROMPT_BENIGN):
        assert "benign event was blocked" in blocking_run.reason_for(probe_name)


def test_route_to_a_missing_handler_fails(blocking_run):
    manifest_probe = "manifest posttooluse-dispatcher.py -> ci-watch-arm.py"
    assert "handler file not found" in blocking_run.reason_for(manifest_probe)
    # The dispatcher skips the missing file and exits 0; its stderr note is the
    # only trace at run time.
    assert "could not run cleanly" in blocking_run.reason_for(POST_BASH)


def _block_with_another_reason(*guards: str, silent: tuple[str, ...] = ()):
    def damage(copied: Path) -> None:
        for name in guards:
            (copied / name).write_text(_block_everything("always"))
        for name in silent:
            (copied / name).write_text(SILENT_HOOK)
    return damage


@pytest.mark.parametrize(
    ("damage", "probe_functions", "probe_name"),
    [
        (_block_with_another_reason("write-guard.py"), ("mock_edit_probes",), MOCK_EDIT_PROBE),
        (_block_with_another_reason("paul-apply-agent-guard.py"), ("agent_plan_probe",), AGENT_PLAN_PROBE),
        # The gate itself is silent; the guard behind it on the Edit route blocks.
        (_block_with_another_reason("write-guard.py", silent=("clean-tree-gate.py",)),
         ("plan_completion_probe",), PLAN_DIRTY),
        (_block_with_another_reason("coding-team-lifecycle.py"), ("skill_gate_probe",), SKILL_GATE),
        (_block_with_another_reason("paul-apply-review-guard.py"), ("manifest_pass", "prompt_probe"), PROMPT_GUARD),
    ],
    ids=["write-guard", "paul-apply-agent-guard", "clean-tree-gate", "coding-team-lifecycle",
         "paul-apply-review-guard"],
)
def test_block_for_another_reason_does_not_satisfy_a_must_block_probe(tmp_path, damage, probe_functions, probe_name):
    (run,) = _run_on_copy(tmp_path, damage, bash_body=_only(*probe_functions))

    assert "blocked, but the reason does not start with" in run.reason_for(probe_name)


COMMIT_PROBES_ONLY = _only("commit_probe", "commit_allowed_probe")
MOCK_EDIT_PROBES_ONLY = _only("mock_edit_probes")


def test_git_guard_that_blocks_every_commit_fails_the_commit_that_must_pass(tmp_path):
    def block_commits(copied: Path) -> None:
        (copied / "git-safety-guard.py").write_text(_block_when("command", " commit ", COMMIT_GATE_MARKER))

    (run,) = _run_on_copy(tmp_path, block_commits, bash_body=COMMIT_PROBES_ONLY)

    assert run.failed_probes == {COMMIT_ALLOWED}
    assert "benign event was blocked" in run.reason_for(COMMIT_ALLOWED)


def test_write_guard_that_blocks_every_test_file_edit_fails_the_clean_edit(tmp_path):
    def block_python_edits(copied: Path) -> None:
        (copied / "write-guard.py").write_text(_block_when("file_path", ".py", MOCK_BLOCK_MARKER))

    (run,) = _run_on_copy(tmp_path, block_python_edits, bash_body=MOCK_EDIT_PROBES_ONLY)

    assert run.failed_probes == {PRE_TEST_EDIT}
    assert "benign event was blocked" in run.reason_for(PRE_TEST_EDIT)


# --- Guards that allow or rewrite what they do not block ----------------------------------------


@pytest.fixture(scope="module")
def permissive_run(tmp_path_factory):
    """Three guards that still block what they must, and answer everything else
    themselves: the git guard allows it, the write guard rewrites the Edit, the
    Agent guard turns it into a permission prompt. Only the pretooluse probes
    are run."""
    def loosen(copied: Path) -> None:
        _wrap_guard(copied, "git-safety-guard.py", _permission_answer("allow"))
        _wrap_guard(copied, "write-guard.py", _permission_answer(
            "allow", updatedInput={"file_path": "/nonexistent/other-file", "old_string": "a", "new_string": "b"}
        ))
        _wrap_guard(copied, "paul-apply-agent-guard.py", _permission_answer("ask"))

    yield from _run_on_copy(
        tmp_path_factory.mktemp("permissive"), loosen,
        bash_body=_only("build_benign_events", "pretooluse_probes"),
    )


def test_permissive_guards_fail_exactly_the_events_they_answer(permissive_run):
    assert permissive_run.result.returncode != 0, permissive_run.stdout
    assert permissive_run.failed_probes == {
        PRE_BASH, GATE_PRE_TESTS, GATE_PRE_LINT, COMMIT_ALLOWED,
        PRE_EDIT, PRE_TEST_EDIT, PLAN_START, PLAN_CLEAN,
        PRE_AGENT,
    }


def test_guard_that_allows_every_command_fails_the_benign_bash(permissive_run):
    assert "permissionDecision='allow'" in permissive_run.reason_for(PRE_BASH)
    assert "permissionDecision='allow'" in permissive_run.reason_for(COMMIT_ALLOWED)


def test_guard_that_rewrites_every_edit_fails_the_benign_edit(permissive_run):
    assert "updatedInput" in permissive_run.reason_for(PRE_EDIT)


def test_guard_that_asks_on_every_dispatch_fails_the_benign_agent(permissive_run):
    assert "permissionDecision='ask'" in permissive_run.reason_for(PRE_AGENT)


def _event(hook_event_name: str, tool_name: str, **tool_input) -> str:
    return json.dumps({"hook_event_name": hook_event_name, "tool_name": tool_name, "tool_input": tool_input})


def _specific(**fields) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **fields}})


BASH_LS = _event("PreToolUse", "Bash", command="ls")
EDIT_FILE = _event("PreToolUse", "Edit", file_path="/x/a.txt", old_string="a", new_string="b")
AGENT_RUN = _event("PreToolUse", "Agent", description="probe", prompt="Summarise.")
POST_EDIT_FILE = _event("PostToolUse", "Edit", file_path="/x/a.txt")

# (event, answer on stdout, text the verdict must contain; "ok" for a healthy answer)
BENIGN_ANSWERS = {
    "bash-silent": (BASH_LS, "", "ok"),
    "bash-rtk-rewrite": (BASH_LS, _specific(updatedInput={"command": "rtk ls"}), "ok"),
    "bash-rtk-rewrite-allowed": (
        BASH_LS, _specific(permissionDecision="allow", updatedInput={"command": "rtk ls"}), "ok"),
    "bash-command-repeated": (BASH_LS, _specific(updatedInput={"command": "ls"}), "ok"),
    "bash-allow-without-rewrite": (BASH_LS, _specific(permissionDecision="allow"), "permissionDecision='allow'"),
    "bash-allow-with-command-repeated": (
        BASH_LS, _specific(permissionDecision="allow", updatedInput={"command": "ls"}),
        "permissionDecision='allow'"),
    "bash-ask": (BASH_LS, _specific(permissionDecision="ask"), "permissionDecision='ask'"),
    "bash-other-command": (
        BASH_LS, _specific(permissionDecision="allow", updatedInput={"command": "echo rewritten"}),
        "updatedInput rewrites command"),
    "bash-extra-key": (
        BASH_LS, _specific(updatedInput={"command": "rtk ls", "timeout": 1}), "updatedInput rewrites timeout"),
    "bash-top-level-decision": (BASH_LS, json.dumps({"decision": "approve"}), "decision='approve'"),
    "edit-context-only": (EDIT_FILE, _specific(additionalContext="a note"), "ok"),
    "edit-allow": (EDIT_FILE, _specific(permissionDecision="allow"), "permissionDecision='allow'"),
    "edit-same-input-back": (
        EDIT_FILE, _specific(updatedInput={"file_path": "/x/a.txt"}), "updatedInput for an event no healthy"),
    "edit-advisory": (EDIT_FILE, json.dumps({"decision": "allow", "reason": "note"}), "decision='allow'"),
    "agent-silent": (AGENT_RUN, "", "ok"),
    "agent-prompt-extended": (
        AGENT_RUN,
        _specific(permissionDecision="allow",
                  updatedInput={"description": "probe", "prompt": "Summarise.\n\nUse the index."}),
        "ok"),
    "agent-allow-without-prompt": (AGENT_RUN, _specific(permissionDecision="allow"), "permissionDecision='allow'"),
    "agent-prompt-replaced": (
        AGENT_RUN, _specific(permissionDecision="allow", updatedInput={"prompt": "Do something else."}),
        "updatedInput rewrites prompt"),
    "agent-description-changed": (
        AGENT_RUN, _specific(updatedInput={"description": "other", "prompt": "Summarise."}),
        "updatedInput rewrites description"),
    "posttooluse-rewrite": (
        POST_EDIT_FILE, _specific(updatedInput={"file_path": "/x/a.txt"}), "updatedInput for an event no healthy"),
    "deny": (EDIT_FILE, _specific(permissionDecision="deny"), "benign event was blocked"),
}

JUDGE_EACH_ANSWER = (
    "probe_setup\nshift\n"
    'while [ "$#" -gt 0 ]; do\n'
    '    printf \'%s\\n\' "$1" >"$EVENT_FILE"\n'
    '    printf \'%s\' "$2" >"$STDOUT_FILE"\n'
    '    echo "verdict: $(helper benign "$EVENT_FILE" "$STDOUT_FILE" "$RTK_REWRITE_PREFIX")"\n'
    "    shift 2\n"
    "done\n"
)


def test_benign_answer_judge_accepts_only_what_a_healthy_hook_says(tmp_path):
    # The probe's judge, called through the real script, on one answer per rule.
    _symlinked_repo_hooks(tmp_path)
    arguments = tuple(text for event, answer, _ in BENIGN_ANSWERS.values() for text in (event, answer))

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=JUDGE_EACH_ANSWER, arguments=arguments)

    verdicts = [line[len("verdict: "):] for line in run.stdout.splitlines() if line.startswith("verdict: ")]
    assert len(verdicts) == len(BENIGN_ANSWERS), run.stdout + run.result.stderr
    for (name, (_event_json, _answer, expected)), verdict in zip(BENIGN_ANSWERS.items(), verdicts):
        if expected == "ok":
            assert verdict == "ok", name
        else:
            assert expected in verdict, name


# --- Failures a dispatcher hides -------------------------------------------------------------


@pytest.fixture(scope="module")
def hidden_failures_run(tmp_path_factory):
    def hide_failures(copied: Path) -> None:
        (copied / "coding-team-lifecycle.py").write_text(_crashed_with("coding-team-lifecycle.py"))
        (copied / "hook-health-check.py").write_text(HEALTH_CHECK_WITH_SWALLOWED_CRASH)
        (copied / "engram-pretool-inject.py").write_text(RAISING_HOOK)
        (copied / "paul-apply-agent-guard.py").write_text(ALLOW_WITH_TRACEBACK)
        (copied / "ci-watch-arm.py").write_text(EXIT_ONE_HOOK)

    yield from _run_on_copy(tmp_path_factory.mktemp("hidden"), hide_failures)


def test_hidden_failures_fail_exactly_their_own_probes(hidden_failures_run):
    assert hidden_failures_run.result.returncode != 0, hidden_failures_run.stdout
    assert hidden_failures_run.failed_probes == {
        # coding-team-lifecycle.py: swallows its crash, so it never blocks either
        "handler posttooluse coding-team-lifecycle.py", SKILL_GATE,
        "handler session-start hook-health-check.py",
        # engram-pretool-inject.py: last handler of every Edit and Read nothing blocks
        PRE_EDIT, PRE_READ, PRE_TEST_EDIT, PLAN_START, PLAN_CLEAN,
        "handler pretooluse engram-pretool-inject.py",
        PRE_AGENT, AGENT_PLAN_PROBE, "handler pretooluse paul-apply-agent-guard.py",
        # ci-watch-arm.py: every posttooluse Bash event
        POST_BASH, GATE_POST_TESTS, GATE_POST_LINT, "handler posttooluse ci-watch-arm.py",
    }


def test_handler_that_swallows_its_own_crash_fails_the_direct_run(hidden_failures_run):
    # Exit 0 and no stdout: the dispatcher shows nothing, only the direct run does.
    assert POST_SKILL not in hidden_failures_run.failed_probes
    assert "stderr shows a crash" in hidden_failures_run.reason_for(
        "handler posttooluse coding-team-lifecycle.py [Skill]"
    )


def test_session_start_check_that_swallows_its_crash_fails_the_direct_run(hidden_failures_run):
    assert SESSION_START not in hidden_failures_run.failed_probes
    assert "stderr shows a crash" in hidden_failures_run.reason_for(
        "handler session-start hook-health-check.py [empty event]"
    )


def test_swallowed_injector_exit_fails_edit_and_read(hidden_failures_run):
    assert "could not run cleanly" in hidden_failures_run.reason_for(PRE_EDIT)
    assert "could not run cleanly" in hidden_failures_run.reason_for(PRE_READ)


def test_traceback_on_forwarded_stderr_fails_the_probe(hidden_failures_run):
    assert "stderr shows a crash" in hidden_failures_run.reason_for(PRE_AGENT)


def test_posttooluse_handler_exit_code_fails_the_probe(hidden_failures_run):
    # The lint handler still answers, so only the dispatcher's stderr note
    # about ci-watch-arm.py can fail this probe.
    assert "could not run cleanly" in hidden_failures_run.reason_for(POST_BASH)
    assert "exit code 1" in hidden_failures_run.reason_for(
        "handler posttooluse ci-watch-arm.py [Bash]"
    )


# What one dispatcher run leaves on stderr, and what the probe makes of it. The
# stand-in dispatcher answers a Read event with nothing on stdout, exit 0, so
# stderr alone decides. `None`: the probe passes.
ECHO_STDERR_DISPATCHER = (
    "import sys\nfrom pathlib import Path\n\nsys.stdin.read()\n"
    'sys.stderr.write(Path(__file__).with_name("stderr.txt").read_text())\n'
)
DISPATCHER_STDERR = {
    "timeout": ("pretooluse-dispatcher: timeout x.py after 30s", "could not run cleanly"),
    "cannot-run": ("pretooluse-dispatcher: cannot run x.py: FileNotFoundError()", "could not run cleanly"),
    "error-in": ("pretooluse-dispatcher: error in x.py: ValueError()", "could not run cleanly"),
    "unexpected-exit-code": ("pretooluse-dispatcher: x.py returned unexpected exit code 3", "could not run cleanly"),
    "possible-crash": ("pretooluse-dispatcher: x.py: possible crash", "could not run cleanly"),
    "swallowed": ("pretooluse-dispatcher: engram injector failure swallowed", "could not run cleanly"),
    "handler-not-found": ("posttooluse-dispatcher: handler not found, skipping: x.py", "could not run cleanly"),
    "soft-fail": ("prompt-dispatcher: soft-fail x.py exited 1", "could not run cleanly"),
    "exit-digit": ("session-start-dispatcher: x.py exit 3: boom", "could not run cleanly"),
    "dispatcher-crash": ("pretooluse-dispatcher: CRASH: RuntimeError('boom')", "stderr shows a crash"),
    "traceback": ("Traceback (most recent call last):", "stderr shows a crash"),
    "handler-crashed-with": ("x.py: crashed with RuntimeError('boom') - continuing", "stderr shows a crash"),
    "same-words-from-a-handler": (
        "x.py: timeout while waiting; cannot run the tool; error in config; exit 3; soft-fail; swallowed", None),
    "quiet": ("", None),
}
BENIGN_READ_ONLY = _only(
    'benign_probe "pretooluse-dispatcher Read" "pretooluse-dispatcher.py" '
    '"$(make_event PreToolUse Read "" file_path /nonexistent/file)"'
)


@pytest.mark.parametrize("case", DISPATCHER_STDERR)
def test_dispatcher_stderr_is_read_for_crashes_and_for_its_own_notes_only(tmp_path, case):
    stderr_line, expected_reason = DISPATCHER_STDERR[case]
    hooks = _fake_hooks(tmp_path, pretooluse_dispatcher=ECHO_STDERR_DISPATCHER)
    (hooks / "stderr.txt").write_text(stderr_line + "\n" if stderr_line else "")

    (run,) = _runs(tmp_path, hooks, bash_body=BENIGN_READ_ONLY)

    if expected_reason is None:
        assert run.last_line == PASS_LINE, run.stdout
    else:
        assert expected_reason in run.reason_for(PRE_READ)


def test_dispatcher_that_never_answers_is_stopped_and_fails(tmp_path):
    hooks = _fake_hooks(tmp_path, pretooluse_dispatcher=SLEEPING_HOOK)

    (run,) = _runs(tmp_path, hooks, bash_body="DISPATCHER_TIMEOUT_SECONDS=2\n" + BENIGN_READ_ONLY)

    assert "no answer within 2s" in run.reason_for(PRE_READ)
    assert run.last_line == f"{FAIL_PREFIX}1)"


def test_must_answer_probe_fails_when_the_event_is_blocked(tmp_path):
    # The block carries the very text the probe looks for, so only the
    # "was it blocked" check can fail it.
    hooks = _fake_hooks(tmp_path, posttooluse_dispatcher=(
        "import json\nimport sys\n\n"
        "response = json.loads(sys.stdin.read())['tool_response']['stdout']\n"
        "print(json.dumps({'decision': 'block', 'reason': response}))\n"
    ))
    body = _only(
        f'must_answer_probe "{POST_BASH}" "posttooluse-dispatcher.py" '
        '"$(make_event PostToolUse Bash "warning: canary" command "ruff check x.py")" "warning: canary"'
    )

    (run,) = _runs(tmp_path, hooks, bash_body=body)

    assert run.reason_for(POST_BASH) == "a benign event was blocked"


# --- Handlers that crash --------------------------------------------------------------------


@pytest.fixture(scope="module")
def crashing_run(tmp_path_factory):
    def crash(copied: Path) -> None:
        (copied / "write-guard.py").write_text(
            _block_everything("HOOK CRASH — write-guard failed with: boom")
        )
        (copied / "lint-warning-enforcer.py").write_text(RAISING_HOOK)
        (copied / "hook-health-check.py").write_text(RAISING_HOOK)
        (copied / "codesight-hooks.py").write_text(EXIT_ONE_HOOK)

    yield from _run_on_copy(tmp_path_factory.mktemp("crashing"), crash)


def test_guard_that_reports_its_own_crash_as_a_block_fails_edit(crashing_run):
    assert crashing_run.result.returncode != 0, crashing_run.stdout
    assert "HOOK CRASH" in crashing_run.reason_for(PRE_EDIT)
    # A crash block must not satisfy the must-block probe either.
    assert "HOOK CRASH" in crashing_run.reason_for(MOCK_EDIT_PROBE)
    assert "HOOK CRASH" in crashing_run.reason_for("handler pretooluse write-guard.py [Edit]")


def test_crashing_lint_handler_fails_posttooluse(crashing_run):
    assert "could not run cleanly" in crashing_run.reason_for(POST_BASH)
    assert "handler posttooluse lint-warning-enforcer.py" in crashing_run.failed_probes


def test_crashing_health_check_fails_session_start(crashing_run):
    assert SESSION_START in crashing_run.failed_probes
    assert "exit code 1" in crashing_run.reason_for(
        "handler session-start hook-health-check.py [empty event]"
    )


def test_crashing_shared_handler_fails_both_of_its_routes(crashing_run):
    assert "exit code 1" in crashing_run.reason_for(PRE_AGENT)
    assert "could not run cleanly" in crashing_run.reason_for(POST_EDIT)


def test_fails_when_a_guard_crashes(tmp_path):
    def crash(copied: Path) -> None:
        (copied / "write-guard.py").write_text(RAISING_HOOK)

    (run,) = _run_on_copy(tmp_path, crash)

    assert run.result.returncode != 0, run.stdout
    assert "exit code 1" in run.reason_for(PRE_EDIT)
    # The health check sees the same crash, so session start reports it too.
    assert "write-guard.py" in run.reason_for(SESSION_START)
    assert run.failed_probes == {
        # every Edit the gate before it lets through
        PRE_EDIT, MOCK_EDIT_PROBE, PRE_TEST_EDIT, PLAN_START, PLAN_CLEAN,
        "handler pretooluse write-guard.py",
        SESSION_START, "handler session-start hook-health-check.py",
    }
    assert run.last_line.startswith(FAIL_PREFIX), run.stdout


def test_handler_that_never_returns_fails_the_direct_run(tmp_path):
    hooks = _fake_hooks(tmp_path, slow_handler=SLEEPING_HOOK)
    body = (
        "DIRECT_RUN_TIMEOUT_SECONDS=1\nprobe_setup\n"
        'printf \'pretooluse\\t%s\\n\' "$HOOKS_DIR/slow-handler.py" >"$MANIFEST_FILE"\n'
        'save_event pretooluse Read "$(make_event PreToolUse Read "" file_path /nonexistent/file)"\n'
        "direct_pass\nfinish\n"
    )

    (run,) = _runs(tmp_path, hooks, bash_body=body)

    assert run.reason_for("handler pretooluse slow-handler.py [Read]") == "timeout after 1s"


def test_direct_pass_with_nothing_to_run_fails(tmp_path):
    _symlinked_repo_hooks(tmp_path)

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=_only(': >"$MANIFEST_FILE"', "direct_pass"))

    assert run.reason_for("handler") == "the manifest lists no handler to run"


def test_helper_pass_that_crashes_counts_as_a_failure(tmp_path):
    # A pass whose helper dies prints no FAIL line of its own; the run must
    # still not be able to end in PASS.
    _symlinked_repo_hooks(tmp_path)

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=_only('helper_pass "handler" no-such-helper-command'))

    assert run.reason_for("handler") == "the probe helper failed"
    assert run.last_line == f"{FAIL_PREFIX}1)"


def test_judge_that_crashes_fails_the_probe(tmp_path):
    # The judge says `ok` or gives a reason. One that dies says nothing, and
    # nothing must not read as a pass.
    _symlinked_repo_hooks(tmp_path)
    body = _only('RUN_STATUS=0', ': >"$STDOUT_FILE"', ': >"$STDERR_FILE"', f'judge "{PRE_READ}" no-such-judge')

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=body)

    assert run.reason_for(PRE_READ) == "the probe could not read the answer"


def test_hook_that_could_not_be_started_fails_the_probe(tmp_path):
    hooks = _fake_hooks(tmp_path, pretooluse_dispatcher=SILENT_HOOK)

    (run,) = _runs(tmp_path, hooks, bash_body="probe_setup\nHOOK_CWD=/nonexistent/probe-cwd\n" + (
        'benign_probe "pretooluse-dispatcher Read" "pretooluse-dispatcher.py" '
        '"$(make_event PreToolUse Read "" file_path /nonexistent/file)"\nfinish\n'
    ))

    assert run.reason_for(PRE_READ) == "the probe helper could not run the hook"


# --- What the health check reports -------------------------------------------------------------


def test_unhealthy_hook_report_fails_session_start(tmp_path):
    def add_broken_hook(copied: Path) -> None:
        # Not routed by any dispatcher: only the health check can notice it.
        (copied / "broken-extra.py").write_text("import sys\n\nsys.exit(3)\n")

    (run,) = _run_on_copy(
        tmp_path, add_broken_hook, bash_body=_only("manifest_pass", "session_start_probe", "direct_pass")
    )

    assert run.result.returncode != 0, run.stdout
    assert run.failed_probes == {SESSION_START, "handler session-start hook-health-check.py"}
    assert "reports unhealthy hooks: broken-extra.py" in run.reason_for(SESSION_START)
    assert "reports unhealthy hooks: broken-extra.py" in run.reason_for(
        "handler session-start hook-health-check.py [empty event]"
    )


@pytest.mark.parametrize(
    ("report", "expected_reason"),
    [
        # The canary's name is in the output, but not in the unhealthy list.
        (f"All hooks healthy, {CANARY_NAME} included.", "no evidence the checks ran"),
        (f"Hook health check: 1 {UNHEALTHY_MARKER}.\n  - some-other-hook.py: exit code 3\n\n{CANARY_NAME}",
         "no evidence the checks ran"),
        (f"Hook health check: 2 {UNHEALTHY_MARKER}.\n(the list did not survive)\n\n  - {CANARY_NAME}: exit code 3",
         "no entry of the list could be read"),
    ],
    ids=["canary-named-outside-a-list", "canary-named-after-the-list", "list-with-no-readable-entry"],
)
def test_session_start_needs_the_canary_inside_a_readable_unhealthy_list(tmp_path, report, expected_reason):
    def replace_health_check(copied: Path) -> None:
        (copied / "hook-health-check.py").write_text(_health_check_printing(report))

    (run,) = _run_on_copy(tmp_path, replace_health_check, bash_body=_only("session_start_probe"))

    assert expected_reason in run.reason_for(SESSION_START)


# --- The commit must be blocked for the right reason ----------------------------------------------


@pytest.mark.parametrize(
    ("block_reason", "expected_complaint"),
    [
        ("Ambiguous working directory for a commit/push/merge", "does not start with"),
        (f"Force push refused. (See also: {COMMIT_GATE_MARKER})", "does not start with"),
        (f"{COMMIT_GATE_MARKER}\n\nCOMMIT MESSAGE UNPARSEABLE", "another reason"),
        (f"{COMMIT_GATE_MARKER}\n\nAmbiguous working directory", "another reason"),
    ],
    ids=["no-checklist-marker", "marker-only-mentioned", "marker-plus-unparseable", "marker-plus-ambiguous"],
)
def test_commit_blocked_for_another_reason_fails(tmp_path, block_reason, expected_complaint):
    def wrong_reason(copied: Path) -> None:
        (copied / "git-safety-guard.py").write_text(_block_when("command", " commit ", block_reason))

    (run,) = _run_on_copy(tmp_path, wrong_reason, bash_body=_only("commit_probe"))

    assert run.result.returncode != 0, run.stdout
    assert run.failed_probes == {COMMIT_PROBE}
    assert expected_complaint in run.reason_for(COMMIT_PROBE)


# --- Compile pass ---------------------------------------------------------------------------


COMPILE_ONLY = _only("compile_pass")


@pytest.mark.parametrize("broken_file", ["lint-warning-enforcer.py", "_lib/output.py"])
def test_fails_on_syntax_error(tmp_path, broken_file):
    def break_syntax(copied: Path) -> None:
        (copied / broken_file).write_text("def (\n")

    (run,) = _run_on_copy(tmp_path, break_syntax, bash_body=COMPILE_ONLY)

    assert run.result.returncode != 0, run.stdout
    assert len(run.fail_lines) == 1, run.stdout
    assert run.fail_lines[0].startswith(f"FAIL compile {broken_file}: SyntaxError"), run.stdout
    assert run.last_line.startswith(FAIL_PREFIX), run.stdout


def test_hooks_dir_with_nothing_to_compile_fails(tmp_path):
    hooks = _fake_hooks(tmp_path)

    (run,) = _runs(tmp_path, hooks, bash_body=COMPILE_ONLY)

    assert run.fail_lines == [f"FAIL compile: no hook file compiled in {hooks}"]


def test_syntax_error_in_a_source_only_hook_fails_in_the_per_file_symlink_layout(tmp_path):
    home, deployed, source = _per_file_symlink_layout(tmp_path)
    # Only the session-start dispatcher runs this hook, and the probe skips it
    # there, so the compile pass is the one place the error can show.
    (source / "engram-session-start.py").write_text("def (\n")

    (run,) = _runs(home, deployed)

    assert run.result.returncode != 0, run.stdout
    assert len(run.fail_lines) == 1, run.stdout
    assert run.fail_lines[0].startswith("FAIL compile engram-session-start.py (in "), run.stdout


# --- Manifest pass ---------------------------------------------------------------------------


MANIFEST_ONLY = _only("manifest_pass")


@pytest.fixture(scope="module")
def broken_routes_run(tmp_path_factory):
    """One kind of broken route per dispatcher; only the manifest pass is run."""
    def break_routes(copied: Path) -> None:
        (copied / "pretooluse-dispatcher.py").write_text("ROUTES = 1\n")
        (copied / "posttooluse-dispatcher.py").unlink()
        (copied / "ci-orphan-detector.sh").unlink()
        (copied / "ci-orphan-detector.sh").symlink_to(copied / "deleted-target.sh")
        (copied / "ci-watch-inject.py").unlink()

    yield from _run_on_copy(tmp_path_factory.mktemp("broken-routes"), break_routes, bash_body=MANIFEST_ONLY)


def test_broken_routes_fail_exactly_their_own_manifest_lines(broken_routes_run):
    assert broken_routes_run.failed_probes == {
        "manifest pretooluse-dispatcher.py",
        "manifest posttooluse-dispatcher.py",
        "manifest session-start-dispatcher.py -> ci-orphan-detector.sh",
        "manifest prompt-dispatcher.py -> ci-watch-inject.py",
    }
    # A dispatcher with a broken route gets no PASS line next to its FAIL lines.
    assert not any(line.startswith("PASS manifest ") for line in broken_routes_run.stdout.splitlines())


def test_dispatcher_that_names_no_handler_fails(broken_routes_run):
    assert broken_routes_run.reason_for("manifest pretooluse-dispatcher.py") == "names no handler file"


def test_missing_dispatcher_file_fails(broken_routes_run):
    assert "dispatcher file not found" in broken_routes_run.reason_for("manifest posttooluse-dispatcher.py")


def test_missing_session_start_check_that_the_probe_runs_fails(tmp_path):
    # Unlike the checks on the probe's skip list, which may be absent.
    def remove_health_check(copied: Path) -> None:
        (copied / "hook-health-check.py").unlink()

    (run,) = _run_on_copy(tmp_path, remove_health_check, bash_body=MANIFEST_ONLY)

    assert run.failed_probes == {"manifest session-start-dispatcher.py -> hook-health-check.py"}
    assert "handler file not found" in run.reason_for(
        "manifest session-start-dispatcher.py -> hook-health-check.py"
    )
    assert not any(line.startswith("PASS manifest session-start") for line in run.stdout.splitlines())


def test_route_to_a_dangling_symlink_fails_even_for_a_check_the_probe_skips(broken_routes_run):
    reason = broken_routes_run.reason_for("manifest session-start-dispatcher.py -> ci-orphan-detector.sh")
    assert "routes to a dangling symlink" in reason


def test_missing_prompt_handler_inside_the_hooks_dir_fails(broken_routes_run):
    reason = broken_routes_run.reason_for("manifest prompt-dispatcher.py -> ci-watch-inject.py")
    assert "handler file not found" in reason


def test_dispatcher_that_raises_at_import_fails(tmp_path):
    def break_import(copied: Path) -> None:
        (copied / "session-start-dispatcher.py").write_text(RAISING_HOOK)

    (run,) = _run_on_copy(tmp_path, break_import, bash_body=MANIFEST_ONLY)

    assert run.failed_probes == {"manifest session-start-dispatcher.py"}
    assert "cannot be loaded: RuntimeError: boom" in run.reason_for("manifest session-start-dispatcher.py")


def test_dispatcher_that_hangs_at_import_fails_instead_of_hanging_the_probe(tmp_path):
    def hang_at_import(copied: Path) -> None:
        (copied / "session-start-dispatcher.py").write_text(SLEEPING_HOOK)

    (run,) = _run_on_copy(
        tmp_path, hang_at_import, bash_body="MANIFEST_LOAD_TIMEOUT_SECONDS=2\n" + MANIFEST_ONLY
    )

    assert run.failed_probes == {"manifest session-start-dispatcher.py"}
    assert "cannot be loaded: no answer within 2s" in run.reason_for("manifest session-start-dispatcher.py")


def test_dispatcher_without_a_main_guard_is_not_run_for_real_by_the_manifest_pass(tmp_path):
    ran_for_real = tmp_path / "prompt-hook-ran"
    home = tmp_path / "home"

    def drop_main_guard(copied: Path) -> None:
        # main() now runs at import, after a line that leaves a file in
        # whatever HOME the dispatcher is loaded with.
        _replace_once(
            copied / "prompt-dispatcher.py", 'if __name__ == "__main__":',
            'Path(os.path.expanduser("~"), "loaded-with-this-home").write_text("x")\nif True:',
        )
        (copied / "session-capture-check.py").write_text(
            f"from pathlib import Path\n\nPath({str(ran_for_real)!r}).write_text('ran')\n"
        )

    (run,) = _run_on_copy(home, drop_main_guard, bash_body=MANIFEST_ONLY)

    assert "cannot be loaded" in run.reason_for("manifest prompt-dispatcher.py")
    assert not ran_for_real.exists()
    assert not (home / "loaded-with-this-home").exists()


def test_dispatcher_that_reads_stdin_at_import_cannot_hang_the_probe(tmp_path):
    # The probe's own stdin is a pipe nobody writes to or closes.
    copied = _copied_hooks(tmp_path)
    (copied / "posttooluse-dispatcher.py").write_text("import sys\n\nsys.stdin.read()\nsys.exit(0)\n")
    open_pipe = subprocess.Popen(["sleep", "60"], stdout=subprocess.PIPE)
    try:
        with _temp_dir_outside_the_repo() as tmpdir:
            result = subprocess.run(
                ["bash", *_probe_arguments(MANIFEST_ONLY, ())],
                capture_output=True, text=True, timeout=45, stdin=open_pipe.stdout,
                env=_probe_env(tmp_path, tmpdir), cwd=str(tmp_path),
            )
    finally:
        open_pipe.kill()
        open_pipe.wait()

    # It read an empty stdin and went on to its sys.exit(0); it was not timed out.
    assert (
        "FAIL manifest posttooluse-dispatcher.py: cannot be loaded: it stopped at import with exit code 0"
        in result.stdout.splitlines()
    ), result.stdout


# --- Killed mid-run ---------------------------------------------------------------------------


# A handler that, when the direct pass (and nothing else) starts it for a Bash
# event, says so, waits, and then writes into TMPDIR, creating it if need be.
SLOW_WHEN_RUN_DIRECTLY = '''\
import os
import subprocess
import sys
import time
from pathlib import Path

payload = sys.stdin.read()
parent = subprocess.run(
    ["ps", "-o", "command=", "-p", str(os.getppid())], capture_output=True, text=True
).stdout
if "probe_helper.py" in parent and '"Bash"' in payload:
    Path({started!r}).write_text("started")
    time.sleep({seconds})
    temp_dir = Path(os.environ["TMPDIR"])
    temp_dir.mkdir(parents=True, exist_ok=True)
    (temp_dir / "written-after-the-probe-ended").write_text("still running")
'''


def test_term_during_the_direct_pass_stops_the_handlers_and_removes_the_temp_dir(tmp_path):
    started = tmp_path / "direct-run-started"
    handler_seconds = 3
    copied = _copied_hooks(tmp_path / "home")
    (copied / "ci-watch-arm.py").write_text(
        SLOW_WHEN_RUN_DIRECTLY.format(started=str(started), seconds=handler_seconds)
    )
    body = _only(
        "manifest_pass",
        'save_event posttooluse Bash "$(make_event PostToolUse Bash "" command "ls")"',
        "direct_pass",
    )

    with _temp_dir_outside_the_repo() as tmpdir:
        probe = subprocess.Popen(
            ["bash", *_probe_arguments(body, ())], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, stdin=subprocess.DEVNULL, env=_probe_env(tmp_path / "home", tmpdir),
            cwd=str(tmp_path),
        )
        try:
            deadline = time.monotonic() + 120
            while not started.exists() and probe.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert started.exists(), "the direct pass never started the slow handler"
            signalled_at = time.monotonic()
            probe.send_signal(signal.SIGTERM)
            stdout, _stderr = probe.communicate(timeout=20)
            seconds_to_exit = time.monotonic() - signalled_at
        finally:
            if probe.poll() is None:
                probe.kill()
                probe.communicate()
        time.sleep(handler_seconds)  # past the moment a surviving handler would have written
        left_behind = sorted(str(path.relative_to(tmpdir)) for path in tmpdir.rglob("*"))

    assert probe.returncode == 143
    assert PASS_LINE not in stdout
    # It did not wait for the handler to finish before it reacted.
    assert seconds_to_exit < handler_seconds - 1
    assert left_behind == []


# --- Setup --------------------------------------------------------------------------------


def test_missing_hooks_dir_fails_setup(tmp_path):
    (run,) = _runs(tmp_path, tmp_path / ".claude" / "hooks")

    assert run.fail_lines == [f"FAIL setup: hooks dir not found: {tmp_path}/.claude/hooks"]
    assert run.last_line == f"{FAIL_PREFIX}1)"


def test_relative_home_fails_setup_before_anything_is_created(tmp_path):
    with _temp_dir_outside_the_repo() as tmpdir:
        result = _run_bash([str(PROBE_SCRIPT)], "relative-home", tmpdir, cwd=tmp_path)
        left_in_tmpdir = list(tmpdir.iterdir())

    assert result.stdout.splitlines()[-2:] == [
        "FAIL setup: HOME is not an absolute path", f"{FAIL_PREFIX}1)",
    ], result.stdout
    assert list(tmp_path.iterdir()) == []
    assert left_in_tmpdir == []


def test_tmpdir_below_a_migration_directory_fails_setup_with_the_cause(tmp_path):
    # write-guard.py treats every file below a `migrations` directory that is
    # not in a repository as a deployed migration, so the benign Edit would be
    # blocked and the probe would blame the guard.
    _symlinked_repo_hooks(tmp_path)
    with _temp_dir_outside_the_repo() as outer:
        tmpdir = outer / "migrations"
        tmpdir.mkdir()
        result = _run_bash([str(PROBE_SCRIPT)], tmp_path, tmpdir)
        left_in_tmpdir = list(tmpdir.iterdir())

    fail_lines = [line for line in result.stdout.splitlines() if line.startswith("FAIL ")]
    assert len(fail_lines) == 1, result.stdout
    assert fail_lines[0].startswith("FAIL setup: unusable TMPDIR: "), result.stdout
    assert result.stdout.splitlines()[-1] == f"{FAIL_PREFIX}1)"
    assert left_in_tmpdir == []


# --- Checks on the probe's own inputs ------------------------------------------------------------


@pytest.mark.parametrize("event", ["", "not json"], ids=["empty", "not-json"])
def test_event_that_is_not_json_fails_instead_of_passing(tmp_path, event):
    _symlinked_repo_hooks(tmp_path)
    body = _only('benign_probe "pretooluse-dispatcher Edit" "pretooluse-dispatcher.py" "$2"')

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=body, arguments=(event,))

    assert run.result.returncode != 0, run.stdout + run.result.stderr
    assert run.reason_for(PRE_EDIT) == "the probe built an event that is empty or not valid JSON"


def test_scratch_repo_that_resolves_elsewhere_is_left_alone(tmp_path):
    # GIT_DIR is exported AFTER the scrub, so this reaches the check that
    # stands behind it: the commit probe must neither initialise nor stage
    # anything in the repository git resolves to.
    _symlinked_repo_hooks(tmp_path / "home")
    other_repo = _other_repo(tmp_path / "other-repo")
    index_before = _index_state(other_repo)
    git_dir_before = _tree_state(other_repo / ".git")
    body = 'probe_setup\nexport GIT_DIR="$2"\ncommit_probe\nunset GIT_DIR\nfinish\n'

    (run,) = _runs(tmp_path / "home", HOOKS_DIR, bash_body=body, arguments=(str(other_repo / ".git"),))

    assert run.result.returncode != 0, run.stdout + run.result.stderr
    assert "git resolves the scratch repo to another repository" in run.reason_for(COMMIT_PROBE)
    assert _index_state(other_repo) == index_before
    assert _tree_state(other_repo / ".git") == git_dir_before


def test_helper_answer_reading_accepts_both_block_shapes(tmp_path):
    # The probe's must-block judge, called through the real script, on the two
    # shapes a hook can block with, on an allow answer and on plain text.
    _symlinked_repo_hooks(tmp_path)
    did_not_block = "the guard did not block (no decision=block and no permissionDecision=deny)"
    answers = {
        "legacy": json.dumps({"decision": "block", "reason": "MARKER and more"}),
        "deny": json.dumps({"hookSpecificOutput": {
            "permissionDecision": "deny", "permissionDecisionReason": "MARKER and more"}}),
        "allow": json.dumps({"hookSpecificOutput": {
            "permissionDecision": "allow", "permissionDecisionReason": "MARKER and more"}}),
        "plain": "MARKER, but not a JSON answer",
    }
    body = (
        "probe_setup\nshift\n"
        'for answer in "$@"; do\n'
        '    printf \'%s\' "$answer" >"$STDOUT_FILE"\n'
        '    echo "verdict: $(helper must-block "$STDOUT_FILE" "MARKER")"\n'
        "done\n"
    )

    (run,) = _runs(tmp_path, HOOKS_DIR, bash_body=body, arguments=tuple(answers.values()))

    verdicts = [line[len("verdict: "):] for line in run.stdout.splitlines() if line.startswith("verdict: ")]
    assert dict(zip(answers, verdicts)) == {
        "legacy": "ok", "deny": "ok", "allow": did_not_block, "plain": did_not_block,
    }
