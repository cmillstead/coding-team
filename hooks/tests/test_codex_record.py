"""The documented check for a Codex record gives the right answer on real repos.

Without a plan, a session decides with one shell command whether an earlier
Codex review still covers the branch (the section "Without a plan" in
phases/post-execution-review.md). If that command is too strict, paperwork
repeats the review; if it is too loose, changed code passes on an old one.
These tests take the command out of the file and run it in temp repos.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
REVIEW_MD = REPO_ROOT / "phases" / "post-execution-review.md"
CALLERS = [
    REPO_ROOT / "SKILL.md",
    REPO_ROOT / "skills" / "release" / "SKILL.md",
    REPO_ROOT / "skills" / "second-opinion" / "SKILL.md",
    REPO_ROOT / "phases" / "completion.md",
]
TITLE = "Without a plan"

SECTION_RE = re.compile(rf"^## {TITLE}\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
FENCED_BASH_RE = re.compile(r"^```bash\n(.*?)^```", re.MULTILINE | re.DOTALL)

RECORDS = [
    "docs/plans/plan.md",
    "docs/retros/retro.md",
    "memory/decisions/decision.md",
    "docs/team-memory.md",
    "docs/team-memory-archive.md",
    "docs/handoff/handoff.md",
]
CODE = "def answer():\n    if True:\n        return 1\n    return 2\n"


def _documented_check(review_text: str) -> str:
    """The one bash block in the one section with the expected title."""
    sections = SECTION_RE.findall(review_text)
    assert len(sections) == 1, f"expected one section {TITLE!r}, found {len(sections)}"
    blocks = FENCED_BASH_RE.findall(sections[0])
    assert len(blocks) == 1, f"expected one bash block, found {len(blocks)}"
    return blocks[0]


class Repo:
    """A real git repo with one commit of code, on a branch `main`."""

    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "repo"
        self.root.mkdir()
        home = tmp_path / "home"
        home.mkdir()
        # Built from nothing, so no git setting of the machine or session leaks in.
        self.env = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit({"app.py": CODE})

    def _run(self, command: list[str], cwd: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            command, cwd=cwd, env=self.env, capture_output=True, text=True, timeout=30,
        )

    def git(self, *args: str) -> str:
        result = self._run(["git", *args], self.root)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def commit(self, files: dict[str, str]) -> str:
        """Write and commit the files; returns the full id of the commit."""
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "change")
        return self.git("rev-parse", "HEAD")

    def holds(self, commit: str, subfolder: str = ".") -> bool:
        """What the documented check says about a review of `commit`."""
        check = _documented_check(REVIEW_MD.read_text(encoding="utf-8"))
        assert "<commit>" in check
        command = check.replace("<commit>", commit)
        return self._run(["bash", "-c", command], self.root / subfolder).returncode == 0


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


def test_holds_when_nothing_changed(repo):
    assert repo.holds(repo.git("rev-parse", "HEAD"))


@pytest.mark.parametrize("record", RECORDS)
def test_holds_when_only_a_record_was_added(repo, record):
    reviewed = repo.commit({"src/new.py": CODE})
    repo.commit({record: "a record\n"})
    assert repo.holds(reviewed)
    assert repo.holds(reviewed, subfolder="src")


def test_holds_on_a_branch_that_has_only_records(repo):
    repo.git("checkout", "--quiet", "-b", "records")
    reviewed = repo.commit({RECORDS[0]: "a plan\n"})
    repo.commit({RECORDS[1]: "a retro\n"})
    assert repo.holds(reviewed)


@pytest.mark.parametrize("changed", [
    pytest.param(CODE.replace("return 1", "return 3"), id="other-value"),
    pytest.param(CODE.replace("    return 2", "        return 2"), id="only-indentation"),
])
def test_does_not_hold_when_code_changed(repo, changed):
    assert changed != CODE
    reviewed = repo.git("rev-parse", "HEAD")
    repo.commit({"app.py": changed})
    assert not repo.holds(reviewed)


def test_does_not_hold_when_code_changed_and_the_check_runs_in_a_subfolder(repo):
    reviewed = repo.commit({"src/new.py": CODE})
    repo.commit({"app.py": CODE + "\n"})
    assert not repo.holds(reviewed, subfolder="src")


@pytest.mark.parametrize("path", ["docs/guide.md", "src/docs/plans/plan.md"])
def test_does_not_hold_for_a_new_file_outside_the_record_places(repo, path):
    reviewed = repo.git("rev-parse", "HEAD")
    repo.commit({path: "text\n"})
    assert not repo.holds(reviewed)


def test_does_not_hold_for_the_same_content_on_another_line_of_history(repo):
    repo.git("checkout", "--quiet", "-b", "other")
    reviewed = repo.commit({"new.py": CODE})
    repo.git("checkout", "--quiet", "main")
    repo.commit({"extra.py": CODE})
    repo.git("rm", "--quiet", "extra.py")
    repo.commit({"new.py": CODE})
    assert repo.git("diff", reviewed, "HEAD") == ""
    assert not repo.holds(reviewed)


def test_does_not_hold_for_an_unknown_commit(repo):
    assert not repo.holds("0123456789" * 4)


def test_section_is_there_and_every_caller_names_it():
    _documented_check(REVIEW_MD.read_text(encoding="utf-8"))
    silent = [path for path in CALLERS if f'"{TITLE}"' not in path.read_text(encoding="utf-8")]
    assert silent == []


def test_renamed_section_is_noticed():
    text = REVIEW_MD.read_text(encoding="utf-8")
    renamed = text.replace(f"## {TITLE}\n", "## No plan\n")
    assert renamed != text
    with pytest.raises(AssertionError, match="found 0"):
        _documented_check(renamed)
