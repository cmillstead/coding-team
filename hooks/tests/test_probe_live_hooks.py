"""Tests for scripts/probe-live-hooks.sh.

The probe is the safety tool run after every edit to a live hook, so it has to
be shown answering BOTH ways: PASS on healthy hooks, and FAIL (naming the right
probe) on each kind of damage: a guard that crashes, one that has gone silent,
one that blocks everything, and a handler whose failure a dispatcher hides.

Every test runs the real script as a subprocess with a temp HOME. Damage is
always done to a real COPY of the hooks dir, never to the repo's own hooks/.
Several kinds of damage that fail different probes share one copy and one run,
because a run takes several seconds; each test then asserts on its own FAIL line.
"""

import json
import os
import shutil
import subprocess
import tempfile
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
MOCK_BLOCK_MARKER = "Mock usage detected"

PRE_EDIT = "pretooluse-dispatcher Edit"
PRE_BASH = "pretooluse-dispatcher Bash"
PRE_AGENT = "pretooluse-dispatcher Agent"
PRE_READ = "pretooluse-dispatcher Read"
PRE_SKILL = "pretooluse-dispatcher Skill"
COMMIT_PROBE = "pretooluse-dispatcher commit (must block)"
MOCK_EDIT_PROBE = "pretooluse-dispatcher mock Edit (must block)"
POST_BASH = "posttooluse-dispatcher Bash (must answer)"
POST_EDIT = "posttooluse-dispatcher Edit"
POST_SKILL = "posttooluse-dispatcher Skill"
SESSION_START = "session-start-dispatcher"
DISPATCHER_PROBES = [
    PRE_EDIT, PRE_BASH, PRE_AGENT, PRE_READ, PRE_SKILL, COMMIT_PROBE, MOCK_EDIT_PROBE,
    POST_BASH, POST_EDIT, POST_SKILL, SESSION_START,
]

