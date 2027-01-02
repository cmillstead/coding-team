"""Tests for scripts/check-indexes.py.

Every test runs the real script, by subprocess, against a small repository
built in tmp_path. Each check is shown green on a good repository and red on
one that breaks exactly that check.
"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent  # tests/ -> hooks/ -> repo
SCRIPT = REPO_ROOT / "scripts" / "check-indexes.py"

GOOD_REPO = {
    "SKILL.md": (
        "Phase 1: read `phases/start.md`.\n"
        "For the index, read `phases/reference-files.md`.\n"
    ),
    "README.md": "The first phase is `phases/start.md`.\n",
    "phases/start.md": "Dispatch `agents/ct-worker.md`. Then read `phases/finish.md`.\n",
    "phases/finish.md": "Read `~/.claude/reference/rules-of-thumb.md`.\n",
    "phases/reference-files.md": (
        "| `skills/demo/SKILL.md` | demo |\n"
        "| `phases/start.md` | first |\n"
    ),
    "agents/ct-worker.md": (
        "Read `~/.claude/skills/coding-team/agents/reference/worker-detail.md`.\n"
    ),
    "agents/reference/worker-detail.md": "Detail.\n",
    "commands/demo.md": "Read `~/.claude/skills/coding-team/skills/demo/SKILL.md`.\n",
    "skills/demo/SKILL.md": "Demo skill.\n",
    "reference/rules-of-thumb.md": "Advice.\n",
    "rules/always.md": "A rule.\n",
    "config/style.md": "Style.\n",
}


def _make_repo(tmp_path, changes=None):
    """Write GOOD_REPO with `changes` on top; a value of None leaves that file out."""
    root = tmp_path / "repo"
    for rel, content in {**GOOD_REPO, **(changes or {})}.items():
        if content is None:
            continue
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


def _run(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True, text=True, timeout=30, cwd=cwd,
    )


def _reported(result):
    """The failure lines the script printed."""
    return [line.strip() for line in result.stdout.splitlines() if line.startswith("  - ")]


def _assert_only_failure(result, check, *parts):
    """The script failed, on exactly one thing, and the message names it."""
    lines = _reported(result)
    assert result.returncode == 1, result.stdout + result.stderr
    assert len(lines) == 1, lines
    for part in (f"[{check}]", *parts):
        assert part in lines[0]


class TestRoot:
    def test_good_repo_passes(self, tmp_path):
        result = _run(_make_repo(tmp_path))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "all checks passed" in result.stdout

    def test_root_defaults_to_the_scripts_own_repository(self, tmp_path):
        """From another directory and with no argument it checks this repository."""
        result = _run(cwd=tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr

    def test_root_without_a_repository_fails(self, tmp_path):
        result = _run(tmp_path)
        assert result.returncode == 1
        assert any("SKILL.md does not exist" in line for line in _reported(result))


class TestIndexes:
    def test_agent_no_phase_names(self, tmp_path):
        root = _make_repo(tmp_path, {"agents/ct-unused.md": "Nobody sends me.\n"})
        _assert_only_failure(_run(root), "check1", "agents/ct-unused.md")

    @pytest.mark.parametrize("path, check", [
        ("scripts/gone.py", "check2"),
        ("reference/gone.py", "check2"),
        ("skills/demo/gone.md", "check2"),
        ("reference/gone.md", "check6"),
    ])
    def test_index_cites_a_missing_file(self, tmp_path, path, check):
        """Whatever its kind, a missing file is reported once."""
        index = GOOD_REPO["phases/reference-files.md"] + f"| `{path}` | gone |\n"
        root = _make_repo(tmp_path, {"phases/reference-files.md": index})
        _assert_only_failure(_run(root), check, path)

    def test_skill_missing_from_the_index(self, tmp_path):
        root = _make_repo(tmp_path, {"skills/extra/SKILL.md": "Extra.\n"})
        _assert_only_failure(_run(root), "check4", "skills/extra/SKILL.md")


class TestPhaseReachability:
    def test_orphan_phase(self, tmp_path):
        root = _make_repo(tmp_path, {"phases/orphan.md": "Nobody reads me.\n"})
        _assert_only_failure(_run(root), "check5", "phases/orphan.md")

    def test_a_row_in_the_index_does_not_make_a_phase_reachable(self, tmp_path):
        """The index lists every phase, so counting it would let any orphan pass."""
        index = GOOD_REPO["phases/reference-files.md"] + "| `phases/orphan.md` | lost |\n"
        root = _make_repo(tmp_path, {
            "phases/reference-files.md": index,
            "phases/orphan.md": "Nobody reads me.\n",
        })
        _assert_only_failure(_run(root), "check5", "phases/orphan.md")

    def test_two_orphans_naming_each_other(self, tmp_path):
        root = _make_repo(tmp_path, {
            "phases/orphan-a.md": "Read `phases/orphan-b.md`.\n",
            "phases/orphan-b.md": "Read `phases/orphan-a.md`.\n",
        })
        result = _run(root)
        assert result.returncode == 1
        assert len(_reported(result)) == 2

    def test_phase_reached_through_another_phase(self, tmp_path):
        root = _make_repo(tmp_path, {
            "phases/finish.md": "Read `phases/last.md`.\n",
            "phases/last.md": "The end.\n",
        })
        assert _run(root).returncode == 0


class TestNamedPathsExist:
    @pytest.mark.parametrize("written, missing", [
        ("phases/gone.md", "phases/gone.md"),
        ("agents/ct-gone.md", "agents/ct-gone.md"),
        ("agents/reference/gone.md", "agents/reference/gone.md"),
        ("reference/gone.md", "reference/gone.md"),
        ("./phases/gone.md", "phases/gone.md"),
        ("~/.claude/agents/ct-gone.md", "agents/ct-gone.md"),
        ("~/.claude/reference/gone.md", "reference/gone.md"),
        ("$HOME/.claude/reference/gone.md", "reference/gone.md"),
        ("~/.claude/skills/coding-team/phases/gone.md", "phases/gone.md"),
        ("/Users/someone/.claude/skills/coding-team/phases/gone.md", "phases/gone.md"),
    ])
    def test_missing_path(self, tmp_path, written, missing):
        root = _make_repo(tmp_path, {"skills/demo/SKILL.md": f"Intro.\nRead `{written}` first.\n"})
        _assert_only_failure(_run(root), "check6", "skills/demo/SKILL.md:2", f"`{missing}`")

    @pytest.mark.parametrize("source", [
        "SKILL.md", "README.md", "phases/finish.md", "agents/ct-worker.md",
        "agents/reference/worker-detail.md", "commands/demo.md", "skills/demo/SKILL.md",
        "reference/rules-of-thumb.md", "rules/always.md", "config/style.md",
    ])
    def test_every_kind_of_instruction_file_is_read(self, tmp_path, source):
        root = _make_repo(tmp_path, {source: GOOD_REPO[source] + "See [it](reference/gone.md).\n"})
        _assert_only_failure(_run(root), "check6", source, "reference/gone.md")

    @pytest.mark.parametrize("written", [
        "phases/*.md",
        "agents/ct-*.md",
        "~/.claude/reference/<name>.md",
        "~/Documents/vault/agents/someone.md",
        "other-project/phases/theirs.md",
        "skills/demo/reference.md",
    ])
    def test_patterns_and_other_places_are_left_alone(self, tmp_path, written):
        root = _make_repo(tmp_path, {"skills/demo/SKILL.md": f"See `{written}`.\n"})
        result = _run(root)
        assert result.returncode == 0, result.stdout


class TestDeadNames:
    @pytest.mark.parametrize("name", [
        "/document-release", "/retro", "/freeze", "/unfreeze", "/design-review",
        "ct-builder.md", "Teammate(", "TeamCreate",
    ])
    def test_dead_name(self, tmp_path, name):
        root = _make_repo(tmp_path, {"skills/demo/SKILL.md": f"Use {name}.\n"})
        _assert_only_failure(_run(root), "check3", "skills/demo/SKILL.md:1", name)

    @pytest.mark.parametrize("text", [
        "/retrospective", "/ship", "docs/retro/notes", "docs/retros/", "/freeze-frame",
        "`src/freeze`", "lib/design-review.py", "TaskCreate",
    ])
    def test_names_that_only_look_dead(self, tmp_path, text):
        root = _make_repo(tmp_path, {"skills/demo/SKILL.md": f"Use {text} here.\n"})
        result = _run(root)
        assert result.returncode == 0, result.stdout

    @pytest.mark.parametrize("source", [
        "reference/rules-of-thumb.md", "rules/always.md", "config/style.md",
    ])
    def test_shared_directories_are_read(self, tmp_path, source):
        root = _make_repo(tmp_path, {source: "Afterwards run `/retro`.\n"})
        _assert_only_failure(_run(root), "check3", source, "/retro")

    def test_memory_is_not_read(self, tmp_path):
        """memory/ holds dated records, which name what existed at the time."""
        root = _make_repo(tmp_path, {"memory/old.md": "We ran `/retro` and `phases/gone.md`.\n"})
        assert _run(root).returncode == 0
