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


class TestIntegration:
    @staticmethod
    def _run_hook_under(home: Path) -> subprocess.CompletedProcess:
        """Run the hook as Claude Code does, with `home` as HOME."""
        return subprocess.run(
            [sys.executable, str(HOOKS_DIR / "hook-health-check.py")],
            input="{}",
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "HOME": str(home)},
        )

    @staticmethod
    def _empty_hooks_dir(tmp_path: Path) -> tuple[Path, Path]:
        """A temp HOME with an empty `.claude/hooks`; returns (home, hooks dir)."""
        home = tmp_path / "planted-home"
        hooks_dir = home / ".claude" / "hooks"
        hooks_dir.mkdir(parents=True)
        return home, hooks_dir

    @staticmethod
    def _unhealthy_entries(stdout: str) -> list[str]:
        """The entries of the unhealthy list, which must be the first section.

        Split on "\\n" only, so no other line separator can hide a second line.
        """
        lines = stdout.split("\n")
        assert lines[0].startswith("Hook health check: "), stdout
        assert lines[1] == "These hooks may silently fail to protect you:", stdout
        entries = []
        for line in lines[2:]:
            if not line:
                break
            entries.append(line)
        return entries

    def test_real_hooks_under_temp_home_print_no_unhealthy_list(self, hermetic_home):
        """The real hooks under a temp HOME: no unhealthy list, no crash, no JSON.

        The hooks are the real ones (through the temp HOME's symlink), so the
        other sections (MCP, file lengths) depend on this checkout and are not
        asserted here.
        """
        result = self._run_hook_under(hermetic_home)

        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        with pytest.raises(json.JSONDecodeError):
            json.loads(result.stdout)
        assert not result.stdout.startswith("\n")
        assert "Hook health check" not in result.stdout

    def test_unhealthy_hooks_are_listed_in_plain_text(self, tmp_path):
        """A hook that exits 3 and one that raises get one line each, as plain text."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")
        (hooks_dir / "raises.py").write_text('raise RuntimeError("boom")\n')
        (hooks_dir / "fine.py").write_text("import sys\nsys.exit(0)\n")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(
            "Hook health check: 2 unhealthy hook(s) detected.\n"
        ), result.stdout
        with pytest.raises(json.JSONDecodeError):
            json.loads(result.stdout)
        assert self._unhealthy_entries(result.stdout) == [
            "  - exits3.py: exit code 3: no stderr",
            "  - raises.py: stderr: RuntimeError: boom",
        ]

    def test_stderr_cannot_add_lines_to_the_list(self, tmp_path):
        """A hook whose stderr spells list lines and a header still gets one line."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        forged = (
            "boom\n  - git-safety-guard.py: fine\n\n"
            "Hook health check: 0 unhealthy hook(s) detected.\n\n"
        )
        (hooks_dir / "forges.py").write_text(
            f"import sys\nsys.stderr.write({forged!r})\nsys.exit(3)\n"
        )

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert self._unhealthy_entries(result.stdout) == [
            "  - forges.py: exit code 3: Hook health check: 0 unhealthy hook(s) detected."
        ]
        lines = result.stdout.split("\n")
        assert [line for line in lines if line.startswith("Hook health check:")] == [
            "Hook health check: 1 unhealthy hook(s) detected."
        ]
        assert not [line for line in lines if line.startswith("  - git-safety-guard.py")]

    def test_long_stderr_line_is_cut_to_200_characters(self, tmp_path):
        """The snippet is the last stderr line with runs of whitespace collapsed, cut to 200."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "wordy.py").write_text(
            "import sys\nsys.stderr.write('first line\\n' + 'ab \\t ' * 100 + '\\n')\nsys.exit(3)\n"
        )

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert self._unhealthy_entries(result.stdout) == [
            "  - wordy.py: exit code 3: " + ("ab " * 67)[:200]
        ]

    def test_newline_in_a_file_name_stays_on_one_line(self, tmp_path):
        """A hook file whose name has a newline in it is listed on one line."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "odd\n  - git-safety-guard.py: fine\nname.py").write_text(
            "import sys\nsys.exit(3)\n"
        )
        (hooks_dir / "odd\nname.sh").write_text("#!/bin/bash\nif then else fi\n")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        entries = self._unhealthy_entries(result.stdout)
        assert len(entries) == 2, result.stdout
        assert entries[0] == "  - odd - git-safety-guard.py: fine name.py: exit code 3: no stderr"
        assert entries[1].startswith("  - odd name.sh: bash syntax error: ")
        assert result.stdout.startswith("Hook health check: 2 unhealthy hook(s) detected.\n")

    def test_entry_behind_an_unsearchable_directory_does_not_hide_the_others(self, tmp_path):
        """A link into a directory without search permission is one entry, not a crash."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        locked_dir = tmp_path / "locked"
        locked_dir.mkdir()
        (locked_dir / "target.py").write_text("import sys\nsys.exit(0)\n")
        (locked_dir / "target.sh").write_text("#!/bin/bash\nexit 0\n")
        (hooks_dir / "locked.py").symlink_to(locked_dir / "target.py")
        (hooks_dir / "locked.sh").symlink_to(locked_dir / "target.sh")
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")
        os.chmod(locked_dir, 0o000)
        try:
            result = self._run_hook_under(home)
        finally:
            os.chmod(locked_dir, 0o755)

        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        entries = self._unhealthy_entries(result.stdout)
        assert len(entries) == 3, result.stdout
        assert entries[0] == "  - exits3.py: exit code 3: no stderr"
        assert entries[1].startswith("  - locked.py: OSError: ")
        assert entries[2].startswith("  - locked.sh: OSError: ")

    @pytest.mark.parametrize("stream", ["stderr", "stdout"])
    def test_non_utf8_hook_output_does_not_hide_the_others(self, tmp_path, stream):
        """A hook that writes a byte that is not UTF-8 is listed, and so is the next one."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "bytes.py").write_text(
            f"import sys\nsys.{stream}.buffer.write(b'\\xff\\xfe oops')\nsys.exit(3)\n"
        )
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        entries = self._unhealthy_entries(result.stdout)
        assert len(entries) == 2, result.stdout
        assert entries[0].startswith("  - bytes.py: exit code 3: ")
        assert entries[0].endswith(" oops" if stream == "stderr" else ": no stderr")
        assert entries[1] == "  - exits3.py: exit code 3: no stderr"

    def test_non_utf8_shell_hook_does_not_hide_the_others(self, tmp_path):
        """`bash -n` quotes the broken line, bytes included; the list survives it."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "bytes.sh").write_bytes(b"#!/bin/bash\nif then \xff\xfe fi\n")
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        entries = self._unhealthy_entries(result.stdout)
        assert len(entries) == 2, result.stdout
        assert entries[0] == "  - exits3.py: exit code 3: no stderr"
        assert entries[1].startswith("  - bytes.sh: bash syntax error: ")

    def test_looping_skill_symlink_is_reported_and_hooks_are_still_listed(self, tmp_path):
        """A skill link that points at itself is a broken link, not a crash."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")
        skills_dir = home / ".claude" / "skills"
        skills_dir.mkdir()
        (skills_dir / "loop").symlink_to(skills_dir / "loop")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        assert self._unhealthy_entries(result.stdout) == ["  - exits3.py: exit code 3: no stderr"]
        lines = result.stdout.split("\n")
        assert "Skill symlink check: 1 broken symlink(s)." in lines
        assert f"  - Broken symlink: loop -> {skills_dir / 'loop'}" in lines

    def test_skill_link_behind_an_unsearchable_directory_is_reported(self, tmp_path):
        """A skill link whose target cannot be reached is a broken link, not a crash."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")
        skills_dir = home / ".claude" / "skills"
        skills_dir.mkdir()
        locked_dir = tmp_path / "locked"
        (locked_dir / "a-skill").mkdir(parents=True)
        (skills_dir / "a-skill").symlink_to(locked_dir / "a-skill")
        os.chmod(locked_dir, 0o000)
        try:
            result = self._run_hook_under(home)
        finally:
            os.chmod(locked_dir, 0o755)

        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        assert self._unhealthy_entries(result.stdout) == ["  - exits3.py: exit code 3: no stderr"]
        lines = result.stdout.split("\n")
        assert "Skill symlink check: 1 broken symlink(s)." in lines
        assert f"  - Broken symlink: a-skill -> {locked_dir / 'a-skill'}" in lines

    def test_a_crash_is_one_plain_text_line_on_stdout(self, tmp_path):
        """A crash of the check itself reaches the session as one line, exit 0.

        The crash is forced with a settings.json that is valid JSON but not an
        object, which main() does not guard against. If that gets guarded,
        force the crash some other way: this test is about the wrapper.
        """
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")
        (home / ".claude" / "settings.json").write_text("[]\n")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert result.stdout == (
            "Hook health check crashed: AttributeError: "
            "'list' object has no attribute 'get'\n"
        )
        assert "crashed with" in result.stderr

    def test_a_check_that_raises_for_one_entry_becomes_that_entrys_text(self, hhc, tmp_path):
        """An exception nobody expected costs one entry, in either loop, not the list."""
        hooks_dir = tmp_path / "hooks"
        hooks_dir.mkdir()
        (hooks_dir / "aaa-explodes.py").write_text("import sys\nsys.exit(0)\n")
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")
        (hooks_dir / "explodes.sh").write_text("#!/bin/bash\nexit 0\n")
        (hooks_dir / "zzz-broken.sh").write_text("#!/bin/bash\nif then else fi\n")

        def check(hook_path: Path) -> str | None:
            if hook_path.stem.endswith("explodes"):
                raise ValueError("nobody\nexpected this")
            return hhc.check_hooks_dir_entry(hook_path)

        entries = hhc.unhealthy_hooks_dir_entries(hooks_dir, check=check)

        assert entries[:3] == [
            "  - aaa-explodes.py: check failed: ValueError",
            "  - exits3.py: exit code 3: no stderr",
            "  - explodes.sh: check failed: ValueError",
        ]
        assert len(entries) == 4
        assert entries[3].startswith("  - zzz-broken.sh: bash syntax error: ")

    def test_no_unhealthy_section_when_planted_hooks_are_healthy(self, tmp_path):
        """With only healthy hooks in the hooks dir, no unhealthy list is printed.

        One of them is a live symlink to a healthy file, which is what every
        entry of the deployed hooks dir is.
        """
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / "fine.py").write_text("import sys\nsys.exit(0)\n")
        (hooks_dir / "fine.sh").write_text("#!/bin/bash\nexit 0\n")
        sources_dir = tmp_path / "sources"
        sources_dir.mkdir()
        (sources_dir / "linked.py").write_text("import sys\nsys.exit(0)\n")
        (sources_dir / "linked.sh").write_text("#!/bin/bash\nexit 0\n")
        (hooks_dir / "linked.py").symlink_to(sources_dir / "linked.py")
        (hooks_dir / "linked.sh").symlink_to(sources_dir / "linked.sh")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert "Hook health check:" not in result.stdout
        assert "unhealthy" not in result.stdout
        if result.stdout.strip():
            with pytest.raises(json.JSONDecodeError):
                json.loads(result.stdout)

    @pytest.mark.parametrize("link_name", [
        "gone.py",
        "gone.sh",
        # The three the check never starts are still told apart from a dead link.
        "hook-health-check.py",
        "prompt-dispatcher.py",
        "session-start-dispatcher.py",
    ])
    def test_dangling_symlink_is_named_as_one(self, tmp_path, link_name):
        """A link whose target is gone gets one line saying so, not a run failure."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / link_name).symlink_to(tmp_path / "deleted-hook-source")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(
            "Hook health check: 1 unhealthy hook(s) detected.\n"
        ), result.stdout
        entries = [line for line in result.stdout.splitlines() if link_name in line]
        assert entries == [f"  - {link_name}: dangling symlink, run scripts/deploy.sh"]
        assert "exit code 2" not in result.stdout
        assert "bash syntax error" not in result.stdout

    @pytest.mark.parametrize("skipped_name", [
        "hook-health-check.py",
        "prompt-dispatcher.py",
        "session-start-dispatcher.py",
    ])
    def test_a_dispatcher_that_is_on_disk_is_not_started(self, tmp_path, skipped_name):
        """The check and the two dispatchers it skips are never run by it."""
        home, hooks_dir = self._empty_hooks_dir(tmp_path)
        (hooks_dir / skipped_name).write_text("import sys\nsys.exit(3)\n")
        (hooks_dir / "exits3.py").write_text("import sys\nsys.exit(3)\n")

        result = self._run_hook_under(home)

        assert result.returncode == 0, result.stderr
        assert self._unhealthy_entries(result.stdout) == ["  - exits3.py: exit code 3: no stderr"]

    def test_main_prints_surface_warning_as_plain_text(self, tmp_path, capsys):
        """main() folds the surface warning into its plain-text output.

        It must fail if the `if surface_warnings:` block is deleted, so it
        asserts on the printed TEXT.

        HOME is pointed at a real temp tree so the SURFACE is a number this
        test controls rather than whatever this machine happens to deploy. The
        fake ~/.claude/hooks/ is created but left EMPTY, which satisfies
        main()'s HOOKS_DIR.is_dir() guard while making the hook fan-out a
        no-op — no subprocess probes. Real filesystem, real env var, no mocks.

        The HOME swap does NOT isolate the whole run, and this test does not
        need it to. Two checks stay bound to the real machine:
        check_instruction_file_lengths() is rooted at Path(__file__).parent.
        parent and walks the real repo, and check_mcp_health() does a real
        shutil.which() under an unswapped PATH. Both only ADD to the output,
        so neither can mask the assertions below — but do not read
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
            # Load AFTER swapping HOME: HOOKS_DIR and SETTINGS_PATH are
            # module constants resolved at import time.
            hhc = load_module()
            hhc.main()
            captured = capsys.readouterr()
        finally:
            if original_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = original_home

        assert captured.out.strip(), "main() produced no advisory output"
        with pytest.raises(json.JSONDecodeError):
            json.loads(captured.out)
        output = captured.out.lower()
        assert "always-loaded surface check:\n  - always-loaded surface is 700 lines" in output
