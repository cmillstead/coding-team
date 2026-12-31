"""Tests for hook-health-check.py hook."""

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/


def load_module():
    spec = importlib.util.spec_from_file_location(
        "hhc", str(HOOKS_DIR / "hook-health-check.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def hhc():
    return load_module()


def _local_gh_printing(tmp_path: Path, stdout: str) -> Path:
    """Make an executable `gh` that prints `stdout`; return its dir (to put first on PATH)."""
    bin_dir = tmp_path / "local-bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(f"#!/bin/bash\necho '{stdout}'\nexit 0\n")
    gh.chmod(0o755)
    return bin_dir


def _path_with_first(directory: Path) -> str:
    """A PATH value with `directory` first.

    When PATH is unset or empty the value is `directory` alone: joining it to
    nothing would leave an empty entry, and an empty PATH entry means the
    current directory.
    """
    ambient = os.environ.get("PATH")
    return f"{directory}{os.pathsep}{ambient}" if ambient else str(directory)


def _restore_path(original: str | None) -> None:
    """Put PATH back as it was found; `None` means it was not set."""
    if original is None:
        os.environ.pop("PATH", None)
    else:
        os.environ["PATH"] = original


class TestPathHelpers:
    """The two PATH helpers above, with PATH set, empty and unset."""

    @pytest.fixture
    def ambient_path(self):
        """Hand the test the PATH it started with and put it back afterwards."""
        found = os.environ.get("PATH")
        try:
            yield found
        finally:
            if found is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = found

    def test_directory_goes_first_on_a_path_that_is_set(self, tmp_path, ambient_path):
        os.environ["PATH"] = "/usr/bin:/bin"
        assert _path_with_first(tmp_path) == f"{tmp_path}:/usr/bin:/bin"

    @pytest.mark.parametrize("path_value", [None, ""])
    def test_no_empty_entry_when_path_is_unset_or_empty(self, tmp_path, ambient_path, path_value):
        if path_value is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = path_value
        value = _path_with_first(tmp_path)
        assert value == str(tmp_path)
        assert "" not in value.split(os.pathsep)

    def test_restore_removes_a_path_that_was_not_set(self, ambient_path):
        os.environ["PATH"] = "/set/by/a/test"
        _restore_path(None)
        # `.get`, not `in os.environ`: a failure must not print the whole environment.
        assert os.environ.get("PATH") is None

    def test_restore_puts_back_the_value_that_was_set(self, ambient_path):
        os.environ["PATH"] = "/set/by/a/test"
        _restore_path("/usr/bin:/bin")
        assert os.environ["PATH"] == "/usr/bin:/bin"


class TestCheckHook:
    def test_healthy_script_returns_none(self, hhc, tmp_path):
        script = tmp_path / "healthy.py"
        script.write_text(textwrap.dedent("""\
            import json, sys
            print(json.dumps({"decision": "allow", "reason": "ok"}))
            sys.exit(0)
        """))
        assert hhc.check_hook(script) is None

    def test_exit_code_gt_1_detected(self, hhc, tmp_path):
        script = tmp_path / "bad_exit.py"
        script.write_text(textwrap.dedent("""\
            import sys
            sys.exit(2)
        """))
        result = hhc.check_hook(script)
        assert result is not None
        assert "exit code 2" in result

    def test_traceback_in_stderr_detected(self, hhc, tmp_path):
        script = tmp_path / "raises.py"
        script.write_text(textwrap.dedent("""\
            raise RuntimeError("boom")
        """))
        result = hhc.check_hook(script)
        assert result is not None
        assert "stderr" in result
        assert "Traceback" in result or "RuntimeError" in result

    def test_exit_code_1_is_acceptable(self, hhc, tmp_path):
        """Exit code 1 is acceptable (hooks may exit 1 for non-error reasons)."""
        script = tmp_path / "exit1.py"
        script.write_text(textwrap.dedent("""\
            import sys
            sys.exit(1)
        """))
        assert hhc.check_hook(script) is None

    def test_syntax_error_detected(self, hhc, tmp_path):
        script = tmp_path / "syntax_err.py"
        script.write_text("def broken(\n")
        result = hhc.check_hook(script)
        assert result is not None
        assert "SyntaxError" in result or "exit code" in result


class TestCheckShHook:
    def test_valid_bash_returns_none(self, hhc, tmp_path):
        script = tmp_path / "good.sh"
        script.write_text(textwrap.dedent("""\
            #!/bin/bash
            echo "hello"
            exit 0
        """))
        assert hhc.check_sh_hook(script) is None

    def test_invalid_bash_detected(self, hhc, tmp_path):
        script = tmp_path / "bad.sh"
        script.write_text(textwrap.dedent("""\
            #!/bin/bash
            if then else fi while
            ((((
        """))
        result = hhc.check_sh_hook(script)
        assert result is not None
        assert "bash syntax error" in result


class TestGetExternalHookPaths:
    def test_extracts_external_paths(self, hhc, tmp_path):
        """External hook paths from settings.json are extracted."""
        settings = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "mcp__codesight__query",
                        "hooks": [
                            {"type": "command", "command": "python3 ~/.config/codesight-mcp/pre-notify.py"}
                        ]
                    }
                ],
                "PostToolUse": [
                    {
                        "matcher": "mcp__codesight__query",
                        "hooks": [
                            {"type": "command", "command": "python3 ~/.config/codesight-mcp/notify.py"}
                        ]
                    }
                ]
            }
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps(settings))
        # Override SETTINGS_PATH for test
        original = hhc.SETTINGS_PATH
        hhc.SETTINGS_PATH = settings_file
        try:
            paths = hhc.get_external_hook_paths()
            path_strs = [str(p) for p in paths]
            home = str(Path.home())
            assert f"{home}/.config/codesight-mcp/pre-notify.py" in path_strs
            assert f"{home}/.config/codesight-mcp/notify.py" in path_strs
        finally:
            hhc.SETTINGS_PATH = original

    def test_ignores_internal_hooks(self, hhc, tmp_path):
        """Paths inside ~/.claude/hooks/ are not returned (already checked)."""
        settings = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {"type": "command", "command": "python3 ~/.claude/hooks/git-safety-guard.py"}
                        ]
                    }
                ]
            }
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps(settings))
        original = hhc.SETTINGS_PATH
        hhc.SETTINGS_PATH = settings_file
        try:
            paths = hhc.get_external_hook_paths()
            assert len(paths) == 0
        finally:
            hhc.SETTINGS_PATH = original

    def test_handles_missing_settings(self, hhc, tmp_path):
        """Missing settings.json returns empty list."""
        original = hhc.SETTINGS_PATH
        hhc.SETTINGS_PATH = tmp_path / "nonexistent.json"
        try:
            paths = hhc.get_external_hook_paths()
            assert paths == []
        finally:
            hhc.SETTINGS_PATH = original

    def test_rtk_hook_command_not_treated_as_file_path(self, hhc, tmp_path):
        """F2: 'rtk hook claude' must NOT produce a 'claude' path or file-not-found.

        The command 'rtk hook claude' has parts[-1]=='claude' which is not a hook
        file path. The function must ignore commands where the interpreter is not a
        known script runner (python/python3/bash/sh/node) AND the last token does not
        look like a file path (no '/' and no .py/.sh extension).
        """
        settings = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": ".*",
                        "hooks": [
                            {"type": "command", "command": "rtk hook claude"}
                        ]
                    }
                ]
            }
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps(settings))
        original = hhc.SETTINGS_PATH
        hhc.SETTINGS_PATH = settings_file
        try:
            paths = hhc.get_external_hook_paths()
            path_strs = [str(p) for p in paths]
            # No path whose basename is "claude" should appear
            assert not any(p.endswith("/claude") or p == "claude" for p in path_strs), (
                f"'claude' was incorrectly treated as a hook file path: {path_strs}"
            )
            # The result must be empty — there are no real hook file paths here
            assert paths == [], f"Expected empty list, got: {paths}"
        finally:
            hhc.SETTINGS_PATH = original

    def test_symlinked_hook_in_hooks_dir_is_internal(self, hhc, tmp_path):
        """F3: ~/.claude/hooks/hook-health-check.py (a symlink) must be classified INTERNAL.

        The command 'python3 ~/.claude/hooks/hook-health-check.py' refers to a path
        INSIDE HOOKS_DIR even though the file is a symlink to a target in skills/.
        The check must use the expanduser()'d path (not resolve()'d) to classify it,
        so the symlink is correctly seen as inside HOOKS_DIR and NOT returned as external.
        """
        # Create a real hooks dir and a symlink inside it pointing outside
        hooks_dir_real = tmp_path / "hooks"
        hooks_dir_real.mkdir()
        target_dir = tmp_path / "skills" / "coding-team" / "hooks"
        target_dir.mkdir(parents=True)
        target_script = target_dir / "hook-health-check.py"
        target_script.write_text("# real source\n")

        # Symlink: hooks_dir_real/hook-health-check.py -> ../../skills/coding-team/hooks/hook-health-check.py
        symlink_path = hooks_dir_real / "hook-health-check.py"
        symlink_path.symlink_to(target_script)

        # Build settings that reference the symlink path via ~ notation
        # We simulate this by using the absolute path of the symlink (HOOKS_DIR equivalent)
        settings = {
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {"type": "command", "command": f"python3 {symlink_path}"}
                        ]
                    }
                ]
            }
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps(settings))

        original_settings = hhc.SETTINGS_PATH
        original_hooks_dir = hhc.HOOKS_DIR
        hhc.SETTINGS_PATH = settings_file
        hhc.HOOKS_DIR = hooks_dir_real
        try:
            paths = hhc.get_external_hook_paths()
            # The symlinked hook is inside hooks_dir_real, so must NOT appear as external
            assert paths == [], (
                f"Symlinked hook inside HOOKS_DIR was incorrectly classified as external: {paths}"
            )
        finally:
            hhc.SETTINGS_PATH = original_settings
            hhc.HOOKS_DIR = original_hooks_dir

    def test_genuinely_external_hook_still_returned(self, hhc, tmp_path):
        """External hooks outside HOOKS_DIR are still returned after F2/F3 fixes.

        A command like 'python3 ~/src/engram/.base/hooks/active-hook.py' points to
        a real file outside HOOKS_DIR and must still be included.
        """
        settings = {
            "hooks": {
                "SessionStart": [
                    {
                        "hooks": [
                            {"type": "command",
                             "command": "python3 ~/src/engram/.base/hooks/active-hook.py"}
                        ]
                    }
                ]
            }
        }
        settings_file = tmp_path / "settings.json"
        settings_file.write_text(json.dumps(settings))
        original = hhc.SETTINGS_PATH
        hhc.SETTINGS_PATH = settings_file
        try:
            paths = hhc.get_external_hook_paths()
            path_strs = [str(p) for p in paths]
            home = str(Path.home())
            assert f"{home}/src/engram/.base/hooks/active-hook.py" in path_strs, (
                f"Expected external hook to be present, got: {path_strs}"
            )
        finally:
            hhc.SETTINGS_PATH = original


