"""Tests for deploy.sh relative-symlink behaviour.

Verifies that deploy.sh creates relative symlinks into the repo rather than
copying files, that the deployment is idempotent, that _lib/ is linked as a
directory, and that no .gitignore is written.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent  # tests/ -> hooks/ -> repo root
DEPLOY_SH = REPO_ROOT / "scripts" / "deploy.sh"

# deploy.sh's registration check greps 5 sites for each deployed hook's basename:
# $CLAUDE_DIR/settings.json plus the 4 dispatcher sources (prompt-, session-start-,
# pretooluse-, posttooluse-dispatcher.py). Each dispatcher hardcodes the paths of
# the hooks it routes to, so every non-dispatcher hook's basename is found inside
# one of the 4 dispatcher sources. The dispatchers themselves are the real
# settings.json's top-level entry points, registered one per CC event — this
# fixture models that registration.
#
# CAVEAT (do not remove without fixing the underlying verifier — see follow-ups
# below): the check is a whole-file `grep -q`, not a structural settings.json
# parse. prompt-dispatcher.py currently passes the check NOT because anything
# genuinely registers it, but because its basename happens to appear inside
# session-start-dispatcher.py's docstring (a coincidental text match, not a
# real routing reference). It is still listed below and given a real
# UserPromptSubmit entry, for fidelity with the real settings.json — the
# fixture should reflect genuine registration even where the current verifier
# doesn't strictly require it.
#
# Known follow-ups (pre-existing deploy.sh verifier weaknesses; out of scope
# for the CI-hermeticity fix carried in this test file):
#   1. `grep -q "$hookname" <file>` is a whole-file substring match, not a
#      structural parse — a basename appearing in a comment/docstring counts
#      as "registered" (see the prompt-dispatcher.py caveat above). A correct
#      fix needs structural settings.json parsing plus an explicit
#      dispatcher-routing manifest.
#   2. When $CLAUDE_DIR/settings.json is absent, the block prints
#      "Verifying hook registration..." and then nothing else — neither
#      "All hooks registered." nor a warning. A missing settings.json is
#      silently indistinguishable from a fully-verified deploy.
DISPATCHER_EVENTS: dict[str, str] = {
    "prompt-dispatcher.py": "UserPromptSubmit",
    "session-start-dispatcher.py": "SessionStart",
    "pretooluse-dispatcher.py": "PreToolUse",
    "posttooluse-dispatcher.py": "PostToolUse",
}
SETTINGS_ONLY_HOOKS = list(DISPATCHER_EVENTS)


def seed_settings_json(claude_dir: Path, hook_names: list[str] = SETTINGS_ONLY_HOOKS) -> None:
    """Write a genuinely-shaped settings.json into claude_dir: a top-level
    "hooks" object keyed by real CC event names, each an array of
    {"matcher": ..., "hooks": [{"type": "command", "command": ...}]} entries —
    matching the structure of the real ~/.claude/settings.json. Command paths
    point at the DEPLOYED dispatcher under claude_dir/hooks/, where deploy.sh's
    symlink loop actually places it for this test's tmp CLAUDE_DIR."""
    hooks_block: dict[str, list[dict]] = {}
    for name in hook_names:
        event = DISPATCHER_EVENTS[name]
        command = f"python3 {claude_dir / 'hooks' / name}"
        hooks_block.setdefault(event, []).append(
            {"matcher": "", "hooks": [{"type": "command", "command": command}]}
        )
    settings_path = claude_dir / "settings.json"
    settings_path.write_text(json.dumps({"hooks": hooks_block}, indent=2))


STANDIN_REPO_NAME = "standin-repo"

# One row per prune loop in deploy.sh: the directory it prunes, and the name
# prefix and suffix its glob matches (hooks/*.py, agents/ct-*.md, rules/*.md).
PRUNE_LOOPS = [
    ("hooks", "", ".py"),
    ("agents", "ct-", ".md"),
    ("rules", "", ".md"),
]


