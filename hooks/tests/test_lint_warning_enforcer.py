"""Tests for lint-warning-enforcer.py hook."""

import pytest


def _post_bash_event(command: str, stdout: str) -> dict:
    """A PostToolUse Bash event as Claude Code sends it for a command that exited 0."""
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False},
    }


def _context_of(result) -> str:
    """The text the hook hands to the model; fails when the answer has another shape."""
    assert result.parsed is not None, f"expected a JSON answer, got {result.stdout!r}"
    assert set(result.parsed) == {"hookSpecificOutput"}, result.parsed
    specific = result.parsed["hookSpecificOutput"]
    assert set(specific) == {"hookEventName", "additionalContext"}, specific
    assert specific["hookEventName"] == "PostToolUse"
    return specific["additionalContext"]


class TestNonBashTool:
    def test_non_bash_tool_produces_no_output(self, run_hook, make_event):
        event = make_event("Edit", file_path="/src/main.py")
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout.strip() == ""


class TestNonLintCommand:
    def test_ls_command_produces_no_output(self, run_hook):
        """Non-lint Bash command should be silently ignored."""
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"},
            "tool_response": {
                "stdout": "total 42\ndrwxr-xr-x  5 user  staff  160 Mar 26 file.txt",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout.strip() == ""

    def test_git_command_produces_no_output(self, run_hook):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
            "tool_response": {
                "stdout": "On branch main\nnothing to commit",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout.strip() == ""


class TestLintWithWarnings:
    def test_npm_run_lint_with_warnings_triggers_advisory(self, run_hook):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "npm run lint"},
            "tool_response": {
                "stdout": (
                    "src/app.ts(12,5): warning: unused variable 'x'\n"
                    "src/utils.ts(8,3): warning: missing return type\n"
                ),
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        text = _context_of(result)
        assert "Fix all 2 warnings before proceeding." in text
        assert "src/app.ts(12,5): warning: unused variable 'x'" in text

    def test_tsc_with_warnings_triggers_advisory(self, run_hook):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "tsc --noEmit"},
            "tool_response": {
                "stdout": "src/index.ts(5,1): warning: implicit any type\n",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert "src/index.ts(5,1): warning: implicit any type" in _context_of(result)

    def test_cargo_clippy_with_warnings_triggers_advisory(self, run_hook):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "cargo clippy"},
            "tool_response": {
                "stdout": "warning: unused import `std::io`\n",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert "warning: unused import `std::io`" in _context_of(result)


class TestRealisticPostToolUseEvent:
    """The answer to a PostToolUse event with `hook_event_name` and `tool_response`."""

    def test_warning_count_is_given_to_the_model_as_context(self, run_hook):
        event = _post_bash_event("ruff check src/", "src/foo.py: checked\nFound 3 warnings\n")
        result = run_hook("lint-warning-enforcer.py", event)
        text = _context_of(result)
        assert "3 warnings" in text
        assert "Fix all 1 warnings before proceeding." in text

    def test_warning_line_is_given_to_the_model_as_context(self, run_hook):
        event = _post_bash_event("ruff check src/", "warning: unused variable\n")
        result = run_hook("lint-warning-enforcer.py", event)
        assert "Sample warnings:\nwarning: unused variable" in _context_of(result)

    def test_answer_is_the_exact_context_json(self, run_hook):
        event = _post_bash_event("ruff check src/", "warning: unused variable\n")
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.parsed == {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": (
                    "You are a zero-warning engineer. Fix all 1 warnings before proceeding.\n\n"
                    "Sample warnings:\nwarning: unused variable\n\n"
                    "The rationalization 'only warnings, no errors' is a compliance failure, "
                    "not engineering judgment. Do not rationalize warnings as acceptable."
                ),
            }
        }

    @pytest.mark.parametrize(
        "count_line",
        [
            "10 warnings",
            "20 warnings",
            "105 warnings",
            "1 warning",
            "Found 12 warnings",
            "Found 10 warnings",
            # A thousands separator, a colour code and a letter directly in
            # front of the count: each is still a count above zero.
            "1,000 warnings",
            "\x1b[33m3 warnings\x1b[0m",
            "x3 warnings",
        ],
    )
    def test_a_count_above_zero_answers(self, run_hook, count_line):
        event = _post_bash_event("ruff check .", count_line + "\n")
        result = run_hook("lint-warning-enforcer.py", event)
        assert f"Sample warnings:\n{count_line}\n" in _context_of(result)

    @pytest.mark.parametrize(
        "clean_output",
        [
            "Found 0 warnings\n",
            "0 errors, 0 warnings\n",
            "0 warning\n",
            "12 errors, 0 warnings\n",
            "1.0 warnings\n",
        ],
    )
    def test_zero_warnings_is_silent(self, run_hook, clean_output):
        event = _post_bash_event("ruff check .", clean_output)
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout == ""
        assert result.returncode == 0

    def test_a_very_long_warning_line_is_cut_short(self, run_hook):
        event = _post_bash_event("ruff check .", "warning: " + "x" * 100_000 + "\n")
        result = run_hook("lint-warning-enforcer.py", event)
        text = _context_of(result)
        assert len(text) < 1000
        assert "warning: xxx" in text
        sample_line = text.split("Sample warnings:\n")[1].split("\n")[0]
        assert sample_line == "warning: " + "x" * 291 + "…"

    def test_a_line_at_the_length_cap_is_not_cut(self, run_hook):
        line = "warning: " + "x" * 291
        event = _post_bash_event("ruff check .", line + "\n")
        result = run_hook("lint-warning-enforcer.py", event)
        assert f"Sample warnings:\n{line}\n\n" in _context_of(result)

    def test_at_most_five_sample_lines_are_shown(self, run_hook):
        stdout = "".join(f"warning: number {index}\n" for index in range(1, 8))
        event = _post_bash_event("ruff check .", stdout)
        result = run_hook("lint-warning-enforcer.py", event)
        text = _context_of(result)
        assert "warning: number 5\n... and 2 more\n\n" in text
        assert "warning: number 6" not in text