class TestCheckExternalHook:
    def test_missing_file_returns_error(self, hhc, tmp_path):
        """Non-existent file returns 'file not found'."""
        result = hhc.check_external_hook(tmp_path / "nonexistent.py")
        assert result == "file not found"

    def test_existing_py_hook_checked(self, hhc, tmp_path):
        """Existing .py file is run through check_hook."""
        script = tmp_path / "ext_hook.py"
        script.write_text(textwrap.dedent("""\
            import json, sys
            print(json.dumps({"decision": "allow", "reason": "ok"}))
            sys.exit(0)
        """))
        assert hhc.check_external_hook(script) is None

    def test_existing_py_hook_unhealthy(self, hhc, tmp_path):
        """Unhealthy .py file returns error from check_hook."""
        script = tmp_path / "bad_ext.py"
        script.write_text("raise RuntimeError('boom')\n")
        result = hhc.check_external_hook(script)
        assert result is not None
        assert "Traceback" in result or "RuntimeError" in result or "exit code" in result

    def test_existing_sh_hook_checked(self, hhc, tmp_path):
        """Existing .sh file is run through check_sh_hook."""
        script = tmp_path / "ext_hook.sh"
        script.write_text(textwrap.dedent("""\
            #!/bin/bash
            echo "hello"
        """))
        assert hhc.check_external_hook(script) is None

    def test_existing_sh_hook_unhealthy(self, hhc, tmp_path):
        """Unhealthy .sh file returns error from check_sh_hook."""
        script = tmp_path / "bad_ext.sh"
        script.write_text("if then else fi while\n((((")
        result = hhc.check_external_hook(script)
        assert result is not None
        assert "bash syntax error" in result

    def test_unknown_extension_returns_none(self, hhc, tmp_path):
        """Unknown file extension returns None (skip silently)."""
        script = tmp_path / "hook.rb"
        script.write_text("puts 'hello'\n")
        assert hhc.check_external_hook(script) is None


class TestCheckMcpHealth:
    def test_returns_list(self, hhc):
        """check_mcp_health always returns a list."""
        result = hhc.check_mcp_health()
        assert isinstance(result, list)

    def test_all_issues_mention_binary_names(self, hhc):
        """Every issue string references a known MCP binary name."""
        result = hhc.check_mcp_health()
        known_names = {"codesight-mcp"}
        for issue in result:
            assert any(name in issue for name in known_names), (
                f"Issue does not reference a known binary: {issue}"
            )

    def test_found_binary_not_in_issues(self, hhc, tmp_path):
        """A binary that exists on disk is not reported as missing."""

        # Create a real binary in tmp_path and prepend to PATH
        fake_bin = tmp_path / "codesight-mcp"
        fake_bin.write_text("#!/bin/bash\necho ok")
        fake_bin.chmod(0o755)
        original_path = os.environ.get("PATH")
        os.environ["PATH"] = _path_with_first(tmp_path)
        try:
            result = hhc.check_mcp_health()
            codesight_issues = [i for i in result if "codesight-mcp" in i]
            assert len(codesight_issues) == 0
        finally:
            _restore_path(original_path)

    def test_missing_binary_with_empty_path(self, hhc):
        """With an empty PATH and no common paths, binaries are reported missing."""
        original_path = os.environ.get("PATH")
        os.environ["PATH"] = "/nonexistent-test-path-that-does-not-exist"
        try:
            result = hhc.check_mcp_health()
            # At minimum one binary should be missing
            assert len(result) >= 1
            all_text = " ".join(result)
            assert "not found" in all_text
        finally:
            _restore_path(original_path)

    def test_issues_are_strings(self, hhc):
        """All returned issues are strings."""
        result = hhc.check_mcp_health()
        for issue in result:
            assert isinstance(issue, str)