def make_standin_repo(tmp_path: Path) -> Path:
    """Build a throwaway repo under tmp_path: a COPY of deploy.sh plus one
    source file per prune loop. deploy.sh takes its repo root from its own
    location, so running the copy lets a test put symlinked directories inside
    "the repo" without creating anything in the real hooks/, agents/ or rules/."""
    standin = tmp_path / STANDIN_REPO_NAME
    (standin / "scripts").mkdir(parents=True)
    shutil.copy2(DEPLOY_SH, standin / "scripts" / "deploy.sh")
    for subdir, prefix, suffix in PRUNE_LOOPS:
        (standin / subdir).mkdir()
        (standin / subdir / f"{prefix}kept{suffix}").write_text("stand-in source\n")
    return standin


def run_deploy(
    claude_dir: Path, *, dry_run: bool = False, deploy_sh: Path = DEPLOY_SH
) -> subprocess.CompletedProcess:
    """Run deploy.sh (the real one, or a stand-in repo's copy) with a temp
    CLAUDE_DIR override."""
    cmd = ["bash", str(deploy_sh)]
    if dry_run:
        cmd.append("--dry-run")
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=30,
        env={
            "CLAUDE_DIR": str(claude_dir),
            "HOME": str(Path.home()),
            "PATH": "/usr/bin:/bin:/usr/local/bin:/usr/local/bin",
        },
    )


