"""The PAUL recorder command in the /second-opinion instructions really works.

`/paul:apply` is blocked until hooks/_lib/paul_review_record.py has recorded a
Codex PASS next to the plan. The only thing that runs the recorder is an agent
following skills/second-opinion/reference.md, so a broken or missing command
there blocks every plan. These tests take the command out of that file, run it
on a temp plan, and ask the real guard whether it accepts the plan.

The command and the guard run from a copy of the hooks under a temp HOME.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SECOND_OPINION = REPO_ROOT / "skills" / "second-opinion"
REFERENCE_MD = SECOND_OPINION / "reference.md"
SKILL_MD = SECOND_OPINION / "SKILL.md"

RECORDER = "paul_review_record.py"
INSTALLED_REPO = "~/.claude/skills/coding-team/"

FENCED_BASH_RE = re.compile(r"^```bash\n(.*?)^```", re.MULTILINE | re.DOTALL)
HEADING_RE = re.compile(r"^#+ (.+)$", re.MULTILINE)
PLACEHOLDER_RE = re.compile(r"<[^<>]+>")


def _recorder_block(reference_text: str) -> re.Match:
    """The one fenced bash block of the reference text that runs the recorder."""
    blocks = [m for m in FENCED_BASH_RE.finditer(reference_text) if RECORDER in m[1]]
    assert len(blocks) == 1, f"expected one bash block that runs {RECORDER}, found {len(blocks)}"
    return blocks[0]


def _recorder_args(reference_text: str, plan: Path) -> list[str]:
    """The documented command as arguments, with every `<placeholder>` filled in.

    It is split, not handed to a shell, so nothing but the recorder can run.
    """
    values = {"--plan": str(plan), "--rounds": "2", "--session": "s1", "--detail": "no findings"}
    commands = _recorder_block(reference_text)[1].replace("\\\n", " ").splitlines()
    assert len(commands) == 1, f"a shell would run this as {len(commands)} commands: {commands}"
    interpreter, script, *args = shlex.split(commands[0])
    assert interpreter == "python3"
    assert script == f"{INSTALLED_REPO}hooks/_lib/{RECORDER}"
    filled = [
        values[args[i - 1]] if PLACEHOLDER_RE.fullmatch(arg) else arg
        for i, arg in enumerate(args)
    ]
    return [script, *filled]


class PaulSandbox:
    """A temp HOME with a copy of the hooks, and one unreviewed plan."""

    def __init__(self, tmp_path: Path):
        self.home = tmp_path / "home"
        self.installed_repo = self.home / INSTALLED_REPO.removeprefix("~/")
        shutil.copytree(
            REPO_ROOT / "hooks",
            self.installed_repo / "hooks",
            ignore=shutil.ignore_patterns("tests", "__pycache__", ".*"),
        )
        self.plan = tmp_path / "project" / ".paul" / "phases" / "01" / "01-01-PLAN.md"
        self.plan.parent.mkdir(parents=True)
        self.plan.write_text("# Plan\n")
        # Built from nothing, so PAUL_APPLY_GATE_DISABLE cannot leak in.
        self.env = {
            "HOME": str(self.home),
            "TMPDIR": str(tmp_path),
            "PATH": os.environ["PATH"],
        }

    def _python(self, args: list[str], stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, *args], input=stdin, env=self.env, cwd=self.plan.parent,
            capture_output=True, text=True, timeout=30,
        )

    def record(self, reference_text: str) -> None:
        """Run the recorder command that `reference_text` documents."""
        script, *args = _recorder_args(reference_text, self.plan)
        script = script.replace(INSTALLED_REPO, f"{self.installed_repo}/")
        result = self._python([script, *args])
        assert result.returncode == 0, result.stderr

    def block_reason(self) -> str | None:
        """What the guard says to `/paul:apply <plan>`; None means it lets it through."""
        guard = self.installed_repo / "hooks" / "paul-apply-review-guard.py"
        result = self._python([str(guard)], json.dumps({"prompt": f"/paul:apply {self.plan}"}))
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["reason"] if result.stdout.strip() else None


@pytest.fixture
def sandbox(tmp_path):
    return PaulSandbox(tmp_path)


@pytest.fixture
def reference_text():
    return REFERENCE_MD.read_text(encoding="utf-8")


def test_documented_command_makes_the_guard_accept_the_plan(sandbox, reference_text):
    assert "Status: MISSING" in sandbox.block_reason()
    sandbox.record(reference_text)
    assert sandbox.block_reason() is None


def test_plan_edited_after_the_recording_is_blocked_again(sandbox, reference_text):
    sandbox.record(reference_text)
    sandbox.plan.write_text("# Plan\n\nOne more step.\n")
    assert "Status: STALE" in sandbox.block_reason()


def test_command_that_names_another_reviewer_is_not_accepted(sandbox, reference_text):
    changed = reference_text.replace("--reviewer codex", "--reviewer claude")
    assert changed != reference_text
    sandbox.record(changed)
    assert "Status: WRONG_REVIEWER" in sandbox.block_reason()


def test_reference_without_the_command_is_noticed(reference_text, tmp_path):
    changed = reference_text.replace(RECORDER, "something_else.py")
    with pytest.raises(AssertionError, match="found 0"):
        _recorder_args(changed, tmp_path / "x-PLAN.md")


def test_skill_points_at_the_section_that_holds_the_command(reference_text):
    """SKILL.md is what an agent loads; the command is in the reference file."""
    block = _recorder_block(reference_text)
    section = HEADING_RE.findall(reference_text[:block.start()])[-1]
    assert section in SKILL_MD.read_text(encoding="utf-8")
