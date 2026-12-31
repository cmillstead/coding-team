"""Tests for scripts/probe-live-hooks.sh.

The probe is the safety tool run after every edit to a live hook, so it has to
be shown answering BOTH ways: PASS on the hooks as they are, and FAIL (naming
the right probe) on each kind of damage. Every test runs the real script as a
subprocess with a temp HOME; the three failure tests damage a real COPY of the
hooks dir, never the repo's own hooks/.
"""

import os
import shutil
import subprocess
from pathlib import Path

HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
REPO_ROOT = HOOKS_DIR.parent
PROBE_SCRIPT = REPO_ROOT / "scripts" / "probe-live-hooks.sh"

PASS_LINE = "probe-live-hooks: PASS"
FAIL_PREFIX = "probe-live-hooks: FAIL ("

# Escape hatches that would turn a broken hook into a false PASS if the probe
# did not scrub them. Every run carries them, so each failure test also proves
# the scrub: with CT_PRETOOLUSE_DISPATCHER_DISABLE honoured, the dispatcher
# would exit 0 without ever starting the damaged guard.
AMBIENT_ESCAPE_HATCHES = {
    "GIT_SAFETY_ALLOW_COMPOUND": "1",
    "WRITE_GUARD_ALLOW_INSTRUCTION_EDIT": "1",
    "WRITE_GUARD_ALLOW_MIGRATION_EDIT": "1",
    "WRITE_GUARD_ALLOW_PHASE_SKIP": "1",
    "CT_PRETOOLUSE_DISPATCHER_DISABLE": "1",
    "CT_PRETOOLUSE_DISPATCHER_SKIP": "write-guard.py,git-safety-guard.py",
    "CT_POSTTOOLUSE_DISPATCHER_DISABLE": "1",
    "CT_POSTTOOLUSE_DISPATCHER_SKIP": "lint-warning-enforcer.py",
    "CT_SESSION_DISPATCHER_DISABLE": "1",
}


def _run_probe(home: Path) -> subprocess.CompletedProcess:
    """Run the probe script with HOME redirected to `home`."""
    env = {**os.environ, **AMBIENT_ESCAPE_HATCHES, "HOME": str(home)}
    return subprocess.run(
        ["bash", str(PROBE_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=300,
        env=env,
        cwd=str(home),
    )


def _copied_hooks(home: Path) -> Path:
    """Build <home>/.claude/hooks as a real copy of the repo hooks dir.

    Copies, not symlinks, so nothing a test writes can follow a link into the
    live hooks.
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


def _hook_paths() -> set[Path]:
    """Every path under the repo hooks dir, __pycache__ included."""
    return {path.relative_to(HOOKS_DIR) for path in HOOKS_DIR.rglob("*")}


def _last_line(stdout: str) -> str:
    lines = stdout.splitlines()
    return lines[-1] if lines else ""


def _fail_lines(stdout: str) -> list[str]:
    return [line for line in stdout.splitlines() if line.startswith("FAIL ")]


def test_passes_against_repo_hooks(tmp_path):
    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    (claude_dir / "hooks").symlink_to(HOOKS_DIR, target_is_directory=True)

    paths_before = _hook_paths()
    result = _run_probe(tmp_path)
    paths_after = _hook_paths()

    assert result.returncode == 0, result.stdout + result.stderr
    assert _last_line(result.stdout) == PASS_LINE, result.stdout
    assert _fail_lines(result.stdout) == [], result.stdout
    assert paths_after == paths_before, (
        "the probe changed the repo hooks dir: "
        f"added {sorted(map(str, paths_after - paths_before))}, "
        f"removed {sorted(map(str, paths_before - paths_after))}"
    )


def test_fails_when_a_guard_crashes(tmp_path):
    copied = _copied_hooks(tmp_path)
    (copied / "write-guard.py").write_text('raise RuntimeError("boom")\n')

    result = _run_probe(tmp_path)

    assert result.returncode != 0, result.stdout
    fail_lines = _fail_lines(result.stdout)
    assert len(fail_lines) == 1, result.stdout
    assert "pretooluse-dispatcher" in fail_lines[0], result.stdout
    assert "Edit" in fail_lines[0], result.stdout
    assert _last_line(result.stdout) == f"{FAIL_PREFIX}1)", result.stdout


def test_commit_probe_fails_when_guard_is_silent(tmp_path):
    copied = _copied_hooks(tmp_path)
    (copied / "git-safety-guard.py").write_text("# answers nothing\n")

    result = _run_probe(tmp_path)

    assert result.returncode != 0, result.stdout
    fail_lines = _fail_lines(result.stdout)
    assert len(fail_lines) == 1, result.stdout
    assert "pretooluse-dispatcher" in fail_lines[0], result.stdout
    assert "commit" in fail_lines[0], result.stdout
    assert _last_line(result.stdout) == f"{FAIL_PREFIX}1)", result.stdout


def test_fails_on_syntax_error(tmp_path):
    copied = _copied_hooks(tmp_path)
    (copied / "lint-warning-enforcer.py").write_text("def (\n")

    result = _run_probe(tmp_path)

    assert result.returncode != 0, result.stdout
    compile_failures = [
        line for line in _fail_lines(result.stdout) if line.startswith("FAIL compile ")
    ]
    assert len(compile_failures) == 1, result.stdout
    assert "lint-warning-enforcer.py" in compile_failures[0], result.stdout
    assert _last_line(result.stdout).startswith(FAIL_PREFIX), result.stdout