class TestDeploySymlinks:
    def test_deployed_hook_is_symlink_to_repo_source(self, tmp_path: Path):
        """After deploy, a hook in $CLAUDE_DIR/hooks/ is a symlink whose
        resolved target is the real source file under REPO_ROOT."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        link = claude_dir / "hooks" / "git-safety-guard.py"
        assert link.exists(), f"deployed hook not found: {link}"
        assert os.path.islink(link), f"{link} must be a symlink, not a copy"

        # Resolved target must be the canonical source
        expected_src = REPO_ROOT / "hooks" / "git-safety-guard.py"
        assert link.resolve() == expected_src.resolve(), (
            f"symlink resolves to {link.resolve()}, expected {expected_src.resolve()}"
        )

    def test_symlink_target_is_relative(self, tmp_path: Path):
        """The symlink target (os.readlink) must be a relative path, not absolute."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        link = claude_dir / "hooks" / "git-safety-guard.py"
        assert os.path.islink(link), f"{link} is not a symlink"

        target = os.readlink(link)
        assert not target.startswith("/"), (
            f"symlink target must be relative, got: {target!r}"
        )

    def test_lib_dir_reachable_through_symlink(self, tmp_path: Path):
        """$CLAUDE_DIR/hooks/_lib resolves (as a symlink or dir) and
        _lib/git.py is reachable through it."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        lib_link = claude_dir / "hooks" / "_lib"
        # Must exist (as symlink or through symlink to a directory)
        assert lib_link.exists() or os.path.islink(lib_link), (
            f"_lib not found at {lib_link}"
        )
        assert os.path.islink(lib_link), f"_lib must be a symlink, got: {lib_link}"

        git_py = lib_link / "git.py"
        assert git_py.exists(), f"_lib/git.py not reachable through {lib_link}"

    def test_deploy_is_idempotent(self, tmp_path: Path):
        """Running deploy.sh twice leaves valid symlinks to the same targets —
        no nested or broken links."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        link = claude_dir / "hooks" / "git-safety-guard.py"
        assert os.path.islink(link), f"{link} is not a symlink after second deploy"

        # Must still resolve to the correct source
        expected_src = REPO_ROOT / "hooks" / "git-safety-guard.py"
        assert link.resolve() == expected_src.resolve(), (
            f"after second deploy, symlink resolves to {link.resolve()}"
        )

        # Relative target must still be a single hop (no nesting like ../../../../...)
        target = os.readlink(link)
        assert not target.startswith("/"), "target must remain relative after re-deploy"

        # _lib must also still be a valid symlink
        lib_link = claude_dir / "hooks" / "_lib"
        assert os.path.islink(lib_link), "_lib must remain a symlink after re-deploy"
        assert (lib_link / "git.py").exists(), "_lib/git.py must still be reachable"

    def test_no_gitignore_created(self, tmp_path: Path):
        """deploy.sh must NOT create or modify any .gitignore in CLAUDE_DIR."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        gitignore = claude_dir / ".gitignore"
        assert not gitignore.exists(), (
            "deploy.sh must not create .gitignore — gitignore-management was removed"
        )

    def test_no_gitignore_modified(self, tmp_path: Path):
        """If a .gitignore already exists, deploy.sh must not modify it."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        gitignore = claude_dir / ".gitignore"
        original_content = "# My existing rules\n*.swp\n"
        gitignore.write_text(original_content)

        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        assert gitignore.read_text() == original_content, (
            "deploy.sh must not modify an existing .gitignore"
        )

    def test_readme_not_deployed_to_rules(self, tmp_path: Path):
        """deploy.sh must NOT create a symlink for rules/README.md.

        README.md is deploy meta-documentation, not a behavioral rule.
        It must never appear in the deployed CLAUDE_DIR/rules/ directory.
        """
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        # Dry-run: README.md must not appear in dry-run output
        result = run_deploy(claude_dir, dry_run=True)
        assert result.returncode == 0, f"dry-run deploy.sh failed:\n{result.stderr}"
        assert "rules/README.md" not in result.stdout, (
            f"dry-run must not mention rules/README.md, got:\n{result.stdout}"
        )

        # Real run: README.md must not be created
        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"
        assert not (claude_dir / "rules" / "README.md").exists(), (
            "deploy.sh must not create ~/.claude/rules/README.md"
        )

    def test_prune_removes_orphaned_agent_symlink(self, tmp_path: Path):
        """A ct-*.md symlink whose repo source was deleted (simulating a
        removed agent) is pruned on the next deploy, while symlinks for
        agents still present in the repo are left alone."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        current_agent = claude_dir / "agents" / "ct-implementer.md"
        assert current_agent.exists(), "expected ct-implementer.md to be deployed"

        # Simulate a deleted agent: a dangling symlink whose repo source
        # no longer exists.
        stale = claude_dir / "agents" / "ct-DELETED.md"
        stale.symlink_to(REPO_ROOT / "agents" / "ct-DELETED.md")
        assert os.path.islink(stale), "setup: stale symlink must exist before re-deploy"

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        assert not stale.exists() and not stale.is_symlink(), (
            "stale ct-DELETED.md symlink must be pruned"
        )
        assert "pruned:" in result2.stdout, (
            f"deploy stdout must report the prune, got:\n{result2.stdout}"
        )
        assert current_agent.exists() and os.path.islink(current_agent), (
            "prune must not remove a symlink whose repo source still exists"
        )

    def test_prune_dry_run_reports_without_removing(self, tmp_path: Path):
        """--dry-run reports an orphaned agent symlink without removing it."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        stale = claude_dir / "agents" / "ct-DELETED.md"
        stale.symlink_to(REPO_ROOT / "agents" / "ct-DELETED.md")

        result2 = run_deploy(claude_dir, dry_run=True)
        assert result2.returncode == 0, f"dry-run deploy failed:\n{result2.stderr}"

        assert "[dry-run] rm" in result2.stdout, (
            f"dry-run stdout must report the pending prune, got:\n{result2.stdout}"
        )
        assert stale.is_symlink(), "--dry-run must not remove the stale symlink"

    def test_prune_leaves_real_file_untouched(self, tmp_path: Path):
        """A real (non-symlink) ct-*.md file in CLAUDE_DIR with no repo
        source must never be pruned — the prune loop only ever acts on
        symlinks, per its `[[ -L "$f" ]]` guard."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        real_file = claude_dir / "agents" / "ct-REAL.md"
        original_content = "# hand-authored agent note, not a repo symlink\n"
        real_file.write_text(original_content)

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        assert real_file.exists() and not os.path.islink(real_file), (
            "ct-REAL.md must remain a real file, not be removed or replaced"
        )
        assert real_file.read_text() == original_content, (
            "prune must not alter the content of a real file"
        )

    def test_prune_leaves_foreign_symlink_untouched(self, tmp_path: Path):
        """A ct-*.md symlink pointing OUTSIDE this repo's agents/ dir (e.g.
        hand-placed by a user or another tool) must never be pruned, even
        though no `agents/ct-FOREIGN.md` exists in the repo — the prune
        loop only removes symlinks that resolve INTO REPO_ROOT/agents/."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        foreign_target = tmp_path / "foreign-source.md"

        foreign = claude_dir / "agents" / "ct-FOREIGN.md"
        foreign.symlink_to(foreign_target)
        assert os.path.islink(foreign), "setup: foreign symlink must exist before re-deploy"

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        assert foreign.is_symlink() and foreign.resolve() == foreign_target.resolve(), (
            "foreign ct-FOREIGN.md symlink (pointing outside REPO_ROOT/agents) "
            "must never be pruned"
        )
        assert "ct-FOREIGN.md" not in result2.stdout, (
            f"deploy stdout must not mention pruning the foreign symlink, got:\n{result2.stdout}"
        )

    def test_reference_dir_deployed_as_relative_symlink(self, tmp_path: Path):
        """Every *.md in REPO_ROOT/reference/ is deployed to
        claude_dir/reference/<name> as a relative symlink."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result = run_deploy(claude_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        source_names = [p.name for p in (REPO_ROOT / "reference").glob("*.md")]
        for name in source_names:
            link = claude_dir / "reference" / name
            assert link.exists(), f"deployed reference file not found: {link}"
            assert link.is_symlink(), f"{link} must be a symlink, not a copy"

            target = os.readlink(link)
            assert not target.startswith("/"), (
                f"symlink target must be relative, got: {target!r}"
            )

            expected_src = REPO_ROOT / "reference" / name
            assert link.resolve() == expected_src.resolve(), (
                f"symlink resolves to {link.resolve()}, expected {expected_src.resolve()}"
            )

    def test_prune_removes_orphaned_rule_symlink(self, tmp_path: Path):
        """A rules/*.md symlink whose repo source was deleted or moved is
        pruned on the next deploy. A foreign symlink pointing outside the
        repo's rules/ dir is never touched."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        rules_dir = claude_dir / "rules"
        current_rules = [link for link in rules_dir.glob("*.md") if link.is_symlink()]
        assert current_rules, "expected at least one rule to be deployed as a symlink"

        # Simulate a deleted or moved rule: a dangling symlink whose repo
        # source does not exist. Nothing is written inside the repo.
        missing_source = REPO_ROOT / "rules" / "prune-test-missing-rule.md"
        assert not missing_source.exists(), "setup: the rule source must not exist"
        stale = rules_dir / missing_source.name
        stale.symlink_to(missing_source)
        assert stale.is_symlink(), "setup: stale symlink must exist before re-deploy"

        # Foreign symlink pointing outside the repo's rules/ dir must never
        # be pruned, even though its "source" does not exist either.
        foreign_target = tmp_path / "foreign-rule-source.md"
        foreign = rules_dir / "foreign-rule.md"
        foreign.symlink_to(foreign_target)

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        assert not stale.exists() and not stale.is_symlink(), (
            "orphaned rule symlink must be pruned when its source is gone"
        )
        assert f"pruned: {stale}" in result2.stdout.splitlines(), (
            f"deploy stdout must report the prune, got:\n{result2.stdout}"
        )
        assert foreign.is_symlink() and os.readlink(foreign) == str(foreign_target), (
            "foreign rules/*.md symlink (pointing outside REPO_ROOT/rules) "
            "must never be pruned"
        )
        assert "foreign-rule.md" not in result2.stdout, (
            f"deploy stdout must not mention pruning the foreign symlink, got:\n{result2.stdout}"
        )
        for link in current_rules:
            assert link.is_symlink() and link.exists(), (
                f"prune must not remove {link.name}, whose repo source still exists"
            )

    def test_prune_leaves_real_rule_file_untouched(self, tmp_path: Path):
        """A real (non-symlink) *.md file in CLAUDE_DIR/rules with no repo
        source must never be pruned — the prune loop only ever acts on
        symlinks, per its `[[ -L "$f" ]]` guard."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        real_file = claude_dir / "rules" / "hand-authored-rule.md"
        original_content = "# hand-authored rule note, not a repo symlink\n"
        real_file.write_text(original_content)

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        assert real_file.exists() and not os.path.islink(real_file), (
            "hand-authored-rule.md must remain a real file, not be removed or replaced"
        )
        assert real_file.read_text() == original_content, (
            "prune must not alter the content of a real file"
        )

    def test_prunes_dangling_hook_symlink_it_created(self, tmp_path: Path):
        """A hook symlink that points into REPO_ROOT/hooks at a file that is gone
        (a deleted hook) is pruned on the next deploy, for *.py and *.sh, and a
        name with a space in it is handled. Links to hooks that still exist stay."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        hooks_dir = claude_dir / "hooks"
        current_hook = hooks_dir / "git-safety-guard.py"
        assert current_hook.is_symlink(), "expected git-safety-guard.py to be deployed"

        # The same relative form deploy.sh itself writes.
        relative_repo_hooks = os.path.relpath(REPO_ROOT / "hooks", hooks_dir)
        stale_names = ["gone.py", "gone.sh", "gone with space.py"]
        for name in stale_names:
            assert not (REPO_ROOT / "hooks" / name).exists(), f"setup: {name} must not exist"
            (hooks_dir / name).symlink_to(Path(relative_repo_hooks) / name)
            assert (hooks_dir / name).is_symlink(), "setup: stale symlink must exist"

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        for name in stale_names:
            assert not (hooks_dir / name).is_symlink(), f"stale {name} symlink must be pruned"
            assert f"pruned: {hooks_dir / name}" in result2.stdout.splitlines(), result2.stdout
        assert current_hook.is_symlink() and current_hook.exists(), (
            "prune must not remove a symlink whose repo source still exists"
        )
        assert (hooks_dir / "_lib").is_symlink(), "prune must not remove the _lib link"

    def test_does_not_prune_foreign_or_real_hook_files(self, tmp_path: Path):
        """A real file and a dangling symlink that points outside REPO_ROOT/hooks
        both survive a deploy; --dry-run reports a prunable link and removes nothing."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result1 = run_deploy(claude_dir)
        assert result1.returncode == 0, f"first deploy failed:\n{result1.stderr}"

        hooks_dir = claude_dir / "hooks"
        real_file = hooks_dir / "mine.py"
        original_content = "# hand-authored hook, not a repo symlink\n"
        real_file.write_text(original_content)

        foreign_target = tmp_path / "elsewhere" / "foreign.py"
        foreign = hooks_dir / "foreign.py"
        foreign.symlink_to(foreign_target)

        # Dangling, and its path merely STARTS like the repo hooks dir: a prefix
        # test without the trailing slash would take it for one of ours.
        sibling_target = REPO_ROOT / "hooks-elsewhere" / "sibling.py"
        assert not sibling_target.exists(), "setup: sibling target must not exist"
        sibling = hooks_dir / "sibling.py"
        sibling.symlink_to(sibling_target)

        stale = hooks_dir / "gone.py"
        stale.symlink_to(REPO_ROOT / "hooks" / "gone.py")

        # Dangling and pointing into REPO_ROOT/hooks, but not a *.py or *.sh
        # name: the prune only ever looks at the two suffixes deploy.sh links.
        other_suffix_target = REPO_ROOT / "hooks" / "gone.txt"
        assert not other_suffix_target.exists(), "setup: gone.txt must not exist"
        other_suffix = hooks_dir / "gone.txt"
        other_suffix.symlink_to(other_suffix_target)

        dry = run_deploy(claude_dir, dry_run=True)
        assert dry.returncode == 0, f"dry-run deploy failed:\n{dry.stderr}"
        assert f"[dry-run] rm {stale}" in dry.stdout.splitlines(), dry.stdout
        assert stale.is_symlink(), "--dry-run must not remove the stale symlink"
        assert foreign.is_symlink() and sibling.is_symlink() and real_file.exists()

        result2 = run_deploy(claude_dir)
        assert result2.returncode == 0, f"second deploy failed:\n{result2.stderr}"

        assert not stale.is_symlink(), "the stale link is the one thing that goes"
        assert real_file.exists() and not real_file.is_symlink(), "mine.py must stay a real file"
        assert real_file.read_text() == original_content, "prune must not alter a real file"
        assert foreign.is_symlink() and os.readlink(foreign) == str(foreign_target), (
            "a dangling symlink pointing outside the repo must never be pruned"
        )
        assert sibling.is_symlink() and os.readlink(sibling) == str(sibling_target), (
            "a dangling symlink into a sibling of REPO_ROOT/hooks must never be pruned"
        )
        assert other_suffix.is_symlink() and os.readlink(other_suffix) == str(other_suffix_target), (
            "a dangling symlink that is not *.py or *.sh must never be pruned"
        )
        for name in ("mine.py", "foreign.py", "sibling.py", "gone.txt"):
            assert f"pruned: {hooks_dir / name}" not in result2.stdout, result2.stdout
            assert f"rm {hooks_dir / name}" not in dry.stdout, dry.stdout

    @pytest.mark.parametrize(("subdir", "prefix", "suffix"), PRUNE_LOOPS)
    def test_live_link_through_a_repo_dir_symlink_is_not_pruned(
        self, tmp_path: Path, subdir: str, prefix: str, suffix: str
    ):
        """A link whose target passes through a symlinked directory inside the
        repo dir (`<repo>/<subdir>/linkdir/../<name>`) and RESOLVES is never
        pruned, although the same path with `linkdir/..` cancelled out as text
        names a file that is not there. A plain dangling link beside it goes."""
        standin = make_standin_repo(tmp_path)
        claude_dir = tmp_path / "claude_dir"
        deployed_dir = claude_dir / subdir
        deployed_dir.mkdir(parents=True)

        # linkdir -> outside/upper/lower, so `linkdir/..` is really outside/upper.
        linkdir_destination = tmp_path / "outside" / "upper" / "lower"
        linkdir_destination.mkdir(parents=True)
        (standin / subdir / "linkdir").symlink_to(linkdir_destination)
        target_name = f"{prefix}target{suffix}"
        (linkdir_destination.parent / target_name).write_text("live target\n")
        assert not (standin / subdir / target_name).exists(), (
            "setup: the textually normalised path must name a missing file"
        )

        live = deployed_dir / f"{prefix}viadir{suffix}"
        live.symlink_to(standin / subdir / "linkdir" / ".." / target_name)
        assert live.exists(), "setup: the link through linkdir must resolve"

        stale = deployed_dir / f"{prefix}gone{suffix}"
        stale.symlink_to(standin / subdir / stale.name)

        result = run_deploy(claude_dir, deploy_sh=standin / "scripts" / "deploy.sh")
        assert result.returncode == 0, f"deploy failed:\n{result.stderr}"

        assert live.is_symlink() and live.exists(), (
            f"a link that resolves must never be pruned:\n{result.stdout}"
        )
        assert f"pruned: {live}" not in result.stdout.splitlines(), result.stdout
        assert not stale.is_symlink(), "the plain dangling link must still be pruned"
        assert f"pruned: {stale}" in result.stdout.splitlines(), result.stdout

    @pytest.mark.parametrize(("subdir", "prefix", "suffix"), PRUNE_LOOPS)
    def test_live_relative_link_in_a_symlinked_deploy_dir_is_not_pruned(
        self, tmp_path: Path, subdir: str, prefix: str, suffix: str
    ):
        """When $CLAUDE_DIR/<subdir> is itself a symlink to a directory at
        another depth, a relative link inside it that RESOLVES is never pruned,
        although the same link read as text from $CLAUDE_DIR/<subdir> names a
        missing file in the repo. A plain dangling link beside it goes."""
        standin = make_standin_repo(tmp_path)
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        # The real directory sits one level deeper than claude_dir/<subdir>.
        physical_dir = tmp_path / "deep" / "deeper" / subdir
        physical_dir.mkdir(parents=True)
        deployed_dir = claude_dir / subdir
        deployed_dir.symlink_to(physical_dir)

        # From physical_dir, ../.. is tmp_path/deep, where the target exists.
        # From claude_dir/<subdir> as text, ../.. is tmp_path, where the same
        # tail lands inside the stand-in repo on a file that is not there.
        target_name = f"{prefix}target{suffix}"
        relative_target = Path("..") / ".." / STANDIN_REPO_NAME / subdir / target_name
        real_target = tmp_path / "deep" / STANDIN_REPO_NAME / subdir / target_name
        real_target.parent.mkdir(parents=True)
        real_target.write_text("live target\n")
        assert not (standin / subdir / target_name).exists(), (
            "setup: the textually normalised path must name a missing file"
        )

        live = deployed_dir / f"{prefix}relative{suffix}"
        live.symlink_to(relative_target)
        assert live.exists(), "setup: the relative link must resolve"

        stale = deployed_dir / f"{prefix}gone{suffix}"
        stale.symlink_to(standin / subdir / stale.name)

        result = run_deploy(claude_dir, deploy_sh=standin / "scripts" / "deploy.sh")
        assert result.returncode == 0, f"deploy failed:\n{result.stderr}"

        assert live.is_symlink() and live.exists(), (
            f"a link that resolves must never be pruned:\n{result.stdout}"
        )
        assert f"pruned: {live}" not in result.stdout.splitlines(), result.stdout
        assert not stale.is_symlink(), "the plain dangling link must still be pruned"
        assert f"pruned: {stale}" in result.stdout.splitlines(), result.stdout

    def test_claude_dir_given_through_a_symlink_gets_links_that_resolve(self, tmp_path: Path):
        """CLAUDE_DIR spelled through a symlink (as /tmp is on macOS) still ends
        up with working links: every symlink deploy.sh creates under it resolves.
        The physical directory sits at another depth than the spelling, so a
        relative target computed from the spelling would dangle."""
        physical_dir = tmp_path / "real" / "deep" / "claude_dir"
        physical_dir.mkdir(parents=True)
        spelled_dir = tmp_path / "via"
        spelled_dir.symlink_to(physical_dir)

        result = run_deploy(spelled_dir)
        assert result.returncode == 0, f"deploy.sh failed:\n{result.stderr}"

        created_links = [
            Path(parent) / name
            for parent, dir_names, file_names in os.walk(physical_dir)
            for name in dir_names + file_names
            if (Path(parent) / name).is_symlink()
        ]
        assert created_links, "setup: deploy must have created symlinks"
        dangling = sorted(str(link) for link in created_links if not link.exists())
        assert not dangling, (
            f"{len(dangling)} of {len(created_links)} created links dangle:\n" + "\n".join(dangling)
        )

    def test_dry_run_creates_no_files(self, tmp_path: Path):
        """--dry-run must not create any symlinks or files in CLAUDE_DIR."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()

        result = run_deploy(claude_dir, dry_run=True)
        assert result.returncode == 0, f"dry-run failed:\n{result.stderr}"

        # Nothing should have been created
        created = list(claude_dir.rglob("*"))
        assert not created, (
            f"--dry-run must not create any files, found: {[str(p) for p in created]}"
        )

        # Dry-run output must mention the symlink action
        assert "dry-run" in result.stdout.lower(), (
            "dry-run stdout must indicate no-op mode"
        )


class TestDeployRegistrationCheck:
    """deploy.sh's registration check greps all 5 sites, so every deployed hook
    is recognized: 'All hooks registered.' prints and no hook warns."""

    def test_all_hooks_registered_no_warnings(self, tmp_path: Path):
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()
        seed_settings_json(claude_dir)
        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        assert "All hooks registered." in result.stdout, result.stdout
        assert "deployed but not registered" not in result.stdout, result.stdout

    def test_unregistered_hook_warns_and_withholds_success_line(self, tmp_path: Path):
        """Omitting one settings-only hook from settings.json must surface its
        specific WARNING and must NOT print 'All hooks registered.' — proves the
        check is a real verification, not an unconditional success message."""
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()
        incomplete = [h for h in SETTINGS_ONLY_HOOKS if h != "posttooluse-dispatcher.py"]
        seed_settings_json(claude_dir, incomplete)
        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        assert (
            "posttooluse-dispatcher.py deployed but not registered" in result.stdout
        ), result.stdout
        assert "All hooks registered." not in result.stdout, result.stdout

    def test_hook_name_starting_with_a_dash_is_matched_as_plain_text(self, tmp_path: Path):
        """A deployed entry named `-dash.py` is looked up as a literal string,
        not handed to grep as an option: grep prints no error, and the name's
        presence in settings.json counts as registration."""
        claude_dir = tmp_path / "claude_dir"
        (claude_dir / "hooks").mkdir(parents=True)
        dash_hook = claude_dir / "hooks" / "-dash.py"
        dash_hook.write_text("# hand-placed hook whose name starts with a dash\n")

        seed_settings_json(claude_dir)
        settings_path = claude_dir / "settings.json"
        settings = json.loads(settings_path.read_text())
        settings["hooks"]["PreToolUse"].append(
            {"matcher": "", "hooks": [{"type": "command", "command": f"python3 {dash_hook}"}]}
        )
        settings_path.write_text(json.dumps(settings, indent=2))

        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        grep_errors = [line for line in result.stderr.splitlines() if line.startswith("grep:")]
        assert not grep_errors, f"grep must not read a hook name as an option:\n{result.stderr}"
        assert "-dash.py deployed but not registered" not in result.stdout, result.stdout
        assert "All hooks registered." in result.stdout, result.stdout


class TestPaulReviewGateSymlinks:
    def test_review_guard_symlinked(self, tmp_path: Path):
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()
        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        link = claude_dir / "hooks" / "paul-apply-review-guard.py"
        assert os.path.islink(link), f"{link} must be a symlink"
        expected = REPO_ROOT / "hooks" / "paul-apply-review-guard.py"
        assert link.resolve() == expected.resolve()

    def test_agent_guard_symlinked(self, tmp_path: Path):
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()
        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        link = claude_dir / "hooks" / "paul-apply-agent-guard.py"
        assert os.path.islink(link), f"{link} must be a symlink"
        expected = REPO_ROOT / "hooks" / "paul-apply-agent-guard.py"
        assert link.resolve() == expected.resolve()

    def test_paul_review_lib_reachable(self, tmp_path: Path):
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()
        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        lib = claude_dir / "hooks" / "_lib"
        assert (lib / "paul_review.py").exists()
        assert (lib / "paul_review_record.py").exists()
        assert (lib / "paul_review_check.py").exists()

    def test_no_unregistered_warning_for_paul_hooks(self, tmp_path: Path):
        claude_dir = tmp_path / "claude_dir"
        claude_dir.mkdir()
        seed_settings_json(claude_dir)
        result = run_deploy(claude_dir)
        assert result.returncode == 0, result.stderr
        assert "paul-apply-review-guard.py deployed but not registered" not in result.stdout
        assert "paul-apply-agent-guard.py deployed but not registered" not in result.stdout
        assert "All hooks registered." in result.stdout, result.stdout