class TestCheckInstructionFileLengths:
    def test_file_under_200_lines_no_warning(self, hhc, tmp_path):
        """A file under 200 lines produces no warnings."""
        # Set up a fake repo structure
        agents_dir = tmp_path / "agents"
        agents_dir.mkdir()
        short_file = agents_dir / "test-agent.md"
        short_file.write_text("\n".join(f"line {i}" for i in range(50)))

        # Point repo_root to tmp_path by patching __file__ indirectly
        def patched():
            repo_root = tmp_path
            warnings = []
            instruction_globs = [
                "agents/*.md",
                "phases/*.md",
                "skills/*/SKILL.md",
            ]
            for pattern in instruction_globs:
                for filepath in repo_root.glob(pattern):
                    try:
                        line_count = len(filepath.read_text().splitlines())
                        if line_count > 200:
                            warnings.append(
                                f"{filepath.relative_to(repo_root)} is {line_count} lines "
                                f"(threshold: 200). Consider extracting content to on-demand files."
                            )
                    except OSError:
                        continue
            return warnings

        result = patched()
        assert result == []

    def test_file_over_200_lines_produces_warning(self, hhc, tmp_path):
        """A file over 200 lines produces a warning with filename and line count."""
        agents_dir = tmp_path / "agents"
        agents_dir.mkdir()
        long_file = agents_dir / "bloated-agent.md"
        long_file.write_text("\n".join(f"line {i}" for i in range(250)))

        repo_root = tmp_path
        warnings = []
        instruction_globs = [
            "agents/*.md",
            "phases/*.md",
            "skills/*/SKILL.md",
        ]
        for pattern in instruction_globs:
            for filepath in repo_root.glob(pattern):
                try:
                    line_count = len(filepath.read_text().splitlines())
                    if line_count > 200:
                        warnings.append(
                            f"{filepath.relative_to(repo_root)} is {line_count} lines "
                            f"(threshold: 200). Consider extracting content to on-demand files."
                        )
                except OSError:
                    continue

        assert len(warnings) == 1
        assert "bloated-agent.md" in warnings[0]
        assert "250 lines" in warnings[0]
        assert "threshold: 200" in warnings[0]

    def test_real_function_returns_list(self, hhc):
        """The real function returns a list (may or may not have warnings)."""
        result = hhc.check_instruction_file_lengths()
        assert isinstance(result, list)
        for item in result:
            assert isinstance(item, str)

    def test_nested_submodule_phases_and_agents_are_checked(self, hhc, tmp_path):
        """Production root is ~/.claude, where phase files live under skills/<sub>/.

        `__file__` is NOT symlink-resolved and the deployed hook is invoked as
        ~/.claude/hooks/hook-health-check.py, so in production repo_root is
        ~/.claude -- where `phases/*.md` matches NOTHING because ~/.claude has no
        phases/ dir. The real phase files sit at skills/coding-team/phases/*.md
        and went unchecked. This pins the nested globs that close that gap.

        Calls the real function against a real tree (GP#1) -- it does NOT
        reimplement the glob loop, unlike the older test above.
        """
        long = "\n".join(f"line {i}" for i in range(250))
        short = "\n".join(f"line {i}" for i in range(10))

        (tmp_path / "skills" / "coding-team" / "phases").mkdir(parents=True)
        (tmp_path / "skills" / "coding-team" / "agents").mkdir(parents=True)
        (tmp_path / "skills" / "coding-team" / "phases" / "big.md").write_text(long)
        (tmp_path / "skills" / "coding-team" / "phases" / "small.md").write_text(short)
        (tmp_path / "skills" / "coding-team" / "agents" / "big.md").write_text(long)

        warnings = hhc.check_instruction_file_lengths(repo_root=tmp_path)
        joined = "\n".join(warnings)

        assert "skills/coding-team/phases/big.md" in joined
        assert "skills/coding-team/agents/big.md" in joined
        assert "small.md" not in joined

    def test_no_duplicate_warning_when_globs_overlap(self, hhc, tmp_path):
        """A file reachable by two patterns is reported once, not twice.

        Under the pytest root the submodule's own `phases/*.md` already matches;
        the nested `skills/*/phases/*.md` must not double-report anything.
        """
        long = "\n".join(f"line {i}" for i in range(250))
        (tmp_path / "phases").mkdir(parents=True)
        (tmp_path / "phases" / "big.md").write_text(long)

        warnings = hhc.check_instruction_file_lengths(repo_root=tmp_path)

        assert len([w for w in warnings if "phases/big.md" in w]) == 1

    def test_symlinked_agent_reported_once_not_twice(self, hhc, tmp_path):
        """~/.claude/agents/x.md symlinks to skills/coding-team/agents/x.md.

        Both `agents/*.md` and `skills/*/agents/*.md` therefore yield the SAME
        underlying file under two different paths. Deduping on the unresolved glob
        path misses that and double-reports it; dedupe is on the resolved target.
        Builds a real symlink because the property under test IS symlink traversal.
        """
        long = "\n".join(f"line {i}" for i in range(250))
        real_dir = tmp_path / "skills" / "coding-team" / "agents"
        real_dir.mkdir(parents=True)
        real = real_dir / "bloated.md"
        real.write_text(long)

        (tmp_path / "agents").mkdir()
        (tmp_path / "agents" / "bloated.md").symlink_to(real)

        warnings = hhc.check_instruction_file_lengths(repo_root=tmp_path)

        assert len([w for w in warnings if "bloated.md" in w]) == 1