# Hooks the dispatchers load from their own resolved directory; the live
# ~/.claude/hooks has no entry for them.
SOURCE_ONLY_HOOKS = {"clean-tree-gate.py", "engram-pretool-inject.py", "engram-session-start.py"}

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
# probe still gets the real answer. Any GIT_* variable counts as a leak.
WITNESS_GUARD = f'''\
import os
import re
import runpy
import sys
from pathlib import Path

FORBIDDEN = {FORBIDDEN_IN_HOOK_ENV!r}
temp_root = os.path.realpath(os.environ.get("TMPDIR", "/nonexistent")) + os.sep


def inside_temp_dir(name):
    return os.path.realpath(os.environ.get(name, "/")).startswith(temp_root)


problems = sorted(name for name in os.environ if name in FORBIDDEN or name.startswith("GIT_"))
if not inside_temp_dir("ACTIVE_PLAN_CACHE_FILE"):
    problems.append("ACTIVE_PLAN_CACHE_FILE is not inside the probe temp dir")
if not inside_temp_dir("ENGRAM_DELIVERY_LOG"):
    problems.append("ENGRAM_DELIVERY_LOG is not inside the probe temp dir")
if os.environ.get("PYTHONDONTWRITEBYTECODE") != "1":
    problems.append("PYTHONDONTWRITEBYTECODE is not 1")
if not re.fullmatch(r"probe-live-hooks-\\d+-\\d+", os.environ.get("CLAUDE_CODE_SESSION_ID", "")):
    problems.append("CLAUDE_CODE_SESSION_ID is not a per-run probe id")
if not (os.path.realpath(os.getcwd()) + os.sep).startswith(temp_root):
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


def _block_commits_only(reason: str) -> str:
    """A git guard that blocks a commit with `reason` and is silent otherwise."""
    return (
        "import json\nimport sys\n\n"
        "command = json.loads(sys.stdin.read() or '{}').get('tool_input', {}).get('command', '')\n"
        "if ' commit ' in command:\n"
        f"    print(json.dumps({{'decision': 'block', 'reason': {reason!r}}}))\n"
    )


def _crashed_with(hook_name: str) -> str:
    """A handler that swallows its own exception: stderr note, exit 0."""
    return (
        "import sys\n\nsys.stdin.read()\n"
        f"print({hook_name!r} + ': crashed with RuntimeError(\"boom\") - continuing', "
        "file=sys.stderr)\n"
    )


# A health check that lists every hook name (so the canary is "reported") but
# has swallowed an exception: only running it directly can see that.
HEALTH_CHECK_WITH_SWALLOWED_CRASH = (
    "import sys\nfrom pathlib import Path\n\n"
    "print('\\n'.join(sorted(p.name for p in (Path.home() / '.claude' / 'hooks').glob('*.py'))))\n"
    + "print('hook-health-check.py: crashed with RuntimeError(\"boom\") - continuing', "
    "file=sys.stderr)\n"
)

# An allow answer on stdout with a traceback on stderr, exit 0: the pretooluse
# dispatcher forwards both, and only the stderr check can tell it is broken.
ALLOW_WITH_TRACEBACK = (
    "import json\nimport sys\n\nsys.stdin.read()\n"
    "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
    "'permissionDecision': 'allow'}}))\n"
    "print('Traceback (most recent call last): boom', file=sys.stderr)\n"
)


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
def _temp_dir_outside_the_repo():
    """A TMPDIR for one run. pytest's tmp_path lives inside this git repo, and
    the probe's own files must sit outside any repo, as they do in production."""
    path = Path(tempfile.mkdtemp(prefix="probe-live-hooks-run-")).resolve()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _probe_env(home: Path, tmpdir: Path, extra_env: dict | None) -> dict:
    return {**os.environ, **(extra_env or {}), "HOME": str(home), "TMPDIR": str(tmpdir)}


def _run_probe(home: Path, tmpdir: Path, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    """Run the probe script with HOME and TMPDIR redirected."""
    return subprocess.run(
        ["bash", str(PROBE_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=600,
        env=_probe_env(home, tmpdir, extra_env),
        cwd=str(home),
    )


def _run_probe_functions(
    home: Path, tmpdir: Path, bash_body: str, *arguments: str, extra_env: dict | None = None
) -> subprocess.CompletedProcess:
    """Source the real script and call some of its functions, for the two
    checks no damaged hooks dir can reach (they guard the probe's own inputs)."""
    return subprocess.run(
        ["bash", "-c", f'source "$1"\n{bash_body}', "probe", str(PROBE_SCRIPT), *arguments],
        capture_output=True,
        text=True,
        timeout=600,
        env=_probe_env(home, tmpdir, extra_env),
        cwd=str(home),
    )


def _copied_hooks(home: Path) -> Path:
    """Build <home>/.claude/hooks as a real copy of the repo hooks dir.

    Copies, not symlinks, so nothing a test writes can follow a link into the
    live hooks. Caches are left out, so a __pycache__ found later is the probe's.
    """
    copied = home / ".claude" / "hooks"
    shutil.copytree(
        HOOKS_DIR,
        copied,
        ignore=shutil.ignore_patterns(
            "tests", "__pycache__", ".ruff_cache", ".mypy_cache", ".pytest_cache"
        ),
    )
    return copied


def _symlinked_repo_hooks(home: Path) -> Path:
    """<home>/.claude/hooks as one symlink to the repo hooks dir (read-only use)."""
    claude_dir = home / ".claude"
    claude_dir.mkdir(parents=True)
    (claude_dir / "hooks").symlink_to(HOOKS_DIR, target_is_directory=True)
    return claude_dir / "hooks"


def _run_on_copy(home: Path, damage=None, extra_env: dict | None = None):
    """Copy the hooks into `home`, apply `damage(copied_hooks_dir)`, run the probe."""
    copied = _copied_hooks(home)
    if damage is not None:
        damage(copied)
    with _temp_dir_outside_the_repo() as tmpdir:
        yield ProbeRun(_run_probe(home, tmpdir, extra_env), home, copied, tmpdir)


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


def _tree_state(root: Path) -> dict[str, tuple[int, int]]:
    """(mtime, size) of every path under root, __pycache__ included. tests/ and
    the tool caches are left out: pytest itself writes there during a run."""
    ignored = {"tests", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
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

    state_before = _tree_state(HOOKS_DIR)
    with _temp_dir_outside_the_repo() as tmpdir:
        result = _run_probe(tmp_path, tmpdir)
    state_after = _tree_state(HOOKS_DIR)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == PASS_LINE, result.stdout
    assert [line for line in result.stdout.splitlines() if line.startswith("FAIL ")] == []
    changed = sorted(
        name for name in state_before.keys() | state_after.keys()
        if state_before.get(name) != state_after.get(name)
    )
    assert changed == [], f"the probe changed the repo hooks dir: {changed}"


@pytest.fixture(scope="module")
def clean_run(tmp_path_factory):
    """A pristine copy plus one dangling symlink for a hook nothing routes to
    (what ~/.claude/hooks holds after a later task deletes a hook)."""
    def add_dangling_symlink(copied: Path) -> None:
        (copied / "retired-hook.py").symlink_to(copied / "deleted-target.py")

    yield from _run_on_copy(tmp_path_factory.mktemp("clean"), add_dangling_symlink)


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


def test_dangling_symlink_is_a_skip_not_a_failure(clean_run):
    # The health check reports the dead link as unhealthy; the probe tolerates
    # exactly that entry and says SKIP in its compile pass.
    assert clean_run.result.returncode == 0, clean_run.stdout
    assert "SKIP (dangling symlink) compile retired-hook.py" in clean_run.stdout.splitlines()


def test_says_plainly_what_it_does_not_run(clean_run):
    assert "SKIP prompt-dispatcher run (" in clean_run.stdout
    assert "SKIP posttooluse-dispatcher mcp__codesight__query (" in clean_run.stdout


def test_temp_dir_is_removed_after_a_pass(clean_run):
    assert list(clean_run.tmpdir.iterdir()) == []


def test_writes_no_bytecode_into_the_hooks_dir(clean_run):
    # The copy was made without caches, so any __pycache__ is the probe's doing.
    assert list(clean_run.hooks.rglob("__pycache__")) == []


def test_engram_delivery_log_is_not_written_under_home(clean_run):
    assert not (clean_run.home / ".claude" / "logs").exists()


def _per_file_symlink_layout(root: Path) -> tuple[Path, Path, Path]:
    """The live layout: <home>/.claude/hooks holds one symlink per deployed hook
    and none for the source-only hooks. Returns (home, hooks dir, source dir);
    the links point into a COPY of the repo hooks, never into the repo."""
    source = root / "source-hooks"
    shutil.copytree(
        HOOKS_DIR, source,
        ignore=shutil.ignore_patterns(
            "tests", "__pycache__", ".ruff_cache", ".mypy_cache", ".pytest_cache"
        ),
    )
    deployed = root / "home" / ".claude" / "hooks"
    deployed.mkdir(parents=True)
    for entry in source.iterdir():
        if entry.name not in SOURCE_ONLY_HOOKS:
            (deployed / entry.name).symlink_to(entry)
    return root / "home", deployed, source


@pytest.fixture(scope="module")
def live_layout_run(tmp_path_factory):
    home, deployed, _source = _per_file_symlink_layout(tmp_path_factory.mktemp("live-layout"))
    with _temp_dir_outside_the_repo() as tmpdir:
        yield ProbeRun(_run_probe(home, tmpdir), home, deployed, tmpdir)


def test_passes_in_the_per_file_symlink_layout(live_layout_run):
    assert live_layout_run.result.returncode == 0, live_layout_run.stdout
    assert live_layout_run.fail_lines == []
    assert live_layout_run.last_line == PASS_LINE


def test_leaves_no_session_state_file_behind(live_layout_run):
    # The engram injector records the probe's Edit target (a path inside this
    # run's TMPDIR) in a session-keyed state file under /tmp; the probe must
    # remove it. Asserted in the live layout because in a plain copy the health
    # check also starts engram-session-start.py, which clears that file itself.
    leftovers = []
    for path in Path("/tmp").glob("engram-delivery-dedup-*.json*"):
        try:
            content = path.read_text(errors="replace")
        except OSError:
            continue  # another session's file, removed or unreadable: not ours
        if str(live_layout_run.tmpdir) in content:
            leftovers.append(str(path))
    assert leftovers == []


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
        "GIT_SAFETY_ALLOW_COMPOUND": "1",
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


def test_witness_fails_the_run_for_a_variable_the_probe_does_not_scrub(tmp_path):
    # Control for the three tests above: the witness is live, so their PASS
    # means the variables were removed, not that nobody looked.
    (run,) = _run_on_copy(tmp_path, _install_witness, {"PROBE_WITNESS_CONTROL": "1"})

    assert run.result.returncode != 0, run.stdout
    assert PRE_BASH in run.failed_probes, run.stdout
    assert "probe environment leak: PROBE_WITNESS_CONTROL" in run.stdout


# --- Guards that have gone silent ------------------------------------------------------


@pytest.fixture(scope="module")
def silenced_run(tmp_path_factory):
    def silence(copied: Path) -> None:
        for name in ("git-safety-guard.py", "write-guard.py", "lint-warning-enforcer.py",
                     "hook-health-check.py"):
            (copied / name).write_text(SILENT_HOOK)

    yield from _run_on_copy(tmp_path_factory.mktemp("silenced"), silence)


def test_silenced_hooks_fail_exactly_the_probes_that_need_an_answer(silenced_run):
    assert silenced_run.result.returncode != 0, silenced_run.stdout
    assert silenced_run.failed_probes == {COMMIT_PROBE, MOCK_EDIT_PROBE, POST_BASH, SESSION_START}
    assert silenced_run.last_line == f"{FAIL_PREFIX}4)", silenced_run.stdout


def test_commit_probe_fails_when_guard_is_silent(silenced_run):
    assert "did not block" in silenced_run.reason_for(COMMIT_PROBE)


def test_silent_write_guard_fails_the_must_block_edit(silenced_run):
    assert "did not block" in silenced_run.reason_for(MOCK_EDIT_PROBE)


def test_silent_lint_handler_fails_the_must_answer_probe(silenced_run):
    assert "no handler reacted" in silenced_run.reason_for(POST_BASH)


def test_silent_health_check_gives_no_evidence_the_checks_ran(silenced_run):
    assert "no evidence the checks ran" in silenced_run.reason_for(SESSION_START)


def test_temp_dir_is_removed_after_a_fail(silenced_run):
    assert list(silenced_run.tmpdir.iterdir()) == []


# --- Guards that block everything, and a route to a missing handler ----------------------------


@pytest.fixture(scope="module")
def blocking_run(tmp_path_factory):
    def block_everything(copied: Path) -> None:
        # Each fake carries the wording its must-block probe looks for, so only
        # the "a benign event was blocked" check can catch it.
        (copied / "write-guard.py").write_text(_block_everything(MOCK_BLOCK_MARKER))
        (copied / "git-safety-guard.py").write_text(_deny_everything(COMMIT_GATE_MARKER))
        (copied / "paul-apply-agent-guard.py").write_text(_block_everything("always"))
        (copied / "coding-team-lifecycle.py").write_text(_block_everything("always"))
        (copied / "ci-watch-arm.py").unlink()

    yield from _run_on_copy(tmp_path_factory.mktemp("blocking"), block_everything)


def test_block_everything_guards_fail_exactly_the_benign_probes(blocking_run):
    assert blocking_run.result.returncode != 0, blocking_run.stdout
    assert blocking_run.failed_probes == {
        PRE_EDIT, PRE_BASH, PRE_AGENT, POST_SKILL,
        POST_BASH, "manifest posttooluse-dispatcher.py -> ci-watch-arm.py",
    }


def test_block_everything_write_guard_fails_the_benign_edit(blocking_run):
    assert "benign event was blocked" in blocking_run.reason_for(PRE_EDIT)


def test_block_everything_git_guard_fails_the_benign_bash(blocking_run):
    # The deny shape counts as a block too.
    assert "benign event was blocked" in blocking_run.reason_for(PRE_BASH)


def test_blocked_agent_and_skill_routes_are_reported(blocking_run):
    assert "benign event was blocked" in blocking_run.reason_for(PRE_AGENT)
    assert "benign event was blocked" in blocking_run.reason_for(POST_SKILL)


def test_route_to_a_missing_handler_fails(blocking_run):
    manifest_probe = "manifest posttooluse-dispatcher.py -> ci-watch-arm.py"
    assert "handler file not found" in blocking_run.reason_for(manifest_probe)
    # The dispatcher skips the missing file and exits 0; its stderr note is the
    # only trace at run time.
    assert "could not run cleanly" in blocking_run.reason_for(POST_BASH)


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
        "handler posttooluse coding-team-lifecycle.py",
        "handler session-start hook-health-check.py",
        PRE_EDIT, PRE_READ, "handler pretooluse engram-pretool-inject.py",
        PRE_AGENT, "handler pretooluse paul-apply-agent-guard.py",
        POST_BASH, "handler posttooluse ci-watch-arm.py",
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
        PRE_EDIT, MOCK_EDIT_PROBE, "handler pretooluse write-guard.py",
        SESSION_START, "handler session-start hook-health-check.py",
    }
    assert run.last_line.startswith(FAIL_PREFIX), run.stdout


def test_unhealthy_hook_report_fails_session_start(tmp_path):
    def add_broken_hook(copied: Path) -> None:
        # Not routed by any dispatcher: only the health check can notice it.
        (copied / "broken-extra.py").write_text("import sys\n\nsys.exit(3)\n")

    (run,) = _run_on_copy(tmp_path, add_broken_hook)

    assert run.result.returncode != 0, run.stdout
    assert run.failed_probes == {SESSION_START, "handler session-start hook-health-check.py"}
    assert "reports unhealthy hooks: broken-extra.py" in run.reason_for(SESSION_START)


def test_dispatcher_that_does_nothing_fails(tmp_path):
    def gut_dispatcher(copied: Path) -> None:
        (copied / "posttooluse-dispatcher.py").write_text("import sys\n\nsys.exit(0)\n")

    (run,) = _run_on_copy(tmp_path, gut_dispatcher)

    assert run.result.returncode != 0, run.stdout
    assert "no handler reacted" in run.reason_for(POST_BASH)
    assert "manifest posttooluse-dispatcher.py" in run.failed_probes


# --- The commit must be blocked for the right reason ----------------------------------------------


@pytest.mark.parametrize(
    ("block_reason", "expected_complaint"),
    [
        ("Ambiguous working directory for a commit/push/merge", "does not say"),
        (f"{COMMIT_GATE_MARKER}\n\nCOMMIT MESSAGE UNPARSEABLE", "another reason"),
    ],
    ids=["no-checklist-marker", "marker-plus-wrong-reason"],
)
def test_commit_blocked_for_another_reason_fails(tmp_path, block_reason, expected_complaint):
    def wrong_reason(copied: Path) -> None:
        (copied / "git-safety-guard.py").write_text(_block_commits_only(block_reason))

    (run,) = _run_on_copy(tmp_path, wrong_reason)

    assert run.result.returncode != 0, run.stdout
    assert run.failed_probes == {COMMIT_PROBE}
    assert expected_complaint in run.reason_for(COMMIT_PROBE)


# --- Compile pass ---------------------------------------------------------------------------


def test_fails_on_syntax_error(tmp_path):
    def break_syntax(copied: Path) -> None:
        (copied / "lint-warning-enforcer.py").write_text("def (\n")

    (run,) = _run_on_copy(tmp_path, break_syntax)

    assert run.result.returncode != 0, run.stdout
    compile_failures = [line for line in run.fail_lines if line.startswith("FAIL compile ")]
    assert len(compile_failures) == 1, run.stdout
    assert "lint-warning-enforcer.py" in compile_failures[0], run.stdout
    assert run.last_line.startswith(FAIL_PREFIX), run.stdout


def test_syntax_error_in_a_source_only_hook_fails_in_the_per_file_symlink_layout(tmp_path):
    home, deployed, source = _per_file_symlink_layout(tmp_path)
    # Only the session-start dispatcher runs this hook, and the probe skips it
    # there, so the compile pass is the one place the error can show.
    (source / "engram-session-start.py").write_text("def (\n")

    with _temp_dir_outside_the_repo() as tmpdir:
        run = ProbeRun(_run_probe(home, tmpdir), home, deployed, tmpdir)

    assert run.result.returncode != 0, run.stdout
    assert len(run.fail_lines) == 1, run.stdout
    assert run.fail_lines[0].startswith("FAIL compile engram-session-start.py (in "), run.stdout


# --- Checks on the probe's own inputs ------------------------------------------------------------


@pytest.mark.parametrize("event", ["", "not json"], ids=["empty", "not-json"])
def test_event_that_is_not_json_fails_instead_of_passing(tmp_path, event):
    _symlinked_repo_hooks(tmp_path)

    with _temp_dir_outside_the_repo() as tmpdir:
        result = _run_probe_functions(
            tmp_path, tmpdir,
            'probe_setup\nbenign_probe "pretooluse-dispatcher Edit" "pretooluse-dispatcher.py" "$2"\n'
            "finish\n",
            event,
        )

    assert result.returncode != 0, result.stdout + result.stderr
    assert f"FAIL {PRE_EDIT}: the probe built an event that is empty or not valid JSON" in (
        result.stdout.splitlines()
    ), result.stdout


def test_scratch_repo_that_resolves_elsewhere_stops_before_staging(tmp_path):
    # GIT_DIR is exported AFTER the scrub, so this reaches the check that
    # stands behind it: the commit probe must refuse to stage anything.
    _symlinked_repo_hooks(tmp_path / "home")
    other_repo = _other_repo(tmp_path / "other-repo")
    index_before = _index_state(other_repo)

    with _temp_dir_outside_the_repo() as tmpdir:
        result = _run_probe_functions(
            tmp_path / "home", tmpdir,
            'probe_setup\nexport GIT_DIR="$2"\ncommit_probe\nunset GIT_DIR\nfinish\n',
            str(other_repo / ".git"),
        )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "git resolves the scratch repo to another repository" in result.stdout
    assert _index_state(other_repo) == index_before


def test_helper_answer_reading_accepts_both_block_shapes(tmp_path):
    # The probe's judge, called through the real script, on the two shapes a
    # hook can block with and on an allow answer.
    _symlinked_repo_hooks(tmp_path)
    answers = {
        "legacy": json.dumps({"decision": "block", "reason": "x"}),
        "deny": json.dumps({"hookSpecificOutput": {"permissionDecision": "deny"}}),
        "allow": json.dumps({"hookSpecificOutput": {"permissionDecision": "allow"}}),
        "plain": "not a JSON answer",
    }
    verdicts = {}
    with _temp_dir_outside_the_repo() as tmpdir:
        for name, answer in answers.items():
            result = _run_probe_functions(
                tmp_path, tmpdir,
                'probe_setup\nprintf "%s" "$2" >"$STDOUT_FILE"\nhelper verdict "$STDOUT_FILE"\n',
                answer,
            )
            verdicts[name] = result.stdout.strip()

    assert verdicts == {"legacy": "block", "deny": "block", "allow": "pass", "plain": "pass"}