class TestLintCleanOutput:
    def test_eslint_clean_output_no_advisory(self, run_hook):
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "eslint src/"},
            "tool_response": {
                "stdout": "All files pass linting.\n",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout.strip() == ""


class TestExcludedWarningPatterns:
    def test_npm_warn_is_excluded(self, run_hook):
        """npm warn lines should be filtered out as false positives."""
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "npm run build"},
            "tool_response": {
                "stdout": "npm warn deprecated glob@7.2.0\nnpm warn deprecated inflight@1.0.6\nBuild complete.\n",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        # npm warn lines are excluded — should produce no advisory
        assert result.stdout.strip() == ""


class TestToolResultRouting:
    def test_lint_warnings_in_tool_response_trigger_advisory(self, run_hook):
        """Real PostToolUse Bash event shape: tool_response dict (no exit_code) with stdout containing lint warnings."""
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "ruff check src/"},
            "tool_response": {
                "stdout": (
                    "src/foo.py:10:5: warning: invalid escape sequence '\\d'\n"
                    "src/bar.py:22:1: warning: trailing whitespace\n"
                ),
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        text = _context_of(result)
        assert "Fix all 2 warnings before proceeding." in text  # both warning lines counted
        assert "src/bar.py:22:1: warning: trailing whitespace" in text

    def test_empty_tool_response_returns_silently(self, run_hook):
        """Empty / absent tool_response must not raise and must produce no output (fail-open)."""
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "mypy src/"},
            # tool_response is absent — hook must return silently
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout.strip() == ""

    def test_blank_stdout_tool_response_returns_silently(self, run_hook):
        """tool_response with empty stdout must produce no output (fail-open early-out)."""
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "pylint src/"},
            "tool_response": {
                "stdout": "",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
            },
        }
        result = run_hook("lint-warning-enforcer.py", event)
        assert result.stdout.strip() == ""