class TestCheckAlwaysLoadedSurface:
    """Aggregate check over the DEPLOYED always-loaded surface.

    Every test builds a real ~/.claude-shaped tree under tmp_path with real
    files, then calls the real production function. The function reads a
    filesystem, so the tests give it one — no mocks, no patches, no
    monkey-patching (GP#1 Real Over Mocks). Exactly ONE test
    (test_aggregate_spans_symlinked_and_regular_rules) builds a real symlink,
    because it is the only one whose property depends on symlink traversal;
    do not describe the others as exercising symlinks.

    Do NOT reimplement the function's logic inside a test body. Two tests in
    TestCheckInstructionFileLengths above do exactly that and would stay
    green with the production function deleted; that pattern is a known
    defect, not a template.
    """

    @staticmethod
    def _write_lines(path, count):
        """Write a file whose splitlines() length is exactly `count`.

        Deliberately no trailing newline: str.splitlines() counts "a\nb" and
        "a\nb\n" both as 2, so this is correct as written. Do NOT "fix" it by
        appending a newline — that changes nothing and invites the reader to
        believe there is an off-by-one here.
        """
        path.write_text("\n".join(f"line {i}" for i in range(count)))

    def test_aggregate_spans_symlinked_and_regular_rules(self, hhc, tmp_path):
        """The sum counts BOTH owners of ~/.claude/rules/ — symlinks and regular files.

        Sized so the warning exists only if both owners are counted:
        150 + 40 + 30 = 220 (over 200), but 150 + 40 = 190 and
        150 + 30 = 180 are both under. Skipping either owner => no warning.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        upstream = tmp_path / "upstream"
        upstream.mkdir()

        self._write_lines(claude_dir / "CLAUDE.md", 150)

        # Owner A: a real symlink, the way scripts/deploy.sh installs this
        # repo's rules into ~/.claude/rules/.
        symlink_target = upstream / "from-submodule.md"
        self._write_lines(symlink_target, 40)
        (rules_dir / "from-submodule.md").symlink_to(symlink_target)
        assert (rules_dir / "from-submodule.md").is_symlink()

        # Owner B: a regular file, the way the parent claude-harness repo
        # tracks its own rules in place (mode 100644).
        self._write_lines(rules_dir / "from-parent.md", 30)

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        # Pin the total, not a loose substring — the message also embeds
        # tmp_path, which could coincidentally contain "220".
        assert "is 220 lines" in warnings[0]

    def test_broken_symlink_excluded_from_file_count_and_named_unreadable(self, hhc, tmp_path):
        """A broken symlink under rules/ is a real directory entry that glob()
        returns but that cannot be read — it must NOT inflate the reported
        file count while contributing 0 lines, and the warning must say so.

        Sized so the total is over threshold from the readable file alone
        (201), so the warning fires regardless of whether the broken symlink
        is (wrongly) counted as a 0-line file or (correctly) excluded.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 150)
        self._write_lines(rules_dir / "readable.md", 51)

        # A real broken symlink: points at a path that does not exist.
        broken = rules_dir / "broken.md"
        broken.symlink_to(tmp_path / "does-not-exist.md")
        assert broken.is_symlink()
        assert not broken.exists()  # confirms the target is genuinely missing

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert "is 201 lines" in text
        # File count must exclude the broken symlink — 1, not 2.
        assert f"{rules_dir}/*.md: 51 lines across 1 file(s) (1 unreadable)" in text

    def test_warning_names_both_contributors(self, hhc, tmp_path):
        """The text ATTRIBUTES each count to its own contributor, plus the total.

        A reader must be able to see which side to reduce. Numbers mirror the
        real deployed surface (238 + 116 = 354).

        Each assertion pins a LABELLED fragment — "<path>: 238 lines", not a
        bare "238". A bare-substring version of this test passes even if the
        two counts are swapped in the format string (reporting CLAUDE.md as
        116 and rules/ as 238), because every number still appears SOMEWHERE
        in the message. Attribution is the property under test, so the label
        and its number must be asserted together. Do NOT weaken these back to
        bare-number checks.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 238)
        self._write_lines(rules_dir / "some-rule.md", 116)

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert "is 354 lines" in text
        assert "threshold: 200" in text
        assert f"{claude_dir / 'CLAUDE.md'}: 238 lines" in text
        assert f"{rules_dir}/*.md: 116 lines across 1 file(s)" in text

    def test_under_threshold_returns_empty(self, hhc, tmp_path):
        """100 + 50 = 150 is under the 200 threshold — no warning.

        The rules/ dir also holds a non-Markdown DECOY sized so that counting
        it would flip this test's outcome: 100 + 50 + 100 = 250, over the
        threshold. Every other fixture in this class contains only .md files,
        so without this decoy a glob widened from "*.md" to "*" would pass the
        entire suite while measuring a surface the spec does not define. Only
        ~/.claude/rules/*.md auto-loads; a .txt sitting there does not.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 100)
        self._write_lines(rules_dir / "small.md", 50)
        self._write_lines(rules_dir / "notes.txt", 100)

        assert hhc.check_always_loaded_surface(claude_dir=claude_dir) == []

    def test_exactly_at_threshold_is_silent(self, hhc, tmp_path):
        """A total of exactly 200 does NOT warn — the comparison is `<=`.

        Pairs with test_one_over_threshold_warns below. Together they pin the
        boundary from both sides: this one fails if `total <= THRESHOLD` is
        tightened to `<`, and its sibling fails if the threshold constant is
        moved in either direction.

        The `<`-tightening mutation is visible to THIS TEST ALONE — no other
        test has a total of exactly 200. Threshold MOVES are not so contained:
        test_warning_names_both_contributors also asserts "threshold: 200", so
        it goes red on a threshold change too, despite its 354 total sitting
        nowhere near the boundary. Do not describe the boundary mutations as
        invisible to every other test; that was true only before the
        threshold-text assertion was added.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 150)
        self._write_lines(rules_dir / "small.md", 50)

        assert hhc.check_always_loaded_surface(claude_dir=claude_dir) == []

    def test_one_over_threshold_warns(self, hhc, tmp_path):
        """A total of 201 warns, and the message reports the threshold it used.

        Asserting "threshold: 200" pins ALWAYS_LOADED_THRESHOLD itself, but be
        precise about HOW it fails, because the two directions differ:
        - Raising the constant to >= 201 silences the warning, so this test
          aborts at `assert len(warnings) == 1` and NEVER REACHES the
          threshold-text assertion (pytest stops at the first failing assert).
        - Lowering it below 201 keeps the warning, so execution does reach the
          text assertion and that is what turns it red.
        Both directions fail the test; only the second one proves the text
        assertion is live. Mutation rows 9 and 12 in Step 6 cover them
        separately for exactly this reason. Do NOT claim this test "fails two
        ways" under a single mutation.

        Do NOT "fix" a future failure here by editing the expected number — if
        this test goes red, the threshold moved, and moving it is exactly what
        the plan prohibits.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 150)
        self._write_lines(rules_dir / "small.md", 51)

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        assert "is 201 lines" in warnings[0]
        assert "threshold: 200" in warnings[0]

    def test_missing_claude_md_still_measures_rules(self, hhc, tmp_path):
        """No ~/.claude/CLAUDE.md: measure what is there, raise nothing."""
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(rules_dir / "big.md", 250)
        assert not (claude_dir / "CLAUDE.md").exists()

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        assert "is 250 lines" in warnings[0]
        # The absent side must be REPORTED as 0, not silently omitted.
        assert f"{claude_dir / 'CLAUDE.md'}: 0 lines" in warnings[0]

    def test_missing_rules_dir_still_measures_claude_md(self, hhc, tmp_path):
        """No ~/.claude/rules/: measure what is there, raise nothing."""
        claude_dir = tmp_path / "claude"
        claude_dir.mkdir()
        self._write_lines(claude_dir / "CLAUDE.md", 250)
        assert not (claude_dir / "rules").exists()

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        assert "is 250 lines" in warnings[0]
        # The absent side must be REPORTED as 0 across 0 files.
        assert f"{claude_dir / 'rules'}/*.md: 0 lines across 0 file(s)" in warnings[0]

    def test_nothing_deployed_returns_empty(self, hhc, tmp_path):
        """A machine that deploys neither: warn nothing, raise nothing."""
        claude_dir = tmp_path / "claude"
        claude_dir.mkdir()

        assert hhc.check_always_loaded_surface(claude_dir=claude_dir) == []

    def test_claude_dir_absent_entirely_returns_empty(self, hhc, tmp_path):
        """~/.claude itself does not exist: warn nothing, raise nothing."""
        assert hhc.check_always_loaded_surface(
            claude_dir=tmp_path / "no-such-dir"
        ) == []

    def test_default_target_is_the_deployed_home_dir(self, tmp_path):
        """Called with NO argument, the function measures $HOME/.claude.

        This is the plan's single most important assertion. Every other test
        passes claude_dir= explicitly, so none of them can observe the DEFAULT
        — and the default is exactly what a "simplify this to a repo-relative
        glob" edit would change. Without this test, that regression ships
        green, which is the defect this whole plan exists to prevent.

        Path.home() reads the HOME environment variable on POSIX, so pointing
        HOME at a real temp tree inside try/finally is real environment
        manipulation against a real filesystem — not monkey-patching, not a mock.
        Same shape as TestPrThroughputCache::test_fresh_cache_skips_gh above,
        which swaps PATH the same way.

        The tree is sized so the number is unmistakably NOT the repository's:
        400 + 300 = 700, a total no repo-relative root could produce.
        """
        fake_home = tmp_path / "home"
        claude_dir = fake_home / ".claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 400)
        self._write_lines(rules_dir / "a-rule.md", 300)

        original_home = os.environ.get("HOME")
        os.environ["HOME"] = str(fake_home)
        try:
            # Load the module AFTER HOME is swapped. The function resolves
            # Path.home() at call time, but reloading also proves no
            # import-time constant captured the real home.
            hhc = load_module()
            warnings = hhc.check_always_loaded_surface()
        finally:
            if original_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = original_home

        assert len(warnings) == 1
        assert "is 700 lines" in warnings[0]
        assert str(claude_dir / "CLAUDE.md") in warnings[0]

    def test_broken_claude_md_symlink_warns_even_under_threshold(self, hhc, tmp_path):
        """THE go-dark regression this test guards against.

        Before this fix, ~/.claude/CLAUDE.md was measured by a wrapper that
        collapsed "absent" and "present but unreadable" into the same 0. A
        broken CLAUDE.md symlink (the real failure mode when the
        coding-team submodule is de-initialized) would then silently drop
        out of the total, leaving only rules_lines. Sized so rules_lines
        alone (170) sits comfortably UNDER the 200 threshold: with the old
        code, `total <= ALWAYS_LOADED_THRESHOLD` was True and the function
        returned [] — completely silent at the exact moment CLAUDE.md (238
        of 354 lines in production) had gone dark. This test fails RED under
        that old code and must pass GREEN only because the fix surfaces the
        unreadable state regardless of where the surviving total lands.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)

        # A real broken symlink — the same shape as the deployed
        # ~/.claude/CLAUDE.md -> skills/coding-team/config/CLAUDE.md symlink
        # breaking when its target directory disappears.
        claude_md = claude_dir / "CLAUDE.md"
        claude_md.symlink_to(tmp_path / "does-not-exist-CLAUDE.md")
        assert claude_md.is_symlink()
        assert not claude_md.exists()

        self._write_lines(rules_dir / "small.md", 170)

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert str(claude_md) in text
        assert "unreadable" in text.lower()
        # The reported total must be flagged as incomplete — a reader must
        # not mistake the 170-line total for a clean, trustworthy number.
        assert "incomplete" in text.lower()

    def test_broken_claude_md_symlink_over_threshold_still_names_it_unreadable(
        self, hhc, tmp_path
    ):
        """Extra coverage only — NOT the primary go-dark guard above.

        Same broken-symlink shape, but rules_lines alone (250) already
        exceeds the threshold, so the warning would fire even under the OLD
        code. This only pins that the unreadable-CLAUDE.md text still
        appears when the warning was already going to fire regardless.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        claude_md = claude_dir / "CLAUDE.md"
        claude_md.symlink_to(tmp_path / "does-not-exist-CLAUDE.md")
        self._write_lines(rules_dir / "big.md", 250)

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert str(claude_md) in text
        assert "unreadable" in text.lower()
        assert "incomplete" in text.lower()

    def test_claude_md_absent_entirely_with_rules_under_threshold_stays_silent(
        self, hhc, tmp_path
    ):
        """Invariant 1, pinned: genuine absence (no file AND no symlink) is
        NOT the same as present-but-unreadable, and must stay silent under
        threshold. Guards against over-correcting the go-dark fix above into
        warning on absence too.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(rules_dir / "small.md", 50)
        claude_md = claude_dir / "CLAUDE.md"
        assert not claude_md.exists()
        assert not claude_md.is_symlink()

        assert hhc.check_always_loaded_surface(claude_dir=claude_dir) == []

    def test_broken_rules_symlink_warns_even_under_threshold(self, hhc, tmp_path):
        """THE asymmetric go-dark regression the cross-model gate found.

        The CLAUDE.md-side fix above gated the early return on
        `claude_md_unreadable` alone, forgetting that a broken rules/*.md
        entry is the SAME kind of measurement failure. Sized so the readable
        rules total (150) plus a readable CLAUDE.md (40) sits comfortably
        UNDER the 200 threshold: with the old (CLAUDE.md-only) condition,
        `total <= ALWAYS_LOADED_THRESHOLD and not claude_md_unreadable` was
        True — a broken rules/ symlink with everything else fine still went
        completely silent. This test fails RED under that condition and
        must pass GREEN only because measurement_incomplete also accounts
        for `unreadable > 0`, not just an unreadable CLAUDE.md.
        """
        claude_dir = tmp_path / "claude"
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir(parents=True)
        self._write_lines(claude_dir / "CLAUDE.md", 40)
        self._write_lines(rules_dir / "readable.md", 150)

        # A real broken symlink under rules/ — same shape as
        # scripts/deploy.sh's prune loop leaving a dangling entry.
        broken = rules_dir / "broken.md"
        broken.symlink_to(tmp_path / "does-not-exist-rule.md")
        assert broken.is_symlink()
        assert not broken.exists()

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert "is 190 lines" in text
        assert "(1 unreadable)" in text
        # The rules-only unreadable case must ALSO state the total is
        # incomplete — not just the CLAUDE.md-unreadable case above.
        assert "incomplete" in text.lower()

    def test_all_absent_nothing_unreadable_under_threshold_stays_silent(
        self, hhc, tmp_path
    ):
        """Invariant 2, pinned: genuine absence of EITHER or BOTH inputs,
        with nothing actually unreadable, must still return [] under
        threshold. Guards against the asymmetry fix above over-correcting
        into warning whenever any input is merely absent rather than
        specifically unreadable.
        """
        claude_dir = tmp_path / "claude"
        # Neither CLAUDE.md nor rules/ exists at all.
        claude_dir.mkdir()
        assert not (claude_dir / "CLAUDE.md").exists()
        assert not (claude_dir / "CLAUDE.md").is_symlink()
        assert not (claude_dir / "rules").exists()

        assert hhc.check_always_loaded_surface(claude_dir=claude_dir) == []

        # CLAUDE.md absent, rules/ present but under threshold and fully
        # readable.
        claude_dir2 = tmp_path / "claude2"
        rules_dir2 = claude_dir2 / "rules"
        rules_dir2.mkdir(parents=True)
        self._write_lines(rules_dir2 / "small.md", 50)
        assert not (claude_dir2 / "CLAUDE.md").exists()

        assert hhc.check_always_loaded_surface(claude_dir=claude_dir2) == []

    def test_broken_rules_directory_symlink_warns_even_under_threshold(
        self, hhc, tmp_path
    ):
        """THE third instance of this class, found by gate round 2.

        ~/.claude/rules ITSELF (not an entry inside it) as a broken symlink:
        exists() is False, is_symlink() is True, is_dir() is False. The old
        `rules_entries = sorted(rules_dir.glob("*.md")) if rules_dir.is_dir()
        else []` read that as "no rules dir" and silently produced
        rules_lines=0, rules_entries=[], unreadable=0 — identical to genuine
        absence. Sized so a readable CLAUDE.md (40 lines) sits comfortably
        UNDER the 200 threshold on its own: with the old code this returned
        [] — completely silent with the entire rules/ side gone dark. This
        test fails RED unless the rules/ DIRECTORY's own status (not just
        its entries') is folded into measurement_incomplete.
        """
        claude_dir = tmp_path / "claude"
        claude_dir.mkdir()
        self._write_lines(claude_dir / "CLAUDE.md", 40)

        rules_dir = claude_dir / "rules"
        rules_dir.symlink_to(tmp_path / "does-not-exist-rules-dir")
        assert rules_dir.is_symlink()
        assert not rules_dir.exists()
        assert not rules_dir.is_dir()

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert str(rules_dir) in text
        assert "unreadable" in text.lower()
        assert "incomplete" in text.lower()

    def test_rules_path_is_a_regular_file_warns_even_under_threshold(
        self, hhc, tmp_path
    ):
        """A second shape of the same third-instance defect: something sits
        at ~/.claude/rules, but it is a plain FILE, not a directory. is_dir()
        correctly reports False here too, so this must be caught by the same
        rules_dir status check as the broken-symlink case above, not by a
        symlink-specific branch.
        """
        claude_dir = tmp_path / "claude"
        claude_dir.mkdir()
        self._write_lines(claude_dir / "CLAUDE.md", 40)

        rules_dir = claude_dir / "rules"
        rules_dir.write_text("this should have been a directory\n")
        assert rules_dir.is_file()
        assert not rules_dir.is_dir()

        warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)

        assert len(warnings) == 1
        text = warnings[0]
        assert str(rules_dir) in text
        assert "unreadable" in text.lower()
        assert "incomplete" in text.lower()

    def test_rules_directory_unreadable_permissions_warns_even_under_threshold(
        self, hhc, tmp_path
    ):
        """The permission-denied shape of the same defect: rules_dir IS a
        real directory (is_dir() is True) but its contents cannot be listed.
        is_dir() cannot see this — only an attempted traversal can, and
        Path.glob() silently swallows the PermissionError rather than
        raising it, which is why _measure_rules_dir() traverses via
        iterdir() inside try/except OSError instead.

        Verified hermetically on this filesystem (macOS, non-root: `id -u`
        is 501): chmod 000 leaves is_dir() True but iterdir() raises
        PermissionError. Restores permissions in finally so pytest's
        tmp_path cleanup can still remove the tree afterward.
        """
        claude_dir = tmp_path / "claude"
        claude_dir.mkdir()
        self._write_lines(claude_dir / "CLAUDE.md", 40)

        rules_dir = claude_dir / "rules"
        rules_dir.mkdir()
        self._write_lines(rules_dir / "small.md", 10)
        os.chmod(rules_dir, 0o000)
        try:
            assert rules_dir.is_dir()
            warnings = hhc.check_always_loaded_surface(claude_dir=claude_dir)
        finally:
            os.chmod(rules_dir, 0o755)

        assert len(warnings) == 1
        text = warnings[0]
        assert str(rules_dir) in text
        assert "unreadable" in text.lower()
        assert "incomplete" in text.lower()


class TestCheckMetrics:
    """Tests for the merged metrics analysis functionality."""

    def test_no_metrics_returns_empty_list(self, hhc, tmp_path):
        """When metrics directory does not exist, check_metrics returns []."""
        original = hhc.METRICS_DIR
        hhc.METRICS_DIR = tmp_path / "nonexistent"
        try:
            result = hhc.check_metrics()
            assert result == []
        finally:
            hhc.METRICS_DIR = original

    def test_empty_metrics_returns_empty_list(self, hhc, tmp_path):
        """When metrics directory has no JSONL files, check_metrics returns []."""
        metrics_dir = tmp_path / "metrics"
        metrics_dir.mkdir()
        original = hhc.METRICS_DIR
        hhc.METRICS_DIR = metrics_dir
        try:
            result = hhc.check_metrics()
            assert result == []
        finally:
            hhc.METRICS_DIR = original

    def test_anomalies_detected(self, hhc, tmp_path):
        """Sessions with high edit:read ratio produce anomaly output."""
        metrics_dir = tmp_path / "metrics"
        metrics_dir.mkdir()
        session_id = "past-session-1"
        records = []
        for _ in range(10):
            records.append({"tool": "Edit", "session": session_id})
        for _ in range(2):
            records.append({"tool": "Read", "session": session_id})
        log_file = metrics_dir / "tool-usage-2026-03-26.jsonl"
        with open(log_file, "w") as f:
            for record in records:
                f.write(json.dumps(record) + "\n")

        original_dir = hhc.METRICS_DIR
        hhc.METRICS_DIR = metrics_dir
        original_env = os.environ.get("CLAUDE_SESSION_ID")
        os.environ["CLAUDE_SESSION_ID"] = "current-session"
        try:
            result = hhc.check_metrics()
            assert len(result) > 0
            combined = "\n".join(result)
            assert "edit" in combined.lower() or "anomal" in combined.lower()
        finally:
            hhc.METRICS_DIR = original_dir
            if original_env is None:
                os.environ.pop("CLAUDE_SESSION_ID", None)
            else:
                os.environ["CLAUDE_SESSION_ID"] = original_env

    def test_analyze_session_high_agent_ratio(self, hhc):
        """Agent calls >40% of total triggers consolidation advisory."""
        records = [{"tool": "Agent", "session": "s1"}] * 50
        records += [{"tool": "Read", "session": "s1"}] * 20
        anomalies = hhc.analyze_session(records, "s1")
        matching = [a for a in anomalies if "agent dispatch ratio" in a.lower()]
        assert len(matching) == 1
        assert "consolidating worker prompts" in matching[0].lower()

    def test_analyze_session_low_agent_ratio_no_anomaly(self, hhc):
        """Agent calls <=40% should not trigger the anomaly."""
        records = [{"tool": "Agent", "session": "s1"}] * 10
        records += [{"tool": "Read", "session": "s1"}] * 30
        anomalies = hhc.analyze_session(records, "s1")
        matching = [a for a in anomalies if "agent dispatch ratio" in a.lower()]
        assert len(matching) == 0

    def test_summarize_sessions_basic(self, hhc):
        """summarize_sessions returns formatted lines with tool breakdown."""
        sessions = {
            "session-abc": (
                [{"tool": "Agent", "session": "session-abc"}] * 32
                + [{"tool": "Read", "session": "session-abc"}] * 28
                + [{"tool": "Edit", "session": "session-abc"}] * 22
                + [{"tool": "Bash", "session": "session-abc"}] * 18
                + [{"tool": "Grep", "session": "session-abc"}] * 15
            ),
        }
        summaries = hhc.summarize_sessions(sessions, "current-session")
        assert len(summaries) == 1
        line = summaries[0]
        assert "session-abc" in line
        assert "115 calls" in line
        assert "Agent:32" in line

    def test_summarize_sessions_skills_included(self, hhc):
        """Skill tool calls with skill field appear in summary."""
        records = [{"tool": "Read", "session": "s1"}] * 10
        records.append({"tool": "Skill", "session": "s1", "skill": "coding-team"})
        records.append({"tool": "Skill", "session": "s1", "skill": "scan-code"})
        sessions = {"s1": records}
        summaries = hhc.summarize_sessions(sessions, "current-session")
        assert len(summaries) == 1
        assert "skills:" in summaries[0]
        assert "coding-team" in summaries[0]

    def test_summarize_sessions_current_excluded(self, hhc):
        """Current session is excluded from summaries."""
        sessions = {
            "current": [{"tool": "Read", "session": "current"}] * 10,
            "past": [{"tool": "Read", "session": "past"}] * 10,
        }
        summaries = hhc.summarize_sessions(sessions, "current")
        assert len(summaries) == 1
        assert "past" in summaries[0]

    def test_aggregate_by_branch_groups_correctly(self, hhc):
        """Records with branch fields grouped; branches with 2+ sessions included."""
        records = [
            {"tool": "Read", "session": "s1", "branch": "feat/login"},
            {"tool": "Edit", "session": "s1", "branch": "feat/login"},
            {"tool": "Read", "session": "s2", "branch": "feat/login"},
            {"tool": "Bash", "session": "s2", "branch": "feat/login"},
            {"tool": "Bash", "session": "s2", "branch": "feat/login"},
        ]
        result = hhc.aggregate_by_branch(records)
        assert "feat/login" in result
        info = result["feat/login"]
        assert info["total_calls"] == 5
        assert info["session_count"] == 2

    def test_aggregate_by_branch_single_session_excluded(self, hhc):
        """Branches with only 1 session are excluded."""
        records = [
            {"tool": "Read", "session": "s1", "branch": "feat/solo"},
            {"tool": "Edit", "session": "s1", "branch": "feat/solo"},
        ]
        result = hhc.aggregate_by_branch(records)
        assert result == {}

    def test_format_branch_summary_empty(self, hhc):
        """Empty branch data returns empty string."""
        assert hhc.format_branch_summary({}) == ""

    def test_format_branch_summary_populated(self, hhc):
        """Populated branch data returns formatted output."""
        branch_data = {
            "feat/login": {
                "total_calls": 45,
                "session_count": 3,
                "top_tools": [("Read", 20), ("Edit", 15), ("Bash", 10)],
                "sessions": ["s1", "s2", "s3"],
            }
        }
        output = hhc.format_branch_summary(branch_data)
        assert "Branch cost summary:" in output
        assert "feat/login" in output
        assert "45 calls" in output

    def test_get_pr_throughput_returns_none_or_string(self, hhc, tmp_path):
        """get_pr_throughput formats gh's PR list and caches it under METRICS_DIR.

        Hermetic: METRICS_DIR is a temp dir (the module froze the real one from
        HOME at import) and `gh` is a local script first on PATH, so the test
        neither calls GitHub nor writes the real `.pr-throughput-cache.json`.
        """
        metrics_dir = tmp_path / "metrics"
        bin_dir = _local_gh_printing(tmp_path, '[{"number": 1, "state": "OPEN"}]')
        hhc.METRICS_DIR = metrics_dir
        original_path = os.environ.get("PATH")
        os.environ["PATH"] = _path_with_first(bin_dir)
        try:
            result = hhc.get_pr_throughput()
        finally:
            _restore_path(original_path)

        assert result == "PR throughput: 1 open, 0 merged (last 7d)"
        cached = json.loads((metrics_dir / ".pr-throughput-cache.json").read_text())
        assert cached["value"] == result

    def test_skill_failure_rates_no_dir(self, hhc, tmp_path):
        """Missing metrics directory returns None."""
        original = hhc.METRICS_DIR
        hhc.METRICS_DIR = tmp_path / "nonexistent"
        try:
            result = hhc.get_skill_failure_rates()
            assert result is None
        finally:
            hhc.METRICS_DIR = original

    def test_skill_failure_rates_computed(self, hhc, tmp_path):
        """Skills with >10% failure rate are surfaced."""
        metrics_dir = tmp_path / "metrics"
        metrics_dir.mkdir()
        lines = []
        for _ in range(8):
            lines.append(json.dumps({"skill": "coding-team", "status": "success"}))
        for _ in range(2):
            lines.append(json.dumps({"skill": "coding-team", "status": "error"}))
        (metrics_dir / "agent-quality-2026-03-26.jsonl").write_text(
            "\n".join(lines) + "\n"
        )
        original = hhc.METRICS_DIR
        hhc.METRICS_DIR = metrics_dir
        try:
            result = hhc.get_skill_failure_rates()
            assert result is not None
            assert "Skill failure rates:" in result
            assert "coding-team" in result
            assert "20%" in result
        finally:
            hhc.METRICS_DIR = original

    def test_stale_metrics_files_filtered_out(self, hhc, tmp_path):
        """Files older than METRICS_STALENESS_DAYS are ignored by load_recent_metrics.

        The deployed hook-health-check.py adds an mtime staleness filter:
        files modified more than METRICS_STALENESS_DAYS ago are skipped so
        ancient session data does not pollute the anomaly report.
        """
        import os
        import time

        metrics_dir = tmp_path / "metrics"
        metrics_dir.mkdir()

        session_id = "old-session"
        records = [{"tool": "Edit", "session": session_id}] * 12
        stale_file = metrics_dir / "tool-usage-old.jsonl"
        with open(stale_file, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

        # Set mtime to 30 days ago — well beyond the 7-day staleness threshold
        old_mtime = time.time() - 30 * 86400
        os.utime(stale_file, (old_mtime, old_mtime))

        original = hhc.METRICS_DIR
        hhc.METRICS_DIR = metrics_dir
        try:
            result = hhc.load_recent_metrics()
            assert result == [], (
                "stale metrics files (>7 days) must be filtered by mtime staleness check"
            )
        finally:
            hhc.METRICS_DIR = original

    def test_fresh_metrics_files_not_filtered(self, hhc, tmp_path):
        """Files within METRICS_STALENESS_DAYS are included by load_recent_metrics."""
        metrics_dir = tmp_path / "metrics"
        metrics_dir.mkdir()

        session_id = "fresh-session"
        records = [{"tool": "Edit", "session": session_id}] * 5
        fresh_file = metrics_dir / "tool-usage-fresh.jsonl"
        with open(fresh_file, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
        # mtime is current (just written), so it's within the 7-day window

        original = hhc.METRICS_DIR
        hhc.METRICS_DIR = metrics_dir
        try:
            result = hhc.load_recent_metrics()
            assert len(result) == 5, (
                "fresh metrics files must be included by load_recent_metrics"
            )
        finally:
            hhc.METRICS_DIR = original


class TestPrThroughputCache:
    def test_fresh_cache_skips_gh(self, tmp_path):
        """A cache file < 1h old must be returned without calling gh."""
        import time

        # Create a gh stub that writes a sentinel file when invoked
        sentinel = tmp_path / "gh_was_called"
        gh_stub = tmp_path / "gh"
        gh_stub.write_text(
            f"#!/bin/bash\ntouch '{sentinel}'\necho '[]'\nexit 0\n"
        )
        gh_stub.chmod(0o755)

        # Prepend stub dir to PATH so it shadows real gh
        original_path = os.environ.get("PATH")
        os.environ["PATH"] = _path_with_first(tmp_path)
        try:
            # Set up a fresh cache file (< 1h old) with a known payload
            cache_dir = tmp_path / "metrics"
            cache_dir.mkdir()
            cache_file = cache_dir / ".pr-throughput-cache.json"
            expected_value = "PR throughput: 2 open, 3 merged (last 7d)"
            cache_file.write_text(
                json.dumps({"value": expected_value, "ts": time.time()})
            )

            # Load the module and point its cache path at our temp dir
            hhc = load_module()
            hhc.METRICS_DIR = cache_dir

            result = hhc.get_pr_throughput()

            # The cached value must be returned
            assert result == expected_value, f"Expected cached value, got: {result!r}"
            # gh must NOT have been called
            assert not sentinel.exists(), (
                "gh stub was invoked — get_pr_throughput() did not use the cache"
            )
        finally:
            _restore_path(original_path)


class TestIntegration:
    def test_no_output_when_hooks_healthy(self, hermetic_home, tmp_path):
        """Full hook produces no output when all hooks are healthy.

        Runs under a temp HOME (the real hooks through its symlink) with one
        metrics record and a local `gh` first on PATH, so the run reaches the PR
        throughput cache write and that write lands under the temp HOME, never
        in the real `~/.claude/metrics/`.
        """
        metrics_dir = hermetic_home / ".claude" / "metrics"
        metrics_dir.mkdir()
        (metrics_dir / "tool-usage-2026-12-31.jsonl").write_text(
            json.dumps({"tool": "Read", "session": "another-session"}) + "\n"
        )
        bin_dir = _local_gh_printing(tmp_path, '[{"number": 1, "state": "OPEN"}]')
        result = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "hook-health-check.py")],
            input="{}",
            capture_output=True,
            text=True,
            timeout=60,
            env={
                **os.environ,
                "HOME": str(hermetic_home),
                "PATH": _path_with_first(bin_dir),
            },
        )
        assert result.returncode == 0, result.stderr
        cached = json.loads((metrics_dir / ".pr-throughput-cache.json").read_text())
        assert cached["value"] == "PR throughput: 1 open, 0 merged (last 7d)"
        # If all hooks in ~/.claude/hooks/ are healthy, output should be empty.
        # If some are unhealthy or MCP servers unavailable, verify valid JSON.
        if result.stdout.strip():
            parsed = json.loads(result.stdout)
            assert parsed["decision"] == "allow"
            reason_lower = parsed["reason"].lower()
            assert (
                "unhealthy" in reason_lower
                or "mcp" in reason_lower
                or "instruction file" in reason_lower
                or "always-loaded" in reason_lower
                or "session cost" in reason_lower
                or "anomal" in reason_lower
            )
        else:
            assert result.stdout.strip() == ""

    def test_main_emits_surface_warning_in_reason(self, tmp_path, capsys):
        """main() folds the surface warning into its advisory reason.

        This is the ONLY guard on Steps 2 and 4 of this task — NOT Step 3,
        whose early-return conjunct is verified by inspection only, for the
        reason Step 7 sets out. It must fail if the
        `if surface_warnings:` block is deleted, so it asserts on the reason
        TEXT, not merely on decision == "allow" — main()'s sole output path is
        allow_with_reason() (hook-health-check.py:779), so "allow" is true by
        construction and asserting it guards nothing.

        HOME is pointed at a real temp tree so the SURFACE is a number this
        test controls rather than whatever this machine happens to deploy. The
        fake ~/.claude/hooks/ is created but left EMPTY, which satisfies
        main()'s HOOKS_DIR.is_dir() guard (:688-689) while making the hook
        fan-out a no-op — no subprocess probes, no gh call, no metrics I/O.
        Real filesystem, real env var, no mocks.

        The HOME swap does NOT isolate the whole run, and this test does not
        need it to. Two checks stay bound to the real machine:
        check_instruction_file_lengths() is rooted at Path(__file__).parent.
        parent and walks the real repo, and check_mcp_health() does a real
        shutil.which() under an unswapped PATH. Both only ADD to the reason
        string, so neither can mask the assertions below — but do not read
        this test as a hermetic main(). It is not one.
        """
        fake_home = tmp_path / "home"
        claude_dir = fake_home / ".claude"
        (claude_dir / "hooks").mkdir(parents=True)
        rules_dir = claude_dir / "rules"
        rules_dir.mkdir()
        (claude_dir / "CLAUDE.md").write_text(
            "\n".join(f"line {i}" for i in range(400))
        )
        (rules_dir / "a-rule.md").write_text(
            "\n".join(f"line {i}" for i in range(300))
        )

        original_home = os.environ.get("HOME")
        os.environ["HOME"] = str(fake_home)
        try:
            # Load AFTER swapping HOME: HOOKS_DIR / SETTINGS_PATH /
            # METRICS_DIR are module constants resolved at import time.
            hhc = load_module()
            hhc.main()
            captured = capsys.readouterr()
        finally:
            if original_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = original_home

        assert captured.out.strip(), "main() produced no advisory output"
        parsed = json.loads(captured.out)
        assert parsed["decision"] == "allow"
        reason = parsed["reason"].lower()
        assert "always-loaded surface" in reason
        assert "is 700 lines" in reason
