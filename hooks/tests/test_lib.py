"""Tests for hooks/_lib/ utilities using subprocess invocation."""

import hashlib
import json
import os
import re
import shutil
import site
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from .conftest import (
    CODESIGHT_TEST_REPO,
    RUN_TMPDIR_PREFIX,
    RUN_TMPDIR_SUFFIX_PATTERN,
    SESSION_STATE_DIR,
    LogPosition,
    lines_leaked_into_logs,
    log_positions,
    remove_basetemps_of_dead_processes,
    remove_run_tmpdirs_of_dead_runs,
    remove_session_state_files,
    session_state_key,
    tripwire_markers,
)


HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/

# The two `child_only_*` functions below are test bodies for child pytest runs
# that select them with `-o python_functions=child_only_*`. No normal run
# collects them, so an ambient TRIPWIRE_TEST_LOG cannot make the suite write
# anywhere.
CHILD_ONLY_PATTERN = "child_only_*"


def child_only_appends_a_line_to_the_watched_log():
    """Writer for the end-to-end tripwire test."""
    if os.environ["TRIPWIRE_TEST_LINE_KIND"] == "names-the-run":
        line = f"written by session {os.environ['CLAUDE_CODE_SESSION_ID']}"
    else:
        line = "an unrelated live-session line"
    with Path(os.environ["TRIPWIRE_TEST_LOG"]).open("a") as handle:
        handle.write(f"{line}\n")


def child_only_leaves_a_locked_dir_in_its_tmpdir():
    """Leaves something in the run's TMPDIR that the run's teardown cannot remove."""
    locked = Path(tempfile.gettempdir()) / "locked"
    locked.mkdir()
    (locked / "file.txt").write_text("cannot be unlinked")
    locked.chmod(0o555)  # entries of a read-only dir cannot be unlinked
    print(f"CHILD_TMPDIR={tempfile.gettempdir()}")


def _pid_of_a_finished_process() -> int:
    """A pid that belonged to a process which has already exited."""
    finished = subprocess.Popen([sys.executable, "-c", "pass"])
    finished.wait()
    return finished.pid


def run_python(code: str, stdin_data: str = "") -> subprocess.CompletedProcess:
    """Run a Python snippet with the hooks dir on sys.path."""
    full_code = f"import sys; sys.path.insert(0, {str(HOOKS_DIR)!r})\n{code}"
    return subprocess.run(
        ["python3", "-c", full_code],
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=10,
    )


# ---------------------------------------------------------------------------
# parse_event
# ---------------------------------------------------------------------------

class TestParseEvent:
    def test_valid_json(self):
        event = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
        result = run_python(
            "from _lib.event import parse_event; import json; print(json.dumps(parse_event()))",
            stdin_data=json.dumps(event),
        )
        assert result.returncode == 0
        parsed = json.loads(result.stdout)
        assert parsed["tool_name"] == "Bash"

    def test_invalid_json(self):
        result = run_python(
            "from _lib.event import parse_event; import json; print(json.dumps(parse_event()))",
            stdin_data="not json at all",
        )
        assert result.returncode == 0
        parsed = json.loads(result.stdout)
        assert parsed == {}

    def test_empty_string(self):
        result = run_python(
            "from _lib.event import parse_event; import json; print(json.dumps(parse_event()))",
            stdin_data="",
        )
        assert result.returncode == 0
        parsed = json.loads(result.stdout)
        assert parsed == {}


# ---------------------------------------------------------------------------
# is_post_tool_use
# ---------------------------------------------------------------------------

class TestIsPostToolUse:
    @pytest.mark.parametrize(
        ("event", "expected"),
        [
            ({"hook_event_name": "PostToolUse", "tool_response": {}}, True),
            ({"hook_event_name": "PostToolUse"}, True),
            # The name wins: a PreToolUse event with a stray result key stays Pre.
            ({"hook_event_name": "PreToolUse", "tool_response": {}}, False),
            ({"hook_event_name": "PreToolUse"}, False),
            # No name (hand-built or older payload): any result key says Post.
            ({"tool_response": {}}, True),
            ({"tool_result": "done"}, True),
            ({"tool_output": "done"}, True),
            ({"tool_name": "Bash", "tool_input": {"command": "ls"}}, False),
            ({}, False),
        ],
    )
    def test_truth_table(self, event, expected):
        result = run_python(
            "import json, sys\n"
            "from _lib import is_post_tool_use\n"
            "print(json.dumps(is_post_tool_use(json.loads(sys.stdin.read()))))",
            stdin_data=json.dumps(event),
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is expected


# ---------------------------------------------------------------------------
# get_state_file
# ---------------------------------------------------------------------------

class TestGetStateFile:
    def test_returns_session_specific_path(self):
        session_id = f"test-{uuid.uuid4().hex[:8]}"
        result = run_python(
            "import os\n"
            # Clear higher-priority vars so CLAUDE_SESSION_ID is the winner
            "os.environ.pop('CLAUDE_CODE_SESSION_ID', None)\n"
            f"os.environ['CLAUDE_SESSION_ID'] = {session_id!r}\n"
            "from _lib.state import get_state_file; print(get_state_file('prefix'))",
        )
        assert result.returncode == 0
        path = result.stdout.strip()
        session_hash = hashlib.sha256(session_id.encode()).hexdigest()[:12]
        assert f"prefix-{session_hash}" in path
        assert path.startswith("/tmp/")


# ---------------------------------------------------------------------------
# load_state
# ---------------------------------------------------------------------------

class TestLoadSaveState:
    def test_missing_file(self, tmp_path):
        missing = tmp_path / "nonexistent.json"
        result = run_python(
            f"from _lib.state import load_state; from pathlib import Path; "
            f"print(load_state(Path({str(missing)!r})))",
        )
        assert result.returncode == 0
        assert "{}" in result.stdout

    def test_valid_file(self, tmp_path):
        state_file = tmp_path / "state.json"
        state_file.write_text(json.dumps({"key": "value"}))
        result = run_python(
            f"from _lib.state import load_state; from pathlib import Path; import json; "
            f"print(json.dumps(load_state(Path({str(state_file)!r}))))",
        )
        assert result.returncode == 0
        parsed = json.loads(result.stdout)
        assert parsed["key"] == "value"

    def test_corrupt_file(self, tmp_path):
        state_file = tmp_path / "corrupt.json"
        state_file.write_text("not valid json {{{")
        result = run_python(
            f"from _lib.state import load_state; from pathlib import Path; "
            f"print(load_state(Path({str(state_file)!r})))",
        )
        assert result.returncode == 0
        assert "{}" in result.stdout

    def test_unlocked_write_and_uncalled_helpers_are_gone(self):
        # Arrange
        code = (
            "import importlib.util\n"
            "import _lib\n"
            "import _lib.state as s\n"
            "print([n for n in ('save_state', 'is_stale') if hasattr(s, n)])\n"
            "names = ('save_state', 'is_recently_clean', 'mark_clean')\n"
            "print([n for n in names if hasattr(_lib, n) or n in _lib.__all__])\n"
            "print(importlib.util.find_spec('_lib.suppression') is None)\n"
            "print(all(callable(getattr(_lib, n)) for n in ('load_state', 'get_state_file')))\n"
            "print(callable(s.update_state))\n"
        )
        # Act
        result = run_python(code)
        # Assert
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == ["[]", "[]", "True", "True", "True"]


# ---------------------------------------------------------------------------
# extract_git_command
# ---------------------------------------------------------------------------

class TestExtractGitCommand:
    def test_git_commit(self):
        result = run_python(
            'from _lib.git import extract_git_command; '
            'print(extract_git_command("git commit -m \\"foo\\""))',
        )
        assert result.stdout.strip() == "commit"

    def test_not_git_command(self):
        result = run_python(
            'from _lib.git import extract_git_command; '
            'print(extract_git_command("ls -la"))',
        )
        assert result.stdout.strip() == "None"

    def test_git_push(self):
        result = run_python(
            'from _lib.git import extract_git_command; '
            'print(extract_git_command("git push origin main"))',
        )
        assert result.stdout.strip() == "push"

    @pytest.mark.parametrize("command,expected", [
        ("git -C /abs/repo commit -m x", "commit"),
        ("git -c user.name=agent commit -m x", "commit"),
        ("git --work-tree /abs/repo status", "status"),
        ("git --git-dir=/abs/repo/.git push origin main", "push"),
        ("git --no-pager log --oneline", "log"),
    ])
    def test_global_option_does_not_shadow_subcommand(self, command, expected):
        """A git global option between `git` and the subcommand is not the subcommand.

        The old "first non-dash token" rule returned the option's VALUE
        (`/abs/repo`, `user.name=agent`) instead of the subcommand.
        """
        result = run_python(
            'from _lib.git import extract_git_command; '
            f'print(extract_git_command({command!r}))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected

    def test_bare_git_has_no_subcommand(self):
        result = run_python(
            'from _lib.git import extract_git_command; '
            'print(extract_git_command("git"))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "None"


# ---------------------------------------------------------------------------
# is_broad_add
# ---------------------------------------------------------------------------

class TestIsBroadAdd:
    @pytest.mark.parametrize("cmd", [
        "git add -A",
        "git add --all",
        "git add .",
    ])
    def test_broad_add_detected(self, cmd):
        result = run_python(
            f'from _lib.git import is_broad_add; print(is_broad_add({cmd!r}))',
        )
        assert result.stdout.strip() == "True"

    def test_specific_file_not_broad(self):
        result = run_python(
            'from _lib.git import is_broad_add; '
            'print(is_broad_add("git add src/main.py"))',
        )
        assert result.stdout.strip() == "False"

    @pytest.mark.parametrize("cmd,expected", [
        ("git status && git add -A", True),
        ("git add -u", True),
        ("git add --update", True),
        ("git add -Av", True),
        ("git add -nu", True),
        ("git stage -A", True),
        ("git add ./", True),
        ("git add '*'", True),
        ("git add :/", True),
        ("git add -- -A", True),
        ("git status\ngit add .", True),
        ("(git add -A)", True),
        ("git add src/a.py tests/test_a.py", False),
        ("git add -p src/a.py", False),
        ("git add -- src/a.py", False),
        ("git add 'a b.py' c.py", False),
        ("git commit -m 'git add -A'", False),
        ("echo git add -A", False),
    ])
    def test_broad_add_truth_table(self, cmd, expected):
        assert _git_lib(f"git.is_broad_add({cmd!r})") is expected

    @pytest.mark.parametrize("cmd,expected", [
        # git takes any unambiguous prefix of a long option.
        ("git add --al", True),
        ("git add --upd", True),
        ("git add --updat src/", True),
        # `--no-ignore-removal` is another name for `--all`.
        ("git add --no-ignore-removal", True),
        ("git add --no-ignore-r", True),
        ("git stage --al", True),
        ("git status && git add --upd", True),
        # Prefixes git itself refuses as ambiguous: refused here too.
        ("git add --a", True),
        ("git add --u", True),
        ("git add --no-i", True),
        # Other long options, and the two that turn `--all` off.
        ("git add --verbose file.py", False),
        ("git add --patch", False),
        ("git add --dry-run src/a.py", False),
        ("git add --force src/a.py", False),
        ("git add --intent-to-add src/a.py", False),
        ("git add --ignore-errors src/a.py", False),
        ("git add --no-ignore-errors src/a.py", False),
        ("git add --no-all src/a.py", False),
        ("git add --ignore-removal src/a.py", False),
        ("git add --renormalize src/a.py", False),
        ("git add --chmod=+x src/a.py", False),
    ])
    def test_abbreviated_long_options_are_read_as_git_reads_them(self, cmd, expected):
        assert _git_lib(f"git.is_broad_add({cmd!r})") is expected

    @pytest.mark.parametrize("cmd,expected", [
        ("git add ./.", True),
        ("git add ././", True),
        ("git add ..", True),
        ("git add ../", True),
        ("git add -- ./.", True),
        ("git add ./src/a.py", False),
        ("git add ../sibling/a.py", False),
        ("git add .gitignore", False),
        ("git add .github/workflows/ci.yml", False),
    ])
    def test_a_path_made_only_of_dots_and_slashes_is_the_whole_tree(self, cmd, expected):
        assert _git_lib(f"git.is_broad_add({cmd!r})") is expected


def _git_lib(expression: str):
    """Evaluate *expression* against the real `_lib.git` in a child; return its JSON value."""
    result = run_python(
        "import json\n"
        "from _lib import git\n"
        f"print(json.dumps({expression}))\n"
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


class TestTokenizeChecked:
    def test_balanced_command_tokenises_and_reports_ok(self):
        assert _git_lib("git.tokenize_checked('git add \"a b.py\" c.py')") == [
            ["git", "add", "a b.py", "c.py"], True,
        ]

    def test_unbalanced_quote_gives_whitespace_tokens_and_reports_failure(self):
        assert _git_lib("git.tokenize_checked('git add \".env')") == [
            ["git", "add", '".env'], False,
        ]

    def test_non_string_gives_no_tokens_and_reports_failure(self):
        assert _git_lib("git.tokenize_checked(None)") == [[], False]

    def test_private_tokenizer_returns_the_same_tokens(self):
        command = "git add f&&git commit -m 'a;b'"
        assert _git_lib(f"git._tokenize({command!r})") == _git_lib(
            f"git.tokenize_checked({command!r})[0]"
        )

    @pytest.mark.parametrize("command,expected", [
        ('git add ".env', True),
        ("git add 'secrets.pem", True),
        ('echo "unbalanced', True),
        ("git add .env", False),
        ("", False),
    ])
    def test_git_parse_failed(self, command, expected):
        assert _git_lib(f"git.git_parse_failed({command!r})") is expected

    @pytest.mark.parametrize("command,expected", [
        ('git add ".env', True),
        ('git status && git add ".', True),
        ('git stage "x', True),
        ('x=$(git add ".env)', True),
        ('echo "unbalanced', False),
        # A separator between `git` and `add` means they are different commands.
        ('git status; echo "add', False),
        ('git status\necho "add', False),
        ('echo "gitadd', False),
    ])
    def test_mentions_git_staging(self, command, expected):
        assert _git_lib(f"git.mentions_git_staging({command!r})") is expected


class TestMultiLineAndGroupedInvocations:
    def test_second_line_is_its_own_invocation(self):
        """The first invocation's args stop at the newline."""
        assert _git_lib("git.git_invocations('git status --short\\ngit add -A')") == [
            ["status", ["--short"]], ["add", ["-A"]],
        ]

    def test_newline_inside_quotes_does_not_split(self):
        command = 'git commit -m "fix: x\ngit add -A"'
        assert _git_lib(f"git.git_invocations({command!r})") == [
            ["commit", ["-m", "fix: x\ngit add -A"]],
        ]

    def test_backslash_newline_joins_the_lines(self):
        command = "git add src/a.py \\\ntests/test_a.py"
        assert _git_lib(f"git.git_invocations({command!r})") == [
            ["add", ["src/a.py", "tests/test_a.py"]],
        ]

    def test_crlf_line_ending_still_splits(self):
        subcommands = _git_lib("sorted(git.git_subcommands('git status\\r\\ngit add -A'))")
        assert subcommands == ["add", "status"]

    @pytest.mark.parametrize("command", [
        "(git add .env)",
        "( git add .env)",
        # Two nested subshells. (`((git add .env))` with no space is arithmetic
        # to the shell: nothing in it runs, and it is stepped over.)
        "((git add .env) )",
        "{ git add .env; }",
        "`git add .env`",
        "$(git add .env)",
        "<(git add .env)",
        "echo $(git add .env)",
        "git add .env; echo x",
        "git add .env;echo x",
        "if true; then git add .env; fi",
        "(/usr/bin/git add .env)",
    ])
    def test_grouped_add_yields_the_bare_path(self, command):
        assert _git_lib(f"git.extract_file_paths({command!r})") == [".env"]

    def test_backtick_wrapped_subcommand_loses_its_closing_backtick(self):
        assert _git_lib("git.git_invocations('`git status`')") == [["status", []]]

    def test_substitution_inside_an_add_is_seen_as_both_commands(self):
        command = "git add $(git ls-files -m)"
        assert _git_lib(f"sorted(git.git_subcommands({command!r}))") == ["add", "ls-files"]

    @pytest.mark.parametrize("command", [
        'echo "(git add .env)"',
        "echo '$(git add .env)'",
        "echo git add .env",
    ])
    def test_quoted_or_argument_mention_is_not_an_invocation(self, command):
        assert _git_lib(f"git.git_invocations({command!r})") == []

    def test_substitution_as_global_option_value_is_one_value(self):
        """`-C $(pwd)`: the whole substitution is the option's value, quoted or not."""
        assert _git_lib("git.git_invocations('git -C $(pwd) add src/a.py')") == [
            ["add", ["src/a.py"]],
        ]
        assert _git_lib("git.git_global_target_dir('git -C $(pwd) add src/a.py')") == "$(pwd)"
        assert _git_lib("git.git_invocations('git -C \"$(pwd)\" status')") == [["status", []]]

    def test_substitution_inside_a_global_option_value_is_also_reported(self):
        command = "git -C $(git rev-parse --show-toplevel) add .env"
        assert _git_lib(f"git.git_invocations({command!r})") == [
            ["add", [".env"]], ["rev-parse", ["--show-toplevel"]],
        ]

    @pytest.mark.parametrize("command,expected", [
        ("x=$(git add .env)", [["add", [".env"]]]),
        ("x=`git add -A`", [["add", ["-A"]]]),
        ('echo "$(git add -A)"', [["add", ["-A"]]]),
        ("echo $( git add -A )", [["add", ["-A"]]]),
        ("` git add .env`", [["add", [".env"]]]),
        ('echo "a $(echo "$(git add -A)") b"', [["add", ["-A"]]]),
        ("echo '$(git add -A)'", []),
        ("echo $((1 << 2))\ngit add -A", [["add", ["-A"]]]),
    ])
    def test_substitution_anywhere_in_a_word_is_an_invocation(self, command, expected):
        assert _git_lib(f"git.git_invocations({command!r})") == expected

    def test_quoted_heredoc_message_is_still_one_argument(self):
        """`-m "$(cat <<'EOF' ... EOF)"` keeps its exact text as the single -m value."""
        message = "$(cat <<'EOF'\nfix: x\n\nDon't `git add -A`.\nEOF\n)"
        command = f'git commit -m "{message}"'
        assert _git_lib(f"git.git_invocations({command!r})") == [["commit", ["-m", message]]]

    @pytest.mark.parametrize("command,expected", [
        ("git add a.py 2>&1", ["a.py"]),
        ("git add a.py > /dev/null 2>&1", ["a.py"]),
        ("git add a.py &>/dev/null .env", ["a.py", ".env"]),
        ("git add a.py >>log.txt b.py", ["a.py", "b.py"]),
        ("git add a.py 2>&1 | tee out.pem", ["a.py"]),
        ("git add a.py & git add b.py", ["a.py", "b.py"]),
    ])
    def test_redirections_are_not_arguments(self, command, expected):
        assert _git_lib(f"git.extract_file_paths({command!r})") == expected

    @pytest.mark.parametrize("command,expected", [
        ("cat <<EOF > notes.md\ngit add -A\nEOF", []),
        ("cat <<'EOF'\ngit push\nEOF\ngit status", ["status"]),
        ("cat <<-EOF\n\tgit push\n\tEOF\ngit status", ["status"]),
        ("cat <<A <<B\ngit push\nA\ngit merge x\nB\ngit status", ["status"]),
        ("cat <<EOF > n.txt && git fetch\ngit push\nEOF", ["fetch"]),
        ("cat <<EOF\ngit push", []),
        ("bash <<'EOF'\ngit push\nEOF", ["push"]),
        ("sudo /bin/bash -s <<EOF\ngit push\nEOF", ["push"]),
        ("cat <<EOF | sh\ngit push\nEOF", ["push"]),
        ("cat <<< EOF\ngit push", ["push"]),
        ("echo '<<EOF'\ngit push\nEOF", ["push"]),
        ('x="$(cat <<EOF\ngit push\nEOF)"\ngit status', ["status"]),
    ])
    def test_heredoc_body_is_data_unless_a_shell_reads_it(self, command, expected):
        assert _git_lib(f"[sub for sub, _ in git.git_invocations({command!r})]") == expected

    def test_heredoc_body_is_not_a_staging_mention(self):
        command = "cat <<'EOF' > notes.md\ndon't run git add here\nEOF"
        assert _git_lib(f"git.git_parse_failed({command!r})") is False
        assert _git_lib(f"git.mentions_git_staging({command!r})") is False

    def test_splitter_returns_a_non_string_unchanged(self):
        assert _git_lib("git._split_glued_separators(None)") is None


class TestTokenCache:
    def test_results_are_fresh_lists_on_every_call(self):
        """The tokens are cached; a caller that mutates its result must not see it again."""
        code = (
            "from _lib import git\n"
            "command = 'git add a.py && git commit -m x'\n"
            "tokens, ok = git.tokenize_checked(command)\n"
            "tokens.clear()\n"
            "private = git._tokenize(command)\n"
            "private.append('extra')\n"
            "invocations = git.git_invocations(command)\n"
            "invocations[0][1].append('-A')\n"
            "invocations.clear()\n"
            "assert git.tokenize_checked(command) == "
            "(['git', 'add', 'a.py', '&&', 'git', 'commit', '-m', 'x'], True)\n"
            "assert git._tokenize(command) == git.tokenize_checked(command)[0]\n"
            "assert git.git_invocations(command) == "
            "[('add', ['a.py']), ('commit', ['-m', 'x'])]\n"
            "assert git.is_broad_add(command) is False\n"
            "print('ok')\n"
        )
        result = run_python(code)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "ok"

    def test_cache_does_not_mix_up_commands(self):
        code = (
            "from _lib import git\n"
            "commands = [f'git add file{n}.py' for n in range(20)]\n"
            "for _ in range(2):\n"
            "    for n, command in enumerate(commands):\n"
            "        assert git.extract_file_paths(command) == [f'file{n}.py']\n"
            "print('ok')\n"
        )
        result = run_python(code)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "ok"


class TestScanOfCommentsArithmeticAndHeredocBodies:
    @pytest.mark.parametrize("command,expected", [
        ("# a << b\ngit add -A", [["add", ["-A"]]]),
        ("git add app.py # see a << b\ngit add -A", [["add", ["app.py"]], ["add", ["-A"]]]),
        ("git add app.py # git add -A", [["add", ["app.py"]]]),
        ("git add app.py # .env", [["add", ["app.py"]]]),
        ("git add a#b.py", [["add", ["a#b.py"]]]),
        ("git add 'a#b.py' '# c'", [["add", ["a#b.py", "# c"]]]),
        ("echo $# ; git add a.py", [["add", ["a.py"]]]),
        ("echo ${#x} ; git add a.py", [["add", ["a.py"]]]),
        ("x=$(echo hi # note\n)\ngit add a.py", [["add", ["a.py"]]]),
        ("(( x << 2 ))\ngit add -A", [["add", ["-A"]]]),
        ("(( x <<= 2 ))\ngit add -A", [["add", ["-A"]]]),
        ("echo $(( (1+(2)) << 3 ))\ngit add -A", [["add", ["-A"]]]),
        ("echo $[1<<2]\ngit add -A", [["add", ["-A"]]]),
        # `$((` that does not close with `))` is a command substitution of a subshell.
        ("echo $((git add -A) )", [["add", ["-A", ")"]]]),
        # The closing `)` of a process substitution stays as a standalone token.
        ("cat < <(git add -A)", [["add", ["-A", ")"]]]),
        ("echo x > >(git add -A)", [["add", ["-A", ")"]]]),
        ("cat <<EOF\n$(git add .env)\nEOF", [["add", [".env"]]]),
        ("cat <<EOF\n`git add -A`\nEOF", [["add", ["-A"]]]),
        ("cat <<EOF\n$(git add -A)\nEOF\ngit status", [["status", []], ["add", ["-A"]]]),
        ("cat <<'EOF'\n$(git add -A)\nEOF", []),
        ("cat <<\\EOF\n`git add -A`\nEOF", []),
        ("cat <<EOF\n\\$(git add -A) and \\`git add -A\\`\nEOF", []),
        ("cat <<EOF\ncosts $((2 << 3)) and git add -A\nEOF", []),
    ])
    def test_invocations(self, command, expected):
        assert _git_lib(f"git.git_invocations({command!r})") == expected

    @pytest.mark.parametrize("command", [
        "# Don't stage everything\ngit add app.py",
        "git add app.py # don't forget",
        "cat <<EOF\nIt's $(date) today\nEOF\ngit add app.py",
        # An unterminated substitution in a data body is the body's problem, not the command's.
        "cat <<EOF\nopen $( paren and git add here\nEOF",
    ])
    def test_apostrophe_in_a_comment_or_data_body_is_not_a_parse_failure(self, command):
        assert _git_lib(f"git.git_parse_failed({command!r})") is False

    def test_comment_is_not_an_unreadable_path(self):
        assert _git_lib("git.add_paths_unreadable('git add a.py # $FILE')") is False

    @pytest.mark.parametrize("command,expected", [
        ("git add src/a.py tests/test_a.py", ["src/a.py", "tests/test_a.py"]),
        ("git status && git add .env", [".env"]),
        ("git add src/a.py && git stage secrets.pem", ["src/a.py", "secrets.pem"]),
        ("git add -p src/a.py", ["src/a.py"]),
        ("git add -- -dash.pem", ["-dash.pem"]),
        ("git -C /abs/repo add a.py", ["a.py"]),
        ("git commit -m x a.py", []),
        ("git status", []),
    ])
    def test_extract_file_paths_reads_every_add_in_the_chain(self, command, expected):
        assert _git_lib(f"git.extract_file_paths({command!r})") == expected


class TestAddPathsUnreadable:
    @pytest.mark.parametrize("command,expected", [
        ("git add --pathspec-from-file=list.txt", True),
        ("git add --pathspec-from-file list.txt", True),
        ("git add --pathspec-file-nul --pathspec-from-file=-", True),
        ('git add "$FILE"', True),
        ("git add $(git ls-files -m)", True),
        ("git add `cat list.txt`", True),
        ("git add ':(glob)**/*.py'", True),
        ('git add -- "$x"', True),
        ('git add "posts.$id.tsx"', True),
        ('git add "a`b`.py"', True),
        ("git add ${FILE}", True),
        ("git -C $(pwd) add $FILE", True),
        # Single-quoted or backslash-escaped: the shell leaves it alone, it is a name.
        ("git add -- '$x'", False),
        ("git add 'app/routes/posts.$id.tsx'", False),
        ("git add app/routes/posts.\\$id.tsx", False),
        ("git add 'a`b.py'", False),
        ("git -C $(pwd) add src/a.py", False),
        ("git add a.py > $OUT", False),
        ("git stage $FILES", True),
        ("git status && git add $FILES", True),
        ("git add src/a.py", False),
        ("git add -- src/a.py", False),
        ("git add -p src/a.py", False),
        ("(git add src/a.py)", False),
        ("git commit -m '$x'", False),
        # Unbalanced quote: whitespace tokens, nothing unreadable among them.
        ('git add ".env', False),
        ('git add "$FILE', True),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(f"git.add_paths_unreadable({command!r})") is expected

    @pytest.mark.parametrize("command,expected", [
        # git takes any unambiguous prefix of a long option.
        ("git add --pathspec-from=list.txt", True),
        ("git add --pathspec-from list.txt", True),
        ("git add --pathspec-fr=list.txt", True),
        ("git add --pathspec-file --pathspec-from=-", True),
        ("git stage --pathspec-from=list.txt", True),
        # Prefixes git itself refuses as ambiguous: refused here too.
        ("git add --pathspec-f=list.txt", True),
        ("git add --path=list.txt", True),
        ("git add --pat src/a.py", True),
        ("git add --patch src/a.py", False),
        ("git add --verbose src/a.py", False),
        ("git add --dry-run src/a.py", False),
    ])
    def test_abbreviated_file_list_options_are_unreadable(self, command, expected):
        assert _git_lib(f"git.add_paths_unreadable({command!r})") is expected

    @pytest.mark.parametrize("command,expected", [
        # The shell expands these before git sees them.
        ("git add {.env,README.md}", True),
        ("git add src/{a,b}.py", True),
        ("git add .env*", True),
        ("git add ./*", True),
        ("git add src/*.py", True),
        ("git add a?.py", True),
        # Quoted, git expands them itself: a pathspec is a glob.
        ("git add '*.py'", True),
        ("git add 'src/**'", True),
        ("git add -- 'a?.py'", True),
        # Short pathspec magic: everything except x, or relative to the top.
        ("git add ':!x'", True),
        ("git add ':^x'", True),
        ("git add ':/src/a.py'", True),
        ("git status && git add ':!x'", True),
        # A bracket is an ordinary character in a route file's name.
        ("git add 'app/[id]/page.tsx'", False),
        ("git add app/[id]/page.tsx", False),
        ("git add 'a:b.py'", False),
        ("{ git add src/a.py; }", False),
        # The whole-tree pathspecs belong to is_broad_add, which names them.
        ("git add '*'", False),
        ("git add :/", False),
    ])
    def test_glob_brace_and_magic_paths_are_unreadable(self, command, expected):
        assert _git_lib(f"git.add_paths_unreadable({command!r})") is expected


class TestCommitStagesBroadly:
    @pytest.mark.parametrize("command,expected", [
        ('git commit -a -m "fix: x"', True),
        ('git commit -am "fix: x"', True),
        ('git commit -qam "fix: x"', True),
        ('git commit --all -m "fix: x"', True),
        ('git commit -m "fix: x" .', True),
        ('git commit -m "fix: x" -- .', True),
        ('git commit -m "fix: x" ./', True),
        ("git commit -m x '*'", True),
        ("git commit -m x :/", True),
        ("git commit -m x ':(glob)**'", True),
        ('git commit --pathspec-from-file=list.txt -m "fix: x"', True),
        ("git commit --pathspec-from-file list.txt -m x", True),
        ("git add f.py && git -C /abs/repo commit -a -m x", True),
        ("git status\ngit commit -a -m x", True),
        ("(git commit -a -m x)", True),
        ('git commit -m "fix: handle -a flag"', False),
        ("git commit -m a", False),
        ("git commit -ma", False),
        ("git commit -m -a", False),
        ("git commit --message -a", False),
        ("git commit --message=-a", False),
        ("git commit -F .", False),
        ("git commit --author . -m x", False),
        ('git commit -m "fix: dot . in message"', False),
        ('git commit -m "fix: x" src/a.py', False),
        ('git commit -m "fix: x" -- src/a.py', False),
        ("git commit -F msg.txt", False),
        ("git commit --amend --no-edit", False),
        ("(git commit -m x)", False),
        ("git add -A", False),
        ("echo git commit -a", False),
        # Unbalanced quote: whitespace tokens still show the -a.
        ('git commit -a -m "fix: x', True),
        ('git commit -m "fix: x', False),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(f"git.commit_stages_broadly({command!r})") is expected

    @pytest.mark.parametrize("command,expected", [
        # git takes any unambiguous prefix of a long option.
        ("git commit --pathspec-from=list.txt -m x", True),
        ("git commit --pathspec-from list.txt -m x", True),
        ("git commit --pathspec-fr=list.txt -m x", True),
        ("git commit --pathspec-file-nul --pathspec-from=- -m x", True),
        # `--al` fits `--all` and `--allow-empty`; git refuses it, so does the guard.
        ("git commit --al -m x", True),
        ("git commit -m x ./.", True),
        ("git commit -m x -- ../", True),
        ("git commit --allow-empty -m x", False),
        ("git commit --allow-empty-message -m x", False),
        ("git commit --amend -m x", False),
        ("git commit --author=a -m x", False),
        ("git commit --porcelain", False),
        ("git commit --patch -m x", False),
        ("git commit -m x ./src/a.py", False),
    ])
    def test_abbreviated_long_options_and_dot_paths(self, command, expected):
        assert _git_lib(f"git.commit_stages_broadly({command!r})") is expected


class TestCommitTakesOnlyTheIndex:
    """Whether the index, read before the command runs, is all the commit records."""

    @pytest.mark.parametrize("command", [
        'git commit -m "docs: x"',
        'git -C /abs/repo commit -m "docs: x"',
        'cd /abs/repo && git commit -m "docs: x"',
        'git commit -m "docs: x" && git push -u origin HEAD',
        'git commit -qm "docs: x"',
        'git commit --quiet --message "docs: x"',
        'git commit --message="docs: x" --no-verify',
        "git commit --amend --no-edit",
        "git commit -F msg.txt",
        "git commit -S -m x",
        "git commit -uno -m x",
        # An option's value is not a flag and not a pathspec.
        "git commit -m -a",
        "git commit --message -a",
        "git commit -m a.py",
        "git commit --author a.py -m x",
        'git commit -m "docs: say git add f.py"',
        "(git commit -m x)",
        "echo git add f.py && git commit -m x",
    ])
    def test_commit_of_the_index_alone(self, command):
        assert _git_lib(f"git.commit_takes_only_the_index({command!r})") is True

    @pytest.mark.parametrize("command", [
        # Another git command in the same call may change the index first.
        "git add f.py && git commit -m x",
        "git stage f.py && git commit -m x",
        "git add f.py; git commit -m x",
        "git add f.py\ngit commit -m x",
        "git rm --cached NOTES.md && git commit -m x",
        "git reset -q && git commit -m x",
        "git status && git commit -m x",
        "git commit -m x && git add f.py",
        "git -c alias.x=add x f.py && git commit -m x",
        "git $SUB f.py && git commit -m x",
        "$(git add f.py) git commit -m x",
        # Two commits: the second one records an index the guard never read.
        "git commit -m a && git commit -m b",
        # A pathspec commits the file from the working tree.
        "git commit -m x f.py",
        "git commit f.py -m x",
        "git commit -m x -- f.py",
        'git commit -m x "$FILES"',
        "git commit $OPTS -m x",
        # So do these options, in every spelling git takes.
        "git commit -a -m x",
        "git commit -am x",
        "git commit --all -m x",
        "git commit -i -m x f.py",
        "git commit -o -m x f.py",
        "git commit -qo -m x f.py",
        "git commit --include -m x f.py",
        "git commit --only -m x f.py",
        "git commit --inc -m x f.py",
        "git commit --on -m x f.py",
        "git commit --o -m x f.py",
        "git commit -p -m x",
        "git commit --patch -m x",
        "git commit --interactive",
        "git commit --pathspec-from-file=list.txt -m x",
        "git commit --pathspec-from=list.txt -m x",
        # An abbreviated value option: its value reads as a pathspec.
        "git commit --mess x",
        # No commit, or a command that cannot be read.
        "git push -u origin HEAD",
        "git status",
        "",
        'git commit -m "docs: x',
    ])
    def test_commit_that_may_record_more_than_the_index_held(self, command):
        assert _git_lib(f"git.commit_takes_only_the_index({command!r})") is False


class TestStagingHelpersNeverRaise:
    HELPERS = (
        "tokenize_checked", "git_parse_failed", "mentions_git_staging",
        "git_invocations", "is_broad_add", "extract_file_paths",
        "add_paths_unreadable", "commit_stages_broadly", "commit_takes_only_the_index",
    )

    def test_none_empty_and_100kb_inputs_return_without_raising(self):
        # Arrange: each awkward input, including a 100 kB one with an unbalanced quote.
        code = (
            "from _lib import git\n"
            "big = 'git add a.py && git commit -m x; ' * 3200\n"
            "assert len(big) > 100_000\n"
            "inputs = [None, '', big, big + '\"', 'git ' * 26000 + '\"']\n"
            f"for name in {self.HELPERS!r}:\n"
            "    for value in inputs:\n"
            "        getattr(git, name)(value)\n"
            "print('ok')\n"
        )
        # Act
        result = run_python(code)
        # Assert
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "ok"


# ---------------------------------------------------------------------------
# block / allow / context
# ---------------------------------------------------------------------------

class TestOutputFunctions:
    def test_block_structure(self):
        result = run_python(
            'from _lib.output import block; block("test reason")',
        )
        parsed = json.loads(result.stdout)
        assert parsed["decision"] == "block"
        assert parsed["reason"] == "test reason"

    def test_allow_structure(self):
        result = run_python(
            'from _lib.output import allow; allow()',
        )
        parsed = json.loads(result.stdout)
        assert parsed["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
        assert parsed["hookSpecificOutput"]["permissionDecision"] == "allow"
        assert "decision" not in parsed

    def test_no_undelivered_advisory_helpers(self):
        # Arrange
        code = (
            "import _lib\n"
            "import _lib.output as o\n"
            "names = ('advisory', 'allow_with_reason', 'ask')\n"
            "print([n for n in names if hasattr(o, n)])\n"
            "print([n for n in names if hasattr(_lib, n) or n in _lib.__all__])\n"
            "print(callable(_lib.context) and 'context' in _lib.__all__)\n"
        )
        # Act
        result = run_python(code)
        # Assert
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == ["[]", "[]", "True"]

    def test_context_prints_additional_context_and_no_decision(self):
        result = run_python(
            'from _lib.output import context; context("PostToolUse", "x")',
        )
        assert result.stdout == (
            '{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "x"}}\n'
        )
        parsed = json.loads(result.stdout)
        assert "decision" not in parsed
        assert "permissionDecision" not in parsed
        assert "permissionDecision" not in parsed["hookSpecificOutput"]

    def test_context_is_exported_by_the_package(self):
        result = run_python(
            'import _lib; _lib.context("PreToolUse", "note"); print("context" in _lib.__all__)',
        )
        lines = result.stdout.splitlines()
        assert json.loads(lines[0]) == {
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "note"}
        }
        assert lines[1] == "True"


# ---------------------------------------------------------------------------
# update_input (merge semantics)
# ---------------------------------------------------------------------------

class TestUpdateInput:
    """update_input must MERGE `partial` over the event's original tool input.

    CC's updatedInput replaces the tool input wholesale, so the helper merges
    internally. This test fails on the old replace-only implementation, which
    emitted only `partial` and dropped the sibling original fields.
    """

    def test_merges_partial_over_original(self):
        event = {"tool_input": {"prompt": "ORIGINAL", "description": "D", "keep": "K"}}
        code = (
            "from _lib.event import parse_event\n"
            "from _lib import output\n"
            "ev = parse_event()\n"
            "output.update_input(ev, {'prompt': 'WINS'})\n"
        )
        result = run_python(code, stdin_data=json.dumps(event))
        assert result.returncode == 0, result.stderr
        merged = json.loads(result.stdout)["hookSpecificOutput"]["updatedInput"]
        assert merged["prompt"] == "WINS"      # partial wins on key collision
        assert merged["description"] == "D"    # sibling original field preserved
        assert merged["keep"] == "K"           # sibling original field preserved

    def test_non_dict_partial_is_noop(self):
        event = {"tool_input": {"prompt": "P", "description": "D"}}
        code = (
            "import json, sys\n"
            f"sys.path.insert(0, {str(HOOKS_DIR)!r})\n"
            "from _lib.event import parse_event\n"
            "from _lib import output\n"
            "ev = parse_event()\n"
            "output.update_input(ev, ['bad'])\n"
        )
        result = run_python(code, stdin_data=json.dumps(event))
        assert result.returncode == 0, result.stderr
        parsed = json.loads(result.stdout)
        updated = parsed["hookSpecificOutput"]["updatedInput"]
        assert updated["prompt"] == "P"
        assert updated["description"] == "D"

    def test_non_serializable_value_fails_open(self):
        event = {"tool_input": {"prompt": "P"}}
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(HOOKS_DIR)!r})\n"
            "from _lib.event import parse_event\n"
            "from _lib import output\n"
            "ev = parse_event()\n"
            # Pass a dict with an object() value which is not JSON-serializable
            "output.update_input(ev, {'x': object()})\n"
        )
        result = run_python(code, stdin_data=json.dumps(event))
        assert result.returncode == 0, result.stderr
        parsed = json.loads(result.stdout)
        # Fail-open: emits plain allow (modern shape), NOT updatedInput
        assert parsed["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
        assert parsed["hookSpecificOutput"]["permissionDecision"] == "allow"
        assert "updatedInput" not in parsed["hookSpecificOutput"]
        assert "decision" not in parsed


# ---------------------------------------------------------------------------
# get_session_id env-var precedence
# ---------------------------------------------------------------------------

class TestGetSessionIdPrecedence:
    def test_prefers_claude_code_session_id(self):
        """CLAUDE_CODE_SESSION_ID wins over CLAUDE_SESSION_ID."""
        result = run_python(
            "import os\n"
            "os.environ['CLAUDE_CODE_SESSION_ID'] = 'real-session'\n"
            "os.environ['CLAUDE_SESSION_ID'] = 'legacy'\n"
            "from _lib.state import get_session_id\n"
            "print(get_session_id())\n"
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "real-session"

    def test_falls_back_to_claude_session_id(self):
        """Falls back to CLAUDE_SESSION_ID when CLAUDE_CODE_SESSION_ID is absent."""
        result = run_python(
            "import os\n"
            "os.environ.pop('CLAUDE_CODE_SESSION_ID', None)\n"
            "os.environ['CLAUDE_SESSION_ID'] = 'legacy'\n"
            "os.environ.pop('SESSION_ID', None)\n"
            "from _lib.state import get_session_id\n"
            "print(get_session_id())\n"
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "legacy"

    def test_falls_back_to_session_id(self):
        """Falls back to SESSION_ID when neither CLAUDE_CODE_SESSION_ID nor CLAUDE_SESSION_ID is set."""
        result = run_python(
            "import os\n"
            "os.environ.pop('CLAUDE_CODE_SESSION_ID', None)\n"
            "os.environ.pop('CLAUDE_SESSION_ID', None)\n"
            "os.environ['SESSION_ID'] = 'session-var'\n"
            "from _lib.state import get_session_id\n"
            "print(get_session_id())\n"
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "session-var"

    def test_falls_back_to_pid(self):
        """Falls back to pid-<ppid> when no session env vars are set."""
        result = run_python(
            "import os\n"
            "os.environ.pop('CLAUDE_CODE_SESSION_ID', None)\n"
            "os.environ.pop('CLAUDE_SESSION_ID', None)\n"
            "os.environ.pop('SESSION_ID', None)\n"
            "from _lib.state import get_session_id\n"
            "print(get_session_id())\n"
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().startswith("pid-")


# ---------------------------------------------------------------------------
# Hermetic run: pinned session id, state cleanup, isolated hook copies
# ---------------------------------------------------------------------------

class TestHermeticRun:
    """The suite must never share session state or hook files with a live session."""

    def test_session_id_is_pinned_for_the_run(self):
        """Without `tmp_state_dir`, a hook subprocess keys its state on a pytest-only id.

        The id check comes first on purpose: if the run is NOT pinned, the test
        stops before the hook can write into a live session's state file.
        """
        session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        assert session_id.startswith("pytest-"), (
            f"session id is not pinned for the run: {session_id!r}"
        )
        assert os.environ.get("CLAUDE_SESSION_ID") == session_id
        # Read by test_pinned_session_state_is_removed_at_teardown (run with -s).
        print(f"PINNED_SESSION_ID={session_id}")

        event = {"tool_name": "Bash", "tool_input": {"command": "pytest -q"}}
        result = subprocess.run(
            [sys.executable, str(HOOKS_DIR / "git-safety-guard.py")],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr

        state_file = (
            SESSION_STATE_DIR / f"claude-verification-{session_state_key(session_id)}.json"
        )
        assert state_file.exists(), f"hook did not key its state on the pinned id: {state_file}"
        recorded = json.loads(state_file.read_text())["verifications"]
        assert recorded[-1]["command"] == "pytest -q"

    def test_run_has_an_empty_global_git_config(self):
        """The run's global git config is an empty file in its own TMPDIR, and the
        system config is switched off, so no test reads the developer's settings."""
        global_config = Path(os.environ.get("GIT_CONFIG_GLOBAL", "/nonexistent"))
        assert global_config.parent == Path(os.environ["TMPDIR"])
        assert global_config.read_text() == ""
        assert os.environ.get("GIT_CONFIG_NOSYSTEM") == "1"

    def test_git_started_by_a_test_reads_only_the_repository_config(self, tmp_path):
        """A real git, run the way the suite's helpers run it, sees no global or system setting."""
        # Arrange
        repo = tmp_path / "repo"
        subprocess.run(
            ["git", "init", "-q", "-b", "feature", str(repo)], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "config", "user.name", "Local Name"],
            check=True, capture_output=True,
        )
        # Act
        listed = subprocess.run(
            ["git", "-C", str(repo), "config", "--list", "--show-scope"],
            check=True, capture_output=True, text=True, env={**os.environ},
        ).stdout.splitlines()
        # Assert
        scopes = {line.split("\t", 1)[0] for line in listed}
        assert scopes == {"local"}, listed
        assert "local\tuser.name=Local Name" in listed

    def test_run_has_a_private_tmpdir(self):
        """TMPDIR is this run's own dir, for in-process code and for hook subprocesses."""
        run_dir = Path(os.environ["TMPDIR"])
        assert run_dir.is_dir()
        assert re.fullmatch(
            rf"{RUN_TMPDIR_PREFIX}{os.getpid()}-{RUN_TMPDIR_SUFFIX_PATTERN}", run_dir.name
        )
        assert Path(tempfile.gettempdir()) == run_dir
        # Read by test_pinned_session_state_is_removed_at_teardown (run with -s).
        print(f"RUN_TMPDIR={run_dir}")

        seen_by_a_subprocess = subprocess.run(
            [sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert Path(seen_by_a_subprocess.stdout.strip()) == run_dir

        # A hook's active-plan cache file lands in it, not in the user's temp dir.
        repo = Path(tempfile.mkdtemp(prefix="repo-"))
        (repo / "docs" / "plans").mkdir(parents=True)
        (repo / "docs" / "plans" / "plan.md").write_text("---\nstatus: in-progress\n---\n# Plan\n")
        caches_before = set(run_dir.glob("coding-team-active-plan-cache-*.json"))
        result = run_python(
            "from pathlib import Path\n"
            "from _lib.active_plan import find_active_plan_cached\n"
            f"print(find_active_plan_cached(plan_root=Path({str(repo)!r})))\n"
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().endswith("plan.md"), result.stdout
        new_caches = set(run_dir.glob("coding-team-active-plan-cache-*.json")) - caches_before
        assert len(new_caches) == 1, (
            f"this call wrote {len(new_caches)} active-plan cache files under {run_dir}, not 1"
        )

    def test_pinned_session_state_is_removed_at_teardown(self):
        """A whole run leaves none of its own state files or temp files behind.

        Runs the two tests above in a child pytest (which makes its own id and
        its own TMPDIR, and proves the state file and a cache file existed
        mid-run), then checks that the child's teardown removed every file
        carrying that id's key and the whole TMPDIR.
        """
        this_file = Path(__file__).resolve()
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest", "-q", "-s",
                "-p", "no:cacheprovider",
                "--rootdir", str(HOOKS_DIR.parent),
                f"{this_file}::TestHermeticRun::test_session_id_is_pinned_for_the_run",
                f"{this_file}::TestHermeticRun::test_run_has_a_private_tmpdir",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(HOOKS_DIR.parent),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        ids = re.findall(r"PINNED_SESSION_ID=(pytest-[0-9a-f]{32})", result.stdout)
        assert len(ids) == 1, result.stdout
        child_id = ids[0]
        assert child_id != os.environ["CLAUDE_CODE_SESSION_ID"]
        leftovers = sorted(SESSION_STATE_DIR.glob(f"*{session_state_key(child_id)}*"))
        assert leftovers == [], f"child run left state files behind: {leftovers}"

        tmpdirs = re.findall(r"RUN_TMPDIR=(.+)", result.stdout)
        assert len(tmpdirs) == 1, result.stdout
        child_tmpdir = Path(tmpdirs[0])
        assert child_tmpdir.parent == Path(os.environ["TMPDIR"])
        assert not child_tmpdir.exists(), f"child run left its TMPDIR behind: {child_tmpdir}"

    def test_tmpdirs_of_killed_runs_are_removed_by_the_next_run(self, tmp_path):
        """Only a dir named for a pid that no longer exists is removed."""
        dead_pid = _pid_of_a_finished_process()
        of_a_killed_run = tmp_path / f"{RUN_TMPDIR_PREFIX}{dead_pid}-abcd1234"
        of_a_live_run = tmp_path / f"{RUN_TMPDIR_PREFIX}{os.getpid()}-abcd1234"
        no_pid_in_name = tmp_path / f"{RUN_TMPDIR_PREFIX}leftover-abcd1234"
        longer_name = tmp_path / f"{RUN_TMPDIR_PREFIX}{dead_pid}-abcd1234-keep"
        unrelated = tmp_path / f"other-{dead_pid}-abcd1234"
        # mkdtemp never makes an upper-case suffix: not a name this suite gave a dir.
        suffix_not_from_mkdtemp = tmp_path / f"{RUN_TMPDIR_PREFIX}{dead_pid}-WXYZ5678"
        # Neither number is a pid; `os.kill` raises OverflowError for both.
        thirty_digits = tmp_path / f"{RUN_TMPDIR_PREFIX}{'9' * 30}-abcd1234"
        ten_digits_too_big = tmp_path / f"{RUN_TMPDIR_PREFIX}{'9' * 10}-abcd1234"
        kept = (
            of_a_live_run, no_pid_in_name, longer_name, unrelated,
            suffix_not_from_mkdtemp, thirty_digits, ten_digits_too_big,
        )
        for path in (of_a_killed_run, *kept):
            (path / "inner").mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "kept.txt").write_text("kept")
        link_named_like_a_killed_run = tmp_path / f"{RUN_TMPDIR_PREFIX}{dead_pid}-link0000"
        link_named_like_a_killed_run.symlink_to(outside, target_is_directory=True)

        removed = remove_run_tmpdirs_of_dead_runs(tmp_path)

        assert removed == [of_a_killed_run]
        assert not of_a_killed_run.exists()
        for path in kept:
            assert (path / "inner").is_dir(), path
        assert link_named_like_a_killed_run.is_symlink()
        assert (outside / "kept.txt").read_text() == "kept"

    def test_tmpdir_of_a_killed_run_that_cannot_be_removed_is_not_reported(self, tmp_path):
        """A dir that is still there after the sweep is not in the list of removed dirs."""
        stuck = tmp_path / f"{RUN_TMPDIR_PREFIX}{_pid_of_a_finished_process()}-abcd1234"
        locked = stuck / "locked"
        locked.mkdir(parents=True)
        (locked / "file.txt").write_text("cannot be unlinked")
        locked.chmod(0o555)  # entries of a read-only dir cannot be unlinked
        try:
            removed = remove_run_tmpdirs_of_dead_runs(tmp_path)
            assert removed == []
            assert (locked / "file.txt").is_file()
        finally:
            locked.chmod(0o755)
        assert remove_run_tmpdirs_of_dead_runs(tmp_path) == [stuck]

    def test_run_warns_when_its_own_tmpdir_cannot_be_removed(self):
        """A child run that leaves a locked dir in its TMPDIR says so and still ends green."""
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest", "-q", "-s",
                "-p", "no:cacheprovider",
                "--rootdir", str(HOOKS_DIR.parent),
                "-o", f"python_functions={CHILD_ONLY_PATTERN}",
                f"{Path(__file__).resolve()}::child_only_leaves_a_locked_dir_in_its_tmpdir",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(HOOKS_DIR.parent),
        )
        found = re.findall(r"CHILD_TMPDIR=(.+)", result.stdout)
        assert len(found) == 1, result.stdout + result.stderr
        child_tmpdir = Path(found[0])
        # The path came from a child's stdout and the `finally` below deletes
        # it. Before the `try`, so that nothing is removed when either fails:
        # it must lie directly in this run's TMPDIR (the temp root the child
        # was given), must not be that TMPDIR itself, and must carry the name
        # a run gives its private TMPDIR (so `<TMPDIR>/..` does not pass).
        own_tmpdir = Path(os.environ["TMPDIR"])
        assert child_tmpdir.parent == own_tmpdir, f"not a dir of the child run: {child_tmpdir}"
        assert child_tmpdir != own_tmpdir
        assert re.fullmatch(
            rf"{RUN_TMPDIR_PREFIX}\d+-{RUN_TMPDIR_SUFFIX_PATTERN}", child_tmpdir.name
        ), child_tmpdir
        try:
            assert result.returncode == 0, result.stdout + result.stderr
            assert "private TMPDIR could not be removed" in result.stdout, result.stdout
            assert str(child_tmpdir) in result.stdout
            assert (child_tmpdir / "locked" / "file.txt").is_file()
        finally:
            (child_tmpdir / "locked").chmod(0o755)
            shutil.rmtree(child_tmpdir, ignore_errors=True)

    def test_basetemps_of_dead_processes_are_removed(self, tmp_path):
        """`<pid>/` dirs go when the pid is gone; a symlink inside one is not followed."""
        pytest_tmp = tmp_path / ".pytest-tmp"
        dead_pid, other_dead_pid = _pid_of_a_finished_process(), _pid_of_a_finished_process()
        assert dead_pid != other_dead_pid
        stand_in_hooks = tmp_path / "stand-in-hooks"
        stand_in_hooks.mkdir()
        (stand_in_hooks / "write-guard.py").write_text("kept")
        of_a_dead_process = pytest_tmp / str(dead_pid)
        of_a_live_process = pytest_tmp / str(os.getpid())
        not_a_pid = pytest_tmp / "basetemp-probe-0123"
        thirty_digits = pytest_tmp / ("9" * 30)
        ten_digits_too_big = pytest_tmp / ("9" * 10)
        kept = (of_a_live_process, not_a_pid, thirty_digits, ten_digits_too_big)
        for path in (of_a_dead_process, *kept):
            (path / "test_x0" / "home" / ".claude").mkdir(parents=True)
        # What `hermetic_home` leaves in a basetemp: a symlink to a hooks dir.
        (of_a_dead_process / "test_x0" / "home" / ".claude" / "hooks").symlink_to(
            stand_in_hooks, target_is_directory=True
        )
        link_named_like_a_dead_process = pytest_tmp / str(other_dead_pid)
        link_named_like_a_dead_process.symlink_to(stand_in_hooks, target_is_directory=True)

        removed = remove_basetemps_of_dead_processes(pytest_tmp)

        assert removed == [of_a_dead_process]
        assert not of_a_dead_process.exists()
        for path in kept:
            assert (path / "test_x0").is_dir(), path
        assert link_named_like_a_dead_process.is_symlink()
        assert sorted(path.name for path in stand_in_hooks.iterdir()) == ["write-guard.py"]
        assert (stand_in_hooks / "write-guard.py").read_text() == "kept"
        assert remove_basetemps_of_dead_processes(tmp_path / "no-such-dir") == []

    def test_starting_pytest_removes_the_basetemps_of_dead_processes(self, tmp_path):
        """End to end: a pytest start sweeps `<repo>/.pytest-tmp/`, live dirs excepted."""
        repo_pytest_tmp = HOOKS_DIR.parent / ".pytest-tmp"
        stand_in_hooks = tmp_path / "stand-in-hooks"
        stand_in_hooks.mkdir()
        (stand_in_hooks / "write-guard.py").write_text("kept")
        of_a_dead_process = repo_pytest_tmp / str(_pid_of_a_finished_process())
        (of_a_dead_process / "test_x0").mkdir(parents=True, exist_ok=True)
        (of_a_dead_process / "test_x0" / "hooks").symlink_to(
            stand_in_hooks, target_is_directory=True
        )
        of_this_process = repo_pytest_tmp / str(os.getpid())
        assert tmp_path.is_relative_to(of_this_process)

        result = subprocess.run(
            [
                sys.executable, "-m", "pytest", "-q", "--collect-only",
                "-p", "no:cacheprovider",
                "--rootdir", str(HOOKS_DIR.parent),
                f"{Path(__file__).resolve()}::TestHermeticRun"
                "::test_hermetic_home_resolves_hooks_to_the_repo",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(HOOKS_DIR.parent),
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert not of_a_dead_process.exists()
        assert (stand_in_hooks / "write-guard.py").read_text() == "kept"
        assert tmp_path.is_dir()

    def test_basetemp_is_inside_the_repo_whatever_path_pytest_is_given(self):
        """The repo-root conftest.py roots tmp dirs at `<repo>/.pytest-tmp/<pid>/`.

        A child pytest is given a test file that hooks/tests/conftest.py does not
        cover, as in the full-suite command (`pytest -q <repo>`). Its tmp_path
        must still be inside the repo and not shared with this process.
        """
        repo_root = HOOKS_DIR.parent
        probe_dir = repo_root / ".pytest-tmp" / f"basetemp-probe-{uuid.uuid4().hex}"
        probe_dir.mkdir(parents=True)
        probe_file = probe_dir / "test_where_tmp_path_is.py"
        probe_file.write_text(
            "def test_where_tmp_path_is(tmp_path):\n"
            "    print(f'CHILD_TMP_PATH={tmp_path}')\n"
        )
        try:
            result = subprocess.run(
                [
                    sys.executable, "-m", "pytest", "-q", "-s",
                    "-p", "no:cacheprovider",
                    "--rootdir", str(repo_root),
                    str(probe_file),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                cwd=str(repo_root),
            )
        finally:
            shutil.rmtree(probe_dir, ignore_errors=True)
        assert result.returncode == 0, result.stdout + result.stderr
        found = re.findall(r"CHILD_TMP_PATH=(.+)", result.stdout)
        assert len(found) == 1, result.stdout
        child_tmp_path = Path(found[0])
        child_base = child_tmp_path.relative_to(repo_root / ".pytest-tmp").parts[0]
        assert child_base.isdigit(), child_tmp_path
        assert child_base != str(os.getpid())
        shutil.rmtree(repo_root / ".pytest-tmp" / child_base, ignore_errors=True)

    def test_tripwire_reports_only_lines_this_run_appended(self, tmp_path):
        """A planted line naming the run trips it; growth from someone else does not."""
        session_id = f"pytest-{uuid.uuid4().hex}"
        log = tmp_path / "usage.log"
        missing_log = tmp_path / "never-written.log"
        log.write_text(f"old line that names {session_id} from before the run\n")
        positions_at_start = log_positions([log, missing_log])
        assert positions_at_start == {
            log: LogPosition(log.stat().st_ino, log.stat().st_size),
            missing_log: LogPosition(None, 0),
        }
        markers = (session_id, f"{tmp_path / 'basetemp'}{os.sep}")

        with log.open("a") as handle:
            handle.write("2026-12-31 live session line about /Users/someone/project\n")
        assert lines_leaked_into_logs(positions_at_start, markers) == []

        planted = [
            f'{{"session_id": "{session_id}", "tool": "Write"}}',
            f"Edit {tmp_path / 'basetemp' / 'test_x0' / 'file.py'}",
        ]
        with log.open("a") as handle:
            handle.write("\n".join(planted) + "\n")
        missing_log.write_text(f"first line ever, from {session_id}\n")

        assert lines_leaked_into_logs(positions_at_start, markers) == [
            *(f"{log}: {line}" for line in planted),
            f"{missing_log}: first line ever, from {session_id}",
        ]

    # One line per real log, in the format the hook that owns the log writes:
    #   phase-gate-overrides.log  write-guard.py `_log_phase_gate_override`
    #   usage.log                 codesight-hooks.py `handle_post_query`
    #   engram-delivery.jsonl     engram-pretool-inject.py `append_delivery_log`
    # RUN-BASETEMP and RUN-SESSION-ID stand for the run the markers are for;
    # OTHER-RUN-BASETEMP for the basetemp of some other pytest process.
    LEAKED_LINES = {
        "phase-gate-overrides.log": (
            "2026-12-31T10:00:00.000000+00:00\t"
            "RUN-BASETEMP/test_x0/proj/.paul/phases/01-a/DISCOVERY.md\tASSUMPTIONS.md"
        ),
        "usage.log": f"2026-12-31 10:00:00\tsearch-symbols\t{CODESIGHT_TEST_REPO}\tdispatcher\tok",
        "engram-delivery.jsonl (id made by a test)": json.dumps({
            "ts": "2026-12-31T10:00:00Z", "hook": "pretool", "session_id": "t-0123456789ab",
            "file": "/f.py", "event": "suppressed", "reason": "engram-error", "top_score": None,
        }),
        "engram-delivery.jsonl (id of tmp_state_dir)": json.dumps({
            "ts": "2026-12-31T10:00:00Z", "hook": "pretool", "session_id": "test-0123456789ab",
            "file": "/f.py", "event": "suppressed", "reason": "dedup",
        }),
        "engram-delivery.jsonl (id of a dispatcher test)": json.dumps({
            "ts": "2026-12-31T10:00:00Z", "hook": "pretool",
            "session_id": "disp-read-0123456789ab", "file": "/f.py", "event": "injected",
            "reason": "ok", "item_count": 1, "top_score": 0.48,
        }),
        "engram-delivery.jsonl (the run's pinned id)": json.dumps({
            "ts": "2026-12-31T10:00:00Z", "hook": "pretool", "session_id": "RUN-SESSION-ID",
            "file": "/f.py", "event": "suppressed", "reason": "engram-error", "top_score": None,
        }),
    }

    # What live sessions append while the suite runs, as (log, line): none of it
    # is this run's. They work on files another pytest process left behind, and
    # search (the query column of usage.log) for the suite's own names.
    LIVE_LINES = (
        (
            "phase-gate-overrides.log",
            "2026-12-31T10:00:01.000000+00:00\t"
            "OTHER-RUN-BASETEMP/test_y0/.paul/phases/01-a/DISCOVERY.md\tASSUMPTIONS.md",
        ),
        ("usage.log", "2026-12-31 10:00:01\tsearch-symbols\tcoding-team\t.pytest-tmp\tok"),
        (
            "usage.log",
            f"2026-12-31 10:00:02\tsearch-text\tcoding-team\t{CODESIGHT_TEST_REPO}\tok",
        ),
        (
            "usage.log",
            '2026-12-31 10:00:03\tsearch-text\tcoding-team\t"session_id": "t-abc"\tok',
        ),
        (
            "engram-delivery.jsonl",
            json.dumps({
                "ts": "2026-12-31T10:00:01Z", "hook": "pretool",
                "session_id": "0b0f6f7e-6c1c-4c57-9d0a-3f2f0a4d9a11",
                "file": "OTHER-RUN-BASETEMP/test_y0/a.py",
                "event": "suppressed", "reason": "empty", "top_score": None,
            }),
        ),
    )

    def _markers_of_a_run(self, tmp_path):
        """(markers, basetemp, session id) as `real_log_tripwire` builds them for a run."""
        session_id = f"pytest-{uuid.uuid4().hex}"
        basetemp = tmp_path / ".pytest-tmp" / "424"
        run_dir = tmp_path / f"{RUN_TMPDIR_PREFIX}424-abcd1234"
        run_dir.mkdir()
        return tripwire_markers(session_id, basetemp, run_dir), basetemp, session_id

    @pytest.mark.parametrize("log_name", sorted(LEAKED_LINES))
    def test_tripwire_trips_on_a_line_in_the_format_each_real_log_is_written_in(
        self, tmp_path, log_name
    ):
        """A copy of each real log, with one line as its hook writes it for this run."""
        markers, basetemp, session_id = self._markers_of_a_run(tmp_path)
        line = (
            self.LEAKED_LINES[log_name]
            .replace("RUN-BASETEMP", str(basetemp))
            .replace("RUN-SESSION-ID", session_id)
        )
        log = tmp_path / log_name.split(" ")[0]
        log.write_text("a line from before the run\n")
        positions_at_start = log_positions([log])

        with log.open("a") as handle:
            handle.write(f"{line}\n")

        assert lines_leaked_into_logs(positions_at_start, markers) == [f"{log}: {line}"]

    def test_tripwire_ignores_live_lines_that_name_some_other_pytest_tmp_path(self, tmp_path):
        """A clean run stays green while live sessions log `.pytest-tmp` paths of other runs.

        The other run's basetemp is `…/.pytest-tmp/4242`, this run's is
        `…/.pytest-tmp/424`: the same text up to the last digit. Each line is
        in a copy of the log a live session writes it to; two usage.log lines
        carry the suite's own names in the query column.
        """
        markers, basetemp, _session_id = self._markers_of_a_run(tmp_path)
        other_basetemp = basetemp.parent / f"{basetemp.name}2"
        logs = sorted({tmp_path / log_name for log_name, _line in self.LIVE_LINES})
        for log in logs:
            log.write_text("a line from before the run\n")
        positions_at_start = log_positions(logs)

        for log_name, line in self.LIVE_LINES:
            with (tmp_path / log_name).open("a") as handle:
                handle.write(f"{line.replace('OTHER-RUN-BASETEMP', str(other_basetemp))}\n")
        written = "".join(log.read_text() for log in logs)
        assert ".pytest-tmp" in written
        assert CODESIGHT_TEST_REPO in written
        assert '"session_id": "t-' in written

        assert lines_leaked_into_logs(positions_at_start, markers) == []

    def test_tripwire_ignores_a_usage_line_too_short_to_have_a_repo_column(self, tmp_path):
        """A usage.log line with fewer than three columns is not a leak, and not an error."""
        markers, _basetemp, _session_id = self._markers_of_a_run(tmp_path)
        log = tmp_path / "usage.log"
        log.write_text("a line from before the run\n")
        positions_at_start = log_positions([log])

        with log.open("a") as handle:
            handle.write(f"{CODESIGHT_TEST_REPO}\n\n2026-12-31 10:00:04\t{CODESIGHT_TEST_REPO}\n")

        assert lines_leaked_into_logs(positions_at_start, markers) == []

    def test_tripwire_reads_a_truncated_log_from_its_start(self, tmp_path):
        """A log that is shorter than at session start was rotated: all of it is new."""
        log = tmp_path / "usage.log"
        log.write_text("x" * 500 + "\n")
        positions_at_start = log_positions([log])
        log.write_text("leaked line\n")

        assert lines_leaked_into_logs(positions_at_start, ("leaked",)) == [f"{log}: leaked line"]

    def test_tripwire_reads_a_replaced_log_from_its_start(self, tmp_path):
        """A path that names another file than at session start was rotated, however long it is.

        The new file is LONGER than the old one was, so only the inode shows
        the rotation, and the leaked line lies before the old size.
        """
        log = tmp_path / "usage.log"
        log.write_text("x" * 100 + "\n")
        positions_at_start = log_positions([log])
        rotated_in = tmp_path / "usage.log.new"
        rotated_in.write_text("leaked line\n" + "y" * 500 + "\n")
        assert rotated_in.stat().st_ino != positions_at_start[log].inode
        os.replace(rotated_in, log)
        assert log.stat().st_size > positions_at_start[log].size

        assert lines_leaked_into_logs(positions_at_start, ("leaked",)) == [f"{log}: leaked line"]

    def test_tripwire_fails_a_run_that_writes_its_own_line_to_a_watched_log(self, tmp_path):
        """End to end: a child run whose test appends its session id to a watched log ends red.

        The child's HOME is a temp dir, so the "real" logs it watches are files
        under that dir. One child test appends a line naming the pinned id; a
        second child run appends an unrelated line and must stay green.
        """
        home = tmp_path / "home"
        watched_log = home / ".config" / "codesight-mcp" / "usage.log"
        watched_log.parent.mkdir(parents=True)
        watched_log.write_text("line from before the run\n")
        repo_root = HOOKS_DIR.parent
        outcomes = {}
        for line_kind in ("names-the-run", "unrelated"):
            result = subprocess.run(
                [
                    sys.executable, "-m", "pytest", "-q",
                    "-p", "no:cacheprovider",
                    "--rootdir", str(repo_root),
                    "-o", f"python_functions={CHILD_ONLY_PATTERN}",
                    f"{Path(__file__).resolve()}::child_only_appends_a_line_to_the_watched_log",
                ],
                capture_output=True,
                text=True,
                timeout=120,
                cwd=str(repo_root),
                env={
                    **os.environ,
                    "HOME": str(home),
                    "PYTHONUSERBASE": site.getuserbase(),
                    "TRIPWIRE_TEST_LOG": str(watched_log),
                    "TRIPWIRE_TEST_LINE_KIND": line_kind,
                },
            )
            outcomes[line_kind] = result
        leak, no_leak = outcomes["names-the-run"], outcomes["unrelated"]
        assert no_leak.returncode == 0, no_leak.stdout + no_leak.stderr
        assert "1 passed" in no_leak.stdout, no_leak.stdout
        assert leak.returncode != 0, leak.stdout + leak.stderr
        assert "were appended to real logs" in leak.stdout + leak.stderr
        assert "1 passed" in leak.stdout, leak.stdout
        assert len(watched_log.read_text().splitlines()) == 3

    def test_writers_for_child_runs_are_not_collected_by_a_normal_run(self):
        """A normal collection of this file lists no `child_only_*` function, under any name.

        `--collect-only` runs nothing, so this cannot start itself again.
        """
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest", "-q", "--collect-only",
                "-p", "no:cacheprovider",
                "--rootdir", str(HOOKS_DIR.parent),
                str(Path(__file__).resolve()),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(HOOKS_DIR.parent),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        collected = [line for line in result.stdout.splitlines() if "::" in line]
        assert any("test_session_id_is_pinned_for_the_run" in line for line in collected)
        assert [line for line in collected if "child_only" in line] == []
        assert [line for line in collected if "log_named_in_the_environment" in line] == []

    def test_state_cleanup_removes_only_files_carrying_the_full_key(self, tmp_path):
        """Teardown cleanup matches the whole 12-hex key of this run's id, nothing shorter."""
        session_id = f"pytest-{uuid.uuid4().hex}"
        key = session_state_key(session_id)

        other_key = session_state_key(f"pytest-{uuid.uuid4().hex}")
        ours_a = tmp_path / f"claude-verification-{key}.json"
        ours_b = tmp_path / f"engram-dedup-{key}.json"
        other_session = tmp_path / f"claude-verification-{other_key}.json"
        shorter_key = tmp_path / f"claude-verification-{key[:11]}.json"
        unrelated = tmp_path / "some-other-hook.log"
        key_named_dir = tmp_path / f"dir-{key}"
        key_named_dir.mkdir()
        for path in (ours_a, ours_b, other_session, shorter_key, unrelated):
            path.write_text("{}")

        removed = remove_session_state_files(session_id, state_dir=tmp_path)

        assert sorted(removed) == sorted([ours_a, ours_b])
        assert not ours_a.exists()
        assert not ours_b.exists()
        assert other_session.exists()
        assert shorter_key.exists()
        assert unrelated.exists()
        assert key_named_dir.is_dir()

    @pytest.mark.parametrize(
        "session_id",
        ["", "pytest-", "pytest-abc", "test-0123456789ab", "live-session-id",
         "pytest-" + "g" * 32, "x-pytest-" + "0" * 32,
         "pytest-" + "0" * 33, "pytest-" + "0" * 32 + "\n", "pytest-" + "A" * 32],
    )
    def test_state_cleanup_refuses_an_id_this_suite_did_not_make(self, tmp_path, session_id):
        """Only a `pytest-<32 hex>` id may drive a delete, so a live id never can."""
        key = session_state_key(session_id)
        survivor = tmp_path / f"claude-verification-{key}.json"
        survivor.write_text("{}")
        with pytest.raises(ValueError):
            remove_session_state_files(session_id, state_dir=tmp_path)
        assert survivor.exists()

    def test_state_cleanup_unlinks_a_symlink_to_a_directory_not_its_target(self, tmp_path):
        """A key-named symlink is removed as a link; what it points at is left whole."""
        session_id = f"pytest-{uuid.uuid4().hex}"
        key = session_state_key(session_id)
        state_dir = tmp_path / "state"
        state_dir.mkdir()
        target_dir = tmp_path / "target"
        target_dir.mkdir()
        kept_file = target_dir / "kept.txt"
        kept_file.write_text("kept")
        link = state_dir / f"link-{key}"
        link.symlink_to(target_dir, target_is_directory=True)

        removed = remove_session_state_files(session_id, state_dir=state_dir)

        assert removed == [link]
        assert not link.is_symlink()
        assert kept_file.read_text() == "kept"

    def test_state_cleanup_of_files_already_gone_removes_nothing(self, tmp_path):
        """A second cleanup of the same id finds nothing, reports nothing, raises nothing."""
        session_id = f"pytest-{uuid.uuid4().hex}"
        state_file = tmp_path / f"claude-verification-{session_state_key(session_id)}.json"
        state_file.write_text("{}")

        assert remove_session_state_files(session_id, state_dir=tmp_path) == [state_file]
        assert remove_session_state_files(session_id, state_dir=tmp_path) == []

    def test_state_cleanup_survives_a_file_it_cannot_remove(self, tmp_path):
        """A file that cannot be unlinked is skipped and is not reported as removed."""
        session_id = f"pytest-{uuid.uuid4().hex}"
        key = session_state_key(session_id)
        state_dir = tmp_path / "state"
        state_dir.mkdir()
        stuck_files = [state_dir / f"claude-verification-{key}.json", state_dir / f"dedup-{key}.json"]
        for path in stuck_files:
            path.write_text("{}")
        state_dir.chmod(0o555)  # entries of a read-only dir cannot be unlinked
        try:
            removed = remove_session_state_files(session_id, state_dir=state_dir)
        finally:
            state_dir.chmod(0o755)

        assert removed == []
        assert all(path.exists() for path in stuck_files)
        # Once the dir is writable again the same call removes both.
        assert sorted(remove_session_state_files(session_id, state_dir=state_dir)) == sorted(
            stuck_files
        )

    def test_ambient_phase_skip_flag_does_not_reach_the_tests(self, tmp_path):
        """WRITE_GUARD_ALLOW_PHASE_SKIP in the caller's environment is scrubbed for the run.

        A child run of two phase-gate tests starts with the flag set. Unscrubbed,
        the flag turns their expected blocks into allows and each allow appends a
        line to the override log. HOME is a temp dir, so that log is never the
        real one.
        """
        home = tmp_path / "home"
        home.mkdir()
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest", "-q",
                "-p", "no:cacheprovider",
                "--rootdir", str(HOOKS_DIR.parent),
                f"{HOOKS_DIR / 'tests' / 'test_write_guard.py'}::TestPaulPhaseGateCrossPhase",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(HOOKS_DIR.parent),
            env={
                **os.environ,
                "HOME": str(home),
                # pytest may be installed in the user site, which is found through HOME.
                "PYTHONUSERBASE": site.getuserbase(),
                "WRITE_GUARD_ALLOW_PHASE_SKIP": "1",
            },
        )
        assert result.returncode == 0, result.stdout + result.stderr
        # However many tests the class has: some ran, and none failed or errored.
        assert re.search(r"\b[1-9]\d* passed", result.stdout), result.stdout
        assert not re.search(r"\b(failed|error)", result.stdout), result.stdout
        assert not (home / ".claude" / "security" / "phase-gate-overrides.log").exists()

    def test_hermetic_home_resolves_hooks_to_the_repo(self, hermetic_home):
        """`hermetic_home` gives dispatchers the real hooks under a temp HOME."""
        hooks_link = hermetic_home / ".claude" / "hooks"
        assert hooks_link.is_symlink()
        assert hooks_link.resolve() == HOOKS_DIR
        assert HOOKS_DIR not in hermetic_home.parents
        assert not (hermetic_home / ".config").exists()

    def test_fake_hooks_home_is_isolated(self, fake_hooks_home):
        """Writes into `fake_hooks_home` can never reach the live hooks."""
        fake_hooks = fake_hooks_home / ".claude" / "hooks"
        # Checked BEFORE any write: a symlink here would send the writes below
        # into the live hooks.
        symlinks = [path for path in fake_hooks_home.rglob("*") if path.is_symlink()]
        assert symlinks == []
        assert HOOKS_DIR not in fake_hooks.resolve().parents
        assert fake_hooks.resolve() != HOOKS_DIR

        repo_files = (HOOKS_DIR / "write-guard.py", HOOKS_DIR / "_lib" / "output.py")
        recorded = {path: path.read_bytes() for path in repo_files}
        repo_probe = HOOKS_DIR / "probe.py"
        probe_existed = repo_probe.exists()
        try:
            (fake_hooks / "write-guard.py").write_text("raise RuntimeError('planted')\n")
            (fake_hooks / "_lib" / "output.py").write_text("raise RuntimeError('planted')\n")
            (fake_hooks / "probe.py").write_text("print('planted')\n")

            changed = [path for path, before in recorded.items() if path.read_bytes() != before]
            assert changed == [], f"a write into the fixture reached the live hooks: {changed}"
            assert repo_probe.exists() == probe_existed
        finally:
            for path, before in recorded.items():
                if path.read_bytes() != before:
                    path.write_bytes(before)
            # A probe.py that was not there before can only be the one planted above.
            if not probe_existed and repo_probe.exists():
                repo_probe.unlink()
        assert not (fake_hooks / "tests").exists()
        assert (fake_hooks / "_lib" / "state.py").is_file()


# ---------------------------------------------------------------------------
# git_invocations / git_subcommands / has_git_subcommand
# ---------------------------------------------------------------------------

# Every spelling of "run this subcommand" that a git global option can wrap.
# `git -C /abs <sub>` is the HOUSE STYLE (~/.claude/command-hygiene.md tells
# agents to prefer `-C` over `cd`), so these are the default path for agent
# commands, not exotic edge cases.
GLOBAL_OPTION_FORMS = [
    "git {sub} target.txt",
    "git -C /abs/repo {sub} target.txt",
    "git -c user.name=agent {sub} target.txt",
    "git --no-pager {sub} target.txt",
    "git --git-dir=/abs/repo/.git {sub} target.txt",
    "git --work-tree /abs/repo {sub} target.txt",
    "git -C /abs/repo -c user.name=agent --no-pager {sub} target.txt",
    # `--attr-source <tree-ish>` takes its value as the next token.
    "git --attr-source HEAD {sub} target.txt",
    "git --attr-source=HEAD {sub} target.txt",
]


class TestGitSubcommandDetection:
    """Global options between `git` and the subcommand must never hide it.

    git-safety-guard gates on the detected subcommand, so a missed `commit`
    is a silently ungated commit.
    """

    @pytest.mark.parametrize("sub", ["commit", "push", "merge", "add"])
    @pytest.mark.parametrize("form", GLOBAL_OPTION_FORMS)
    def test_subcommand_detected_through_global_options(self, sub, form):
        command = form.format(sub=sub)
        result = run_python(
            'from _lib.git import has_git_subcommand; '
            f'print(has_git_subcommand({command!r}, {sub!r}))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "True", f"subcommand missed in: {command}"

    def test_compound_yields_every_invocation(self):
        """`git add f && git -C /a commit` must surface BOTH subcommands."""
        command = "git add file.py && git -C /abs/repo commit -m x"
        result = run_python(
            'from _lib.git import git_subcommands; '
            f'print(sorted(git_subcommands({command!r})))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "['add', 'commit']"

    def test_invocations_carry_remaining_args(self):
        command = "git -C /abs/repo commit -m msg && git push origin main"
        result = run_python(
            'from _lib.git import git_invocations; '
            f'print(git_invocations({command!r}))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == (
            "[('commit', ['-m', 'msg']), ('push', ['origin', 'main'])]"
        )

    def test_unknown_option_is_skipped_as_a_flag_not_a_value_taker(self):
        """An unrecognised `-x` must NOT consume the next token.

        Treating an unknown option as value-consuming would skip past the real
        subcommand and reopen the detection hole this parser exists to close.
        """
        command = "git --bogus-option commit -m x"
        result = run_python(
            'from _lib.git import has_git_subcommand; '
            f'print(has_git_subcommand({command!r}, "commit"))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "True"

    def test_subcommand_argument_is_not_a_subcommand(self):
        """`git log --grep commit` is a log, not a commit."""
        command = "git log --grep commit"
        result = run_python(
            'from _lib.git import git_subcommands, has_git_subcommand; '
            f'print(sorted(git_subcommands({command!r})), '
            f'has_git_subcommand({command!r}, "commit"))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "['log'] False"

    @pytest.mark.parametrize("command", [
        "gitk --all",
        "legit commit -m x",
        "git-foo commit",
    ])
    def test_non_git_binaries_do_not_match(self, command):
        result = run_python(
            'from _lib.git import git_subcommands; '
            f'print(sorted(git_subcommands({command!r})))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "[]"

    def test_bare_git_yields_no_invocation(self):
        result = run_python(
            'from _lib.git import git_invocations; '
            'print(git_invocations("git"))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "[]"

    def test_malformed_quoting_does_not_raise(self):
        """Unbalanced quotes break shlex; the parser must degrade, not explode.

        git-safety-guard blocks CLOSED on an uncaught exception, so a raise here
        would kill every Bash call in the session.
        """
        command = 'git -C "/a commit -m x'
        result = run_python(
            'from _lib.git import has_git_subcommand; '
            f'print(has_git_subcommand({command!r}, "commit"))',
        )
        assert result.returncode == 0, result.stderr
        assert "Traceback" not in result.stderr
        # Fail-safe direction: the commit is still detected, so it stays gated.
        assert result.stdout.strip() == "True"

    @pytest.mark.parametrize("option", [
        "--git-dir=/abs/repo/.git",
        "--git-dir /abs/repo/.git",
    ])
    @pytest.mark.parametrize("sub,other", [("commit", "status"), ("status", "commit")])
    def test_git_dir_pair_proves_real_option_parsing(self, option, sub, other):
        """Same `--git-dir`, two subcommands: each is found, the other is not.

        Pinning `--git-dir=/abs/repo/.git commit` alone would also pass if the
        parser merely noticed the `.git commit` substring. Asserting that the
        SAME option with `status` reports status and NOT commit is what proves
        the option is genuinely consumed.
        """
        command = f"git {option} {sub}"
        result = run_python(
            'from _lib.git import git_subcommands, has_git_subcommand; '
            f'print(sorted(git_subcommands({command!r})), '
            f'has_git_subcommand({command!r}, {other!r}))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == f"['{sub}'] False"

    @pytest.mark.parametrize("command", [
        "git --git-dir=/abs/repo/git commit -m x",
        "git --work-tree=/abs/repo/git commit -m x",
    ])
    def test_option_value_ending_in_git_is_not_a_new_invocation(self, command):
        """An option VALUE ending in `/git` must not read as the git binary.

        `_is_git_token` matches any token ending in `/git`; without the
        leading-dash rejection, `--work-tree=/abs/repo/git` starts a phantom
        second invocation and the option is silently dropped.

        The target dir — not the subcommand — is what this pins. The
        subcommand survives the bug by accident (the phantom invocation simply
        consumes the option token and `commit` becomes the next invocation's
        subcommand), so asserting on it alone would pin nothing. The dropped
        option is what points the safety guard at the wrong repository.
        """
        result = run_python(
            'from _lib.git import git_subcommands, git_global_target_dir; '
            f'print(sorted(git_subcommands({command!r})), '
            f'git_global_target_dir({command!r}))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "['commit'] /abs/repo/git"

    def test_chain_with_glued_separator_still_finds_the_commit(self):
        """`git add f; git commit -m x` — the `;` does not survive tokenising.

        shlex yields [..., 'f;', 'git', 'commit', ...]. If the arg scan did not
        also stop at a git token, the trailing commit would be absorbed as an
        argument to `add` and escape the gate — a false negative.
        """
        command = "git add f; git commit -m x"
        result = run_python(
            'from _lib.git import git_subcommands; '
            f'print(sorted(git_subcommands({command!r})))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "['add', 'commit']"

    def test_has_git_subcommand_accepts_multiple_names(self):
        result = run_python(
            'from _lib.git import has_git_subcommand; '
            'print(has_git_subcommand("git -C /a push origin main", '
            '"commit", "push", "merge"), '
            'has_git_subcommand("git -C /a status", "commit", "push", "merge"))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "True False"

    def test_glued_semicolon_no_space_detects_commit(self):
        """`git commit; echo ok` — the glued `;` must not hide the commit (Fix B).

        Before the tokeniser split unquoted separators, shlex yielded
        [..., 'commit;', 'echo', ...] so the subcommand parsed as 'commit;' and
        has_git_subcommand(..., 'commit') was FALSE — a silently ungated commit.
        Mutation lever: drop the _split_glued_separators call in _tokenize and
        this goes RED.
        """
        command = "git commit; echo ok"
        result = run_python(
            'from _lib.git import has_git_subcommand; '
            f'print(has_git_subcommand({command!r}, "commit"))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "True"

    def test_glued_ampamp_detects_both_subcommands(self):
        """`git add f&&git commit` — a glued `&&` must not fuse `f&&git` (Fix B).

        Old tokenising yielded [..., 'f&&git', 'commit'], so the second commit
        was absorbed and never gated. After splitting the glued `&&` BOTH the add
        and the commit are surfaced.
        """
        command = "git add f&&git commit"
        result = run_python(
            'from _lib.git import git_subcommands; '
            f'print(sorted(git_subcommands({command!r})))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "['add', 'commit']"

    def test_quoted_separator_is_not_split(self):
        """`git commit -m "a;b && c"` — separators INSIDE quotes stay literal (Fix B guard).

        The glued-separator normalisation MUST be quote-aware: a `;`/`&&` inside a
        quoted commit message is message text, not a statement boundary. A naive
        post-shlex split (or a raw substring split) would shred the message into
        several tokens. Mutation lever (verified BOTH directions): make
        _split_glued_separators quote-UNAWARE and this goes RED.
        """
        command = 'git commit -m "a;b && c"'
        result = run_python(
            "import json\n"
            "from _lib.git import _tokenize\n"
            f"print(json.dumps(_tokenize({command!r})))\n"
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == ["git", "commit", "-m", "a;b && c"]


# ---------------------------------------------------------------------------
# git_global_target_dir
# ---------------------------------------------------------------------------

class TestGitGlobalTargetDir:
    @pytest.mark.parametrize("command,expected", [
        ("git -C /abs/repo commit -m x", "/abs/repo"),
        ("git --git-dir=/abs/repo/.git commit -m x", "/abs/repo"),
        ("git --git-dir /abs/repo/.git commit -m x", "/abs/repo"),
        ("git --work-tree /abs/repo status", "/abs/repo"),
        # -C outranks --work-tree, which outranks --git-dir.
        ("git --work-tree /via-work-tree -C /via-c status", "/via-c"),
        ("git --git-dir=/via-git-dir/.git --work-tree /via-work-tree status",
         "/via-work-tree"),
        # First -C wins; reconciling divergent targets is TRK-137 territory.
        ("git -C /first status && git -C /second status", "/first"),
        # Regression: an option value whose last segment is literally "git"
        # must survive. This answered None before _is_git_token learned to
        # reject leading-dash tokens, sending the guard at the wrong repo.
        ("git --git-dir=/abs/repo/git status", "/abs/repo/git"),
        ("git -C /abs/repo/git status", "/abs/repo/git"),
        ("git commit -m x", "None"),
        ("ls -la", "None"),
    ])
    def test_target_dir(self, command, expected):
        result = run_python(
            'from _lib.git import git_global_target_dir; '
            f'print(git_global_target_dir({command!r}))',
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected


# ---------------------------------------------------------------------------
# resolve_command_target_dir — `git -C` awareness
# ---------------------------------------------------------------------------

class TestResolveCommandTargetDirGitOptions:
    """`cd` sets the base directory; `git -C` then applies relative to it."""

    @staticmethod
    def _resolve(command: str, cwd) -> subprocess.CompletedProcess:
        return run_python(
            f"import os; os.chdir({str(cwd)!r})\n"
            "from _lib.git import resolve_command_target_dir\n"
            f"print(resolve_command_target_dir({command!r}))\n"
        )

    @pytest.fixture
    def dirs(self, tmp_path):
        base = tmp_path / "base"
        other = tmp_path / "other"
        base.mkdir()
        other.mkdir()
        (base / "sub").mkdir()
        return base, other

    def test_c_option_without_cd_wins_over_cwd(self, dirs):
        base, other = dirs
        result = self._resolve(f"git -C {other} commit -m x", base)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(other)

    def test_c_option_wins_over_cd(self, dirs):
        base, other = dirs
        result = self._resolve(f"cd {base} && git -C {other} commit -m x", base)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(other)

    def test_relative_c_resolves_against_the_cd_base(self, dirs):
        base, other = dirs
        result = self._resolve(f"cd {base} && git -C sub commit -m x", other)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(base / "sub")

    def test_git_dir_option_resolves_to_worktree_root(self, dirs):
        base, other = dirs
        result = self._resolve(f"git --git-dir={other}/.git commit -m x", base)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(other)

    def test_work_tree_option(self, dirs):
        base, other = dirs
        result = self._resolve(f"git --work-tree {other} status", base)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(other)

    def test_first_of_two_conflicting_c_targets_wins(self, dirs):
        base, other = dirs
        command = f"git -C {other} add f && git -C {base} commit -m x"
        result = self._resolve(command, base)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(other)

    def test_cd_without_c_is_unchanged(self, dirs):
        base, other = dirs
        result = self._resolve(f"cd {base} && git commit -m x", other)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(base)

    def test_no_cd_and_no_c_falls_back_to_cwd(self, dirs):
        base, _other = dirs
        result = self._resolve("git commit -m x", base)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(Path(base).resolve())


# ---------------------------------------------------------------------------
# _git_token_is_head — head-anchored git detection (TRK-048 / TRK-139)
# ---------------------------------------------------------------------------

class TestHeadAnchoredGitDetection:
    """A `git` token in argument position is not an invocation (TRK-048 / TRK-139)."""

    @staticmethod
    def _invocations(command: str):
        result = run_python(
            "import json\n"
            "from _lib.git import git_invocations\n"
            f"print(json.dumps(git_invocations({command!r})))\n"
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    @pytest.mark.parametrize("command", [
        "echo git commit -m x",
        "grep git commit file",
        "ls # git commit here",
        "printf git push",
        'track add "note: git commit -m foo"',
        "python3 -c \"re.search('git commit', x)\"",
    ])
    def test_git_in_argument_position_is_not_an_invocation(self, command):
        """echo/grep/comment/quoted mentions of a git command must parse to []."""
        assert self._invocations(command) == []

    def test_git_inside_a_command_substitution_is_an_invocation(self):
        """`$(git ls-remote ...)` RUNS git, so it is reported like any other call.

        This command used to parse to [] (the `$(git` token was not recognised),
        which is also what let `$(git add .env)` past every gate. A read-only
        subcommand such as ls-remote is reported but trips no gate.
        """
        command = "for s in $(git ls-remote --heads o); do echo $s; done"
        assert [inv[0] for inv in self._invocations(command)] == ["ls-remote"]

    def test_real_leading_commit_still_parsed(self):
        assert self._invocations("git commit -m x") == [["commit", ["-m", "x"]]]

    def test_glued_separator_keeps_second_commit(self):
        """`git add f; git commit -m x` → BOTH invocations.

        Tokenises as [..., 'f;', 'git', 'commit', ...]; the ';' rides on the
        prev token, so the second `git` is head-position via the `prev[-1] in
        ';&|'` clause. Mutation lever: delete that clause and the commit vanishes.
        """
        subs = [inv[0] for inv in self._invocations("git add f; git commit -m x")]
        assert subs == ["add", "commit"]

    def test_env_chdir_wrapper_commit_is_detected(self):
        """`env --chdir=/B git commit` runs a real commit → must be seen.

        The git token follows a dash-option (`--chdir=/B`); over-detecting it as
        head is what lets the branch gate reach it and reject the ambiguous cwd.
        """
        assert self._invocations("env --chdir=/B git commit") == [["commit", []]]

    def test_env_assignment_wrapper_commit_is_detected(self):
        assert self._invocations("env FOO=1 git commit") == [["commit", []]]

    @pytest.mark.parametrize("command", [
        "grep -e git commit file",
        "grep --color git commit f",
    ])
    def test_text_tool_dash_option_arg_is_not_an_invocation(self, command):
        """`grep -e git commit f` — git is grep's ARGUMENT, not a command.

        Regression guard for the blunt `prev.startswith('-')` head rule, which
        promoted the git token merely because its predecessor `-e`/`--color` is a
        dash-option, re-opening the TRK-048 false block (grep matching text that
        contains a git command). The SEGMENT HEAD here is `grep` — not an
        exec-wrapper — so git stays an argument and parses to no invocation.

        Mutation lever (verified BOTH directions): restore
        `if prev.startswith('-'): return True` in _git_token_is_head and this
        goes RED (git_invocations detects a phantom commit).
        """
        assert self._invocations(command) == []

    def test_sudo_wrapper_with_option_commit_is_detected(self):
        """`sudo -u bob git commit` runs a REAL commit past sudo's own option.

        The predecessor `bob` is sudo's `-u` VALUE (not a separator/wrapper/
        assignment), so none of the prev-based boundary clauses fire; only the
        segment-head-is-wrapper clause (`sudo` in _EXEC_WRAPPERS) promotes git to
        head. Before the fix this UNDER-detected — a real commit slipped every
        gate. Mutation lever: drop the segment-head clause and this vanishes.
        """
        assert self._invocations("sudo -u bob git commit -m x") == [["commit", ["-m", "x"]]]

    def test_nice_wrapper_with_option_commit_is_detected(self):
        """`nice -n 10 git commit` — git past nice's `-n` option is a real commit.

        Same mechanism as the sudo case: predecessor `10` is nice's option value,
        so detection depends entirely on the segment head `nice` being a wrapper.
        """
        assert self._invocations("nice -n 10 git commit -m x") == [["commit", ["-m", "x"]]]


# ---------------------------------------------------------------------------
# resolve_branch_check_target — ambiguous-cwd fail-safe (TRK-137)
# ---------------------------------------------------------------------------

class TestResolveBranchCheckTarget:
    """Only three cwd-unambiguous command shapes resolve cleanly (TRK-137)."""

    @staticmethod
    def _resolve(command: str):
        result = run_python(
            "import json\n"
            "from _lib.git import resolve_branch_check_target\n"
            f"root, ambiguous = resolve_branch_check_target({command!r})\n"
            "print(json.dumps([root, ambiguous]))\n"
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    @pytest.mark.parametrize("command", [
        "cd /A && cd /B && git commit",       # >1 dir-change op
        "pushd /B && git commit",             # pushd, not cd
        "env --chdir=/B git commit",          # wrapper carrying --chdir
        "foo && cd /B && git commit",         # non-leading cd
        "cd relative && git commit",          # single relative cd
    ])
    def test_ambiguous_working_dir(self, command):
        root, ambiguous = self._resolve(command)
        assert ambiguous is True
        assert root is None

    def test_absolute_c_target_resolves_clean(self):
        root, ambiguous = self._resolve("git -C /featrepo commit")
        assert ambiguous is False
        assert root == "/featrepo"

    def test_single_leading_absolute_cd_resolves_clean(self):
        root, ambiguous = self._resolve("cd /repo && git add f && git commit")
        assert ambiguous is False
        assert root == "/repo"

    def test_shlex_normalized_cd_resolves(self):
        """D5 pin: `c\\d /B` normalises to `cd /B` under shlex → clean /B."""
        root, ambiguous = self._resolve(r"c\d /B && git commit")
        assert ambiguous is False
        assert root == "/B"

    # --- Fix A: unquoted grouping / substitution is fail-safe ambiguous ---

    def test_subshell_cd_commit_is_ambiguous(self):
        """`(cd /repo && git commit)` — a subshell hides the real cwd (Fix A).

        The `cd` runs in a subshell, so `_find_dir_change_ops` never saw it and
        the resolver wrongly answered (cwd, False), checking the WRONG repo. An
        unquoted grouping construct must fail-safe block. Mutation lever: remove
        the _has_unquoted_grouping_or_substitution guard and this goes RED
        (resolver returns a concrete cwd, ambiguous False).
        """
        root, ambiguous = self._resolve("(cd /repo && git commit)")
        assert ambiguous is True
        assert root is None

    def test_brace_group_cd_commit_is_ambiguous(self):
        """`{ cd /repo && git commit; }` — a brace group is equally opaque (Fix A)."""
        root, ambiguous = self._resolve("{ cd /repo && git commit; }")
        assert ambiguous is True
        assert root is None

    def test_command_substitution_is_ambiguous(self):
        """`echo $(git commit)` — an unquoted `$(` is a substitution → block (Fix A)."""
        root, ambiguous = self._resolve("echo $(git commit)")
        assert ambiguous is True
        assert root is None

    def test_backtick_substitution_is_ambiguous(self):
        """A backtick command substitution is fail-safe ambiguous (Fix A)."""
        root, ambiguous = self._resolve("echo `git commit`")
        assert ambiguous is True
        assert root is None

    def test_conventional_commit_scope_parens_not_blocked(self):
        """`git commit -m "fix(parser): tidy (again)"` — quoted parens resolve clean.

        The Fix A grouping guard MUST be quote-aware: literal parens inside a
        conventional-commit scope message are NOT a shell grouping construct and
        must NOT be blocked. Mutation lever (verified BOTH directions): make the
        grouping guard a raw `"(" in command` substring scan and this goes RED
        (every scoped conventional-commit message would be falsely blocked).
        """
        root, ambiguous = self._resolve('git commit -m "fix(parser): tidy (again)"')
        assert ambiguous is False
        assert root is not None

    def test_c_option_with_scoped_message_resolves(self):
        """`git -C /feat commit -m "feat(x): y"` → resolves /feat, not ambiguous."""
        root, ambiguous = self._resolve('git -C /feat commit -m "feat(x): y"')
        assert ambiguous is False
        assert root == "/feat"

    # --- Fix B: a glued `cd` separator still resolves cleanly ---

    def test_glued_cd_semicolon_resolves_clean(self):
        """`cd /repo; git commit` — the glued `;` must not blur the cd target (Fix B).

        Old tokenising left the cd path as '/repo;', which the resolver could not
        confirm, so it fell to (None, True). After splitting the glued `;` the
        single leading absolute cd resolves cleanly and the commit is allowed to
        proceed to the branch check.
        """
        root, ambiguous = self._resolve("cd /repo; git commit")
        assert ambiguous is False
        assert root is not None

    # --- Fix C: a dir-change AFTER the last gated git op is not ambiguous ---

    def test_post_commit_cd_resolves_clean(self):
        """`git commit && cd /tmp` — the `cd` runs AFTER the commit (Fix C).

        A dir-change positioned after the last gated git op cannot affect that
        op's cwd, so it must NOT make the working dir ambiguous. Mutation lever:
        remove the post-last-gated-op filter and this goes RED ((None, True)).
        """
        root, ambiguous = self._resolve("git commit && cd /tmp")
        assert ambiguous is False
        assert root is not None

    def test_leading_cd_then_post_commit_cd_resolves_clean(self):
        """`cd /repo && git commit && cd /tmp` — only the leading cd counts (Fix C)."""
        root, ambiguous = self._resolve("cd /repo && git commit && cd /tmp")
        assert ambiguous is False
        assert root == "/repo"

    def test_pre_commit_multi_cd_still_ambiguous(self):
        """`cd /A && cd /B && git commit` — two cds BEFORE the commit stay ambiguous (Fix C guard).

        Fix C must not weaken the genuine multi-cd case: both cds precede the
        commit and either could be its cwd, so the guard cannot confirm the repo.
        """
        root, ambiguous = self._resolve("cd /A && cd /B && git commit")
        assert ambiguous is True
        assert root is None


# ---------------------------------------------------------------------------
# Exception totality — parser + resolver never raise (hook blocks closed)
# ---------------------------------------------------------------------------

class TestBranchCheckExceptionTotality:
    """A NUL byte or symlink loop must return, never propagate (fail-safe block)."""

    def test_nul_command_does_not_raise_in_parser(self):
        result = run_python(
            "import json\n"
            "from _lib.git import git_invocations, _parse_invocations, _tokenize\n"
            "cmd = 'git -C /ab' + chr(0) + 'cd commit'\n"
            "a = git_invocations(cmd)\n"
            "b = _parse_invocations(_tokenize(cmd))\n"
            "print(json.dumps([isinstance(a, list), isinstance(b, list)]))\n"
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == [True, True]

    def test_nul_command_resolver_is_ambiguous(self):
        result = run_python(
            "import json\n"
            "from _lib.git import resolve_branch_check_target\n"
            "cmd = 'git -C /ab' + chr(0) + 'cd commit'\n"
            "root, ambiguous = resolve_branch_check_target(cmd)\n"
            "print(json.dumps([root, ambiguous]))\n"
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == [None, True]

    def test_symlink_loop_resolver_is_ambiguous(self, tmp_path):
        loop_a = tmp_path / "a"
        loop_b = tmp_path / "b"
        loop_a.symlink_to(loop_b)
        loop_b.symlink_to(loop_a)
        result = run_python(
            "import json\n"
            "from _lib.git import resolve_branch_check_target\n"
            f"root, ambiguous = resolve_branch_check_target('git -C {loop_a}/x commit')\n"
            "print(json.dumps([root, ambiguous]))\n"
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == [None, True]


# ---------------------------------------------------------------------------
# Plan Task 15: switches_to_protected_branch, PushVerdict, classify_push
# ---------------------------------------------------------------------------

def _run_git(args: list[str], cwd: Path) -> None:
    """Run a real git command in *cwd*; fail the test if git fails."""
    subprocess.run(
        ["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@test.com",
             "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@test.com"},
    )


def _clone_on_branch(root: Path, branch: str, upstream: str | None) -> Path:
    """Build a bare origin and a clone with `main` pushed, then start *branch* in it.

    *upstream* is None (no upstream), "own" (tracking `origin/<branch>`) or
    "main" (tracking `origin/main`). Returns the clone.
    """
    root.mkdir(parents=True, exist_ok=True)
    origin = root / "origin.git"
    _run_git(["init", "--bare", "-b", "main", str(origin)], root)
    clone = root / "clone"
    _run_git(["init", "-b", "main", str(clone)], root)
    (clone / "README.md").write_text("# clone\n")
    _run_git(["add", "README.md"], clone)
    _run_git(["commit", "-m", "chore: initial"], clone)
    _run_git(["remote", "add", "origin", str(origin)], clone)
    _run_git(["push", "-u", "origin", "main"], clone)
    _run_git(["checkout", "-b", branch], clone)
    if upstream == "own":
        _run_git(["push", "-u", "origin", branch], clone)
    elif upstream == "main":
        _run_git(["branch", "--set-upstream-to=origin/main"], clone)
    return clone


def _classify_push_from(process_cwd: Path, command: str) -> list:
    """classify_push(command, None) in a child whose working directory is *process_cwd*."""
    result = subprocess.run(
        ["python3", "-c",
         f"import sys; sys.path.insert(0, {str(HOOKS_DIR)!r})\n"
         "import json\n"
         "from _lib import git\n"
         f"print(json.dumps(git.classify_push({command!r}, None)))\n"],
        capture_output=True, text=True, timeout=30, cwd=str(process_cwd),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def clone_tracking_main(tmp_path_factory):
    """A clone on `feature-a`, which tracks `origin/main`. Never modified by a test."""
    return _clone_on_branch(tmp_path_factory.mktemp("tracking-main"), "feature-a", "main")


@pytest.fixture(scope="module")
def clone_tracking_own(tmp_path_factory):
    """A clone on `feature`, which tracks `origin/feature`. Never modified by a test."""
    return _clone_on_branch(tmp_path_factory.mktemp("tracking-own"), "feature", "own")


class TestClassifyPush:
    def test_verdict_is_a_push_verdict_with_the_two_named_fields(self):
        # Act
        fields = _git_lib("git.classify_push('git push origin HEAD:main', None)._asdict()")
        is_verdict = _git_lib(
            "isinstance(git.classify_push('git push origin HEAD:main', None), git.PushVerdict)"
        )
        # Assert
        assert fields == {"action": "block_protected", "detail": "HEAD:main"}
        assert is_verdict is True

    @pytest.mark.parametrize("command,expected", [
        ("git push origin feature", ["allow", ""]),
        ("git push -u origin HEAD", ["allow", ""]),
        ("git status", ["allow", ""]),
        ("echo git push origin main", ["allow", ""]),
        ('git commit -m "git push origin main"', ["allow", ""]),
        ("git push origin HEAD:main", ["block_protected", "HEAD:main"]),
        ("git push origin +main", ["block_protected", "+main"]),
        ("git push origin feature:refs/heads/master", ["block_protected", "feature:refs/heads/master"]),
        ("git push -d origin main", ["block_protected", "main"]),
        ("git push --all", ["block_protected", "--all"]),
        ("git push --mirror origin", ["block_protected", "--mirror"]),
        ('git push origin "$BRANCH"', ["block_unreadable", "$BRANCH"]),
        ("git push origin feature:", ["block_unreadable", "feature:"]),
        ("git push origin HEAD:refs/for/main", ["block_unreadable", "HEAD:refs/for/main"]),
        ('git push origin "feature', ["block_unreadable", "unbalanced quote"]),
        # Several refspecs, several pushes: the worst verdict wins.
        ('git push origin "$BRANCH" main', ["block_protected", "main"]),
        ("git push origin feature && git push origin HEAD:main", ["block_protected", "HEAD:main"]),
        # A second line is a separate command, never a refspec.
        ("git push origin feature\nmain", ["allow", ""]),
        # A brace list or a glob is expanded by the shell: `:main :master`.
        ("git push origin :ma{in,ster}", ["block_unreadable", ":ma{in,ster"]),
        ("git push origin --delete ma{in,ster}", ["block_unreadable", "ma{in,ster"]),
        ("git push origin -d ma{in,ster}", ["block_unreadable", "ma{in,ster"]),
        ("git push origin {main,feature}", ["block_unreadable", "{main,feature"]),
        ("git push origin HEAD:ma?n", ["block_unreadable", "HEAD:ma?n"]),
        ("git push origin 'ma[i]n'", ["block_unreadable", "ma[i]n"]),
        ("git push origin :ma[i]n", ["block_unreadable", ":ma[i]n"]),
        ("git push {origin,upstream} feature", ["block_unreadable", "{origin,upstream"]),
        ("{ git push origin feature; }", ["allow", ""]),
        ("{ git push origin :old-feature; }", ["allow", ""]),
    ])
    def test_explicit_refspec_verdict_does_not_depend_on_cwd(self, command, expected, tmp_path):
        # Act
        without_cwd = _git_lib(f"git.classify_push({command!r}, None)")
        with_cwd = _git_lib(f"git.classify_push({command!r}, {str(tmp_path)!r})")
        # Assert
        assert without_cwd == expected
        assert with_cwd == expected

    @pytest.mark.parametrize("command,option", [
        ("git push --repo=origin feature", "--repo=origin"),
        ("git push origin --delete=main", "--delete=main"),
    ])
    def test_unreadable_option_without_a_refspec_also_consults_the_repository(
        self, command, option, clone_tracking_own, clone_tracking_main
    ):
        """Neither command names a refspec (`feature` is read as the remote), so
        the branch's upstream is looked up too and the worse verdict wins."""
        # Act
        on_own = _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_own)!r})")
        on_main = _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_main)!r})")
        from_own = _classify_push_from(clone_tracking_own, command)
        from_main = _classify_push_from(clone_tracking_main, command)
        # Assert
        assert on_own == ["block_unreadable", option]
        assert on_main == ["block_protected", "origin/main"]
        assert from_own == ["block_unreadable", option]
        assert from_main == ["block_protected", "origin/main"]

    @pytest.mark.parametrize("command", ["git push", "git push origin", "git push -u"])
    def test_no_refspec_on_a_branch_tracking_origin_main_is_protected(
        self, command, clone_tracking_main
    ):
        # Act
        verdict = _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_main)!r})")
        # Assert
        assert verdict == ["block_protected", "origin/main"]

    def test_no_refspec_on_a_branch_tracking_its_own_remote_branch_is_allowed(
        self, clone_tracking_own
    ):
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone_tracking_own)!r})")
        # Assert
        assert verdict == ["allow", ""]

    def test_no_refspec_with_no_upstream_is_allowed(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "no-upstream", "feature-b", None)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["allow", ""]

    def test_no_refspec_on_a_detached_head_is_allowed(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "detached", "feature-b", None)
        _run_git(["checkout", "--detach"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["allow", ""]

    def test_no_refspec_with_push_default_upstream_is_protected(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "upstream-mode", "feature-a", "main")
        _run_git(["config", "push.default", "upstream"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["block_protected", "origin/main"]

    def test_no_refspec_with_push_default_matching_is_unreadable(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "matching", "feature", "own")
        _run_git(["config", "push.default", "matching"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["block_unreadable", "push.default=matching"]

    def test_no_refspec_with_a_configured_remote_push_refspec_is_unreadable(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "remote-push", "feature", "own")
        _run_git(["config", "remote.origin.push", "refs/heads/*:refs/heads/*"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["block_unreadable", "remote.origin.push"]

    def test_no_refspec_without_cwd_is_resolved_in_the_process_working_directory(
        self, clone_tracking_main, clone_tracking_own
    ):
        # Act
        from_tracking_main = _classify_push_from(clone_tracking_main, "git push")
        from_tracking_own = _classify_push_from(clone_tracking_own, "git push")
        # Assert
        assert from_tracking_main == ["block_protected", "origin/main"]
        assert from_tracking_own == ["allow", ""]

    def test_timeout_is_unreadable(self, clone_tracking_own):
        # Act
        timed_out = _git_lib(
            f"git.classify_push('git push', {str(clone_tracking_own)!r}, timeout=0)"
        )
        in_time = _git_lib(f"git.classify_push('git push', {str(clone_tracking_own)!r})")
        # Assert
        assert timed_out == ["block_unreadable", "git did not answer in time"]
        assert in_time == ["allow", ""]

    def test_timeout_does_not_touch_an_explicit_refspec(self, clone_tracking_own):
        # Act
        verdict = _git_lib(
            f"git.classify_push('git push origin feature', {str(clone_tracking_own)!r}, timeout=0)"
        )
        # Assert
        assert verdict == ["allow", ""]


class TestSwitchesToProtectedBranch:
    @pytest.mark.parametrize("command,expected", [
        ("git checkout main", True),
        ("git switch main", True),
        ("git switch master", True),
        ("git checkout -B main origin/main", True),
        ("git switch -C main origin/main", True),
        ("git checkout --orphan main", True),
        ("git log && git checkout main", True),
        ("git status\ngit checkout main", True),
        ("git -C /repo checkout main", True),
        ("(git checkout main)", True),
        # Not the first positional: an option value sits in front of it.
        ("git checkout --conflict merge main", True),
        # `git checkout --track origin/main` creates and checks out a local main.
        ("git checkout --track origin/main", True),
        # Nothing follows the `--`, so this is still a switch.
        ("git checkout main --", True),
        # Unreadable targets: each may be main.
        ("git checkout -", True),
        ('git checkout "$BASE"', True),
        ("git checkout $BASE", True),
        ("git checkout `cat base.txt`", True),
        ("git checkout @{-1}", True),
        # A parse failure leaves nothing to rely on.
        ('git checkout "main', True),
        # A new branch that merely starts from main.
        ("git checkout -b feature2 main", False),
        ("git switch -c feature2 main", False),
        ("git switch --create feature2 main", False),
        # A file restore, a detached checkout.
        ("git checkout main -- README.md", False),
        ("git checkout -- main", False),
        ("git checkout --detach main", False),
        ("git switch -d main", False),
        # Other branches and other commands.
        ("git checkout feature", False),
        ("git checkout maintenance", False),
        ("git checkout origin/main", False),
        ("git checkout '$BASE'", False),
        ("git status", False),
        ("git merge main", False),
        ("echo git checkout main", False),
        ('git commit -m "git checkout main"', False),
        ("", False),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(f"git.switches_to_protected_branch({command!r})") is expected


class TestPushAndSwitchHelpersNeverRaise:
    @pytest.mark.parametrize("expression,expected", [
        ("git.classify_push(None, None)", ["allow", ""]),
        ("git.classify_push('', None)", ["allow", ""]),
        ("git.classify_push('git push origin ' + 'a' * 100000, None)", ["allow", ""]),
        ("git.classify_push('git push origin main ' + 'a ' * 50000, None)", ["block_protected", "main"]),
        ("git.classify_push(['git', 'push'], None)", ["allow", ""]),
        ("git.switches_to_protected_branch(None)", False),
        ("git.switches_to_protected_branch('')", False),
        ("git.switches_to_protected_branch('git checkout ' + 'a' * 100000)", False),
        ("git.switches_to_protected_branch('x ' * 50000 + '&& git checkout main')", True),
        ("git.switches_to_protected_branch(['git', 'checkout', 'main'])", False),
    ])
    def test_odd_input_gets_an_answer(self, expression, expected):
        assert _git_lib(expression) == expected


class TestBranchCheckTargetWithALiveValue:
    @pytest.mark.parametrize("command", [
        'git -C "$(pwd)" commit -m "fix: x"',
        'git -C "$PWD" push',
        'git -C "${PWD}" merge feature',
        'git --git-dir="$PWD/.git" rebase main',
        'git --work-tree "$PWD" pull',
    ])
    def test_live_global_target_is_ambiguous(self, command):
        assert _git_lib(f"git.resolve_branch_check_target({command!r})") == [None, True]

    def test_literal_dollar_in_a_global_target_is_a_plain_directory(self, tmp_path):
        # Arrange
        command = f"git -C '{tmp_path}/$literal' commit -m x"
        # Act
        root, ambiguous = _git_lib(f"git.resolve_branch_check_target({command!r})")
        # Assert
        assert ambiguous is False
        assert root.endswith("$literal")


# ---------------------------------------------------------------------------
# Plan Task 15, audit round 1
# ---------------------------------------------------------------------------

class TestSwitchOptionClusters:
    @pytest.mark.parametrize("command,expected", [
        ("git checkout -Bmain", True),
        ("git switch -Cmain", True),
        ("git checkout -qBmain", True),
        ("git checkout -Bmain origin/main", True),
        ("git checkout -qB main", True),
        ("git checkout --detach --no-detach main", True),
        ("git checkout -bfix main", False),
        ("git checkout -qb x main", False),
        ("git switch -qcfix main", False),
        ("git checkout --no-detach --detach main", False),
        ("git switch -qd main", False),
        ("git checkout -q feature", False),
        ("git checkout -q main", True),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(f"git.switches_to_protected_branch({command!r})") is expected


class TestSwitchBeforeAGatedOperation:
    @pytest.mark.parametrize("command,expected", [
        ("git checkout main && git merge feature", True),
        ("git checkout main\ngit commit -m x", True),
        ("git commit -m x && git checkout main && git push", True),
        ("git checkout main && git pull", True),
        ("if git checkout main; then git merge feature; fi", True),
        # Inside a substitution the order is not known.
        ('git merge other && echo "$(git checkout main)"', True),
        ('git checkout main && echo "$(git merge other)"', True),
        ("git push -u origin HEAD && git checkout main", False),
        ("git commit -m x && git checkout main", False),
        ("git merge other; git checkout main", False),
        ("git checkout main", False),
        ("git checkout main && git pull --ff-only", False),
        ("git checkout main && git push origin -d old-feature", False),
        ("git checkout main && git status", False),
        ("git checkout feature && git commit -m x", False),
        ("git commit -m x", False),
        ("", False),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(
            f"git.switches_to_protected_branch_before_gated_operation({command!r})"
        ) is expected

    @pytest.mark.parametrize("expression", [
        "git.switches_to_protected_branch_before_gated_operation(None)",
        "git.switches_to_protected_branch_before_gated_operation(['git'])",
        "git.switches_to_protected_branch_before_gated_operation('git checkout main && ' + 'x ' * 50000)",
    ])
    def test_odd_input_is_false(self, expression):
        assert _git_lib(expression) is False


class TestBranchGatedOperations:
    @pytest.mark.parametrize("command,expected", [
        ("git commit -m x", ["commit"]),
        ("git add f && git commit -m x && git push", ["commit", "push"]),
        ("git pull", ["pull"]),
        ("git pull --ff-only", []),
        ("git pull --ff-only -s ours", ["pull"]),
        ("git pull --ff-only --strategy=ours", ["pull"]),
        ("git pull --ff-only --strategy ours . feature", ["pull"]),
        ("git pull --ff-only --stat", []),
        ("git rebase main", ["rebase"]),
        ("git merge feature", ["merge"]),
        ("git push origin :old", []),
        ("git push origin :old && git push origin feature", ["push"]),
        ("git status", []),
        ("", []),
    ])
    def test_operations(self, command, expected):
        assert _git_lib(f"sorted(git.branch_gated_operations({command!r}))") == expected

    def test_non_string_has_none(self):
        assert _git_lib("sorted(git.branch_gated_operations(None))") == []


class TestIsDeleteOnlyPush:
    @pytest.mark.parametrize("command,expected", [
        ("git push origin --delete old", True),
        ("git push origin -d old", True),
        ("git push -d origin old other", True),
        ("git push origin :old", True),
        ("git push origin :old :other 2>&1", True),
        ("git push -fd origin old", True),
        ("(git push origin :old)", True),
        ("git push origin --del old", True),
        ("git push origin HEAD --delete --no-delete", False),
        ("git push --delete --no-delete origin HEAD", False),
        ("git push -d --no-delete -u origin HEAD", False),
        ("git push origin HEAD -o -d", False),
        ("git push --push-option -d origin HEAD", False),
        ("git push origin :old feature", False),
        ("git push origin feature", False),
        ("git push origin -d", False),
        ("git push", False),
        ("git push origin :old && git push origin feature", False),
        ("git status", False),
        ("", False),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(f"git.is_delete_only_push({command!r})") is expected

    def test_non_string_is_false(self):
        assert _git_lib("git.is_delete_only_push(None)") is False


class TestClassifyPushWithConfigFromTheSameCommand:
    @pytest.mark.parametrize("command,detail", [
        ("git -c push.default=matching push", "-c push.default=matching"),
        ("git -c remote.origin.push=refs/heads/feature:refs/heads/main push origin",
         "-c remote.origin.push=refs/heads/feature:refs/heads/main"),
        ("git --config-env=push.default=MODE push", "--config-env push.default=MODE"),
        ("git config push.default matching && git push", "`git config` earlier in the same command"),
        ("git branch -u origin/main && git push", "`git branch` earlier in the same command"),
        ("git branch --set-upstream-to origin/main; git push",
         "`git branch` earlier in the same command"),
        ("git remote add other ../x.git\ngit push", "`git remote` earlier in the same command"),
        ('echo "$(git config push.default matching)" && git push',
         "`git config` earlier in the same command"),
    ])
    def test_no_refspec_push_is_unreadable(self, command, detail, clone_tracking_own):
        # Act
        verdict = _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_own)!r})")
        # Assert
        assert verdict == ["block_unreadable", detail]

    @pytest.mark.parametrize("command", [
        "git -c x.y=z push -u origin HEAD",
        "git config user.name x && git push origin feature",
        "git push && git config user.name x",
        "git branch -d old && git push",
        "git branch && git push",
        "git -c core.pager=cat log && git push",
    ])
    def test_other_commands_are_allowed(self, command, clone_tracking_own):
        # Act
        verdict = _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_own)!r})")
        # Assert
        assert verdict == ["allow", ""]


class TestImplicitPushDestinationIsReadExactly:
    def test_local_branch_named_like_the_tracking_ref(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "shadow", "feature-a", "main")
        _run_git(["config", "push.default", "upstream"], clone)
        _run_git(["branch", "origin/main"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["block_protected", "origin/main"]

    @pytest.mark.parametrize("push_default", ["upstream", "simple"])
    def test_branch_tracking_local_main(self, push_default, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "local", "feature-l", None)
        _run_git(["branch", "--set-upstream-to=main"], clone)
        _run_git(["config", "push.default", push_default], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["block_protected", "./main"]

    def test_branch_tracking_origin_main_with_push_default_current_goes_to_its_own_name(
        self, tmp_path
    ):
        # Arrange
        clone = _clone_on_branch(tmp_path / "current", "feature-a", "main")
        _run_git(["config", "push.default", "current"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["allow", ""]

    def test_no_upstream_with_push_default_current_is_allowed(self, tmp_path):
        # Arrange
        clone = _clone_on_branch(tmp_path / "current-no-upstream", "feature-b", None)
        _run_git(["config", "push.default", "current"], clone)
        # Act
        verdict = _git_lib(f"git.classify_push('git push', {str(clone)!r})")
        # Assert
        assert verdict == ["allow", ""]

    def test_directory_that_is_not_a_repository_is_allowed(self):
        # Act: git refuses the push there itself.
        verdict = _git_lib("git.classify_push('git push', '/')")
        # Assert
        assert verdict == ["allow", ""]


class TestShellKeywordsAndPrefixCommands:
    @pytest.mark.parametrize("command,expected", [
        ("if git commit -m x; then echo ok; fi", [["commit", ["-m", "x"]]]),
        ("while git pull; do :; done", [["pull", []]]),
        ("until git pull; do sleep 1; done", [["pull", []]]),
        ("if false; then :; elif git merge f; then :; fi", [["merge", ["f"]]]),
        ("if ! git merge f; then :; fi", [["merge", ["f"]]]),
        ("if env -i git commit -m x; then :; fi", [["commit", ["-m", "x"]]]),
        ("case x in x) git commit -m y;; esac", [["commit", ["-m", "y"]]]),
        ("case x in a) echo hi;; b) git add -A;; esac", [["add", ["-A"]]]),
        ("rtk git push origin main", [["push", ["origin", "main"]]]),
        ("noglob git commit -m x", [["commit", ["-m", "x"]]]),
        ("nocorrect git commit -m x", [["commit", ["-m", "x"]]]),
        # A keyword in argument position is a word.
        ("echo if git push origin main", []),
        ("echo while git commit -m x", []),
        ("grep until git commit f", []),
        ('case "$x" in a) echo hi;; esac', []),
    ])
    def test_invocations(self, command, expected):
        assert _git_lib(f"git.git_invocations({command!r})") == expected


# ---------------------------------------------------------------------------
# Plan Task 15, audit round 2
# ---------------------------------------------------------------------------

class TestNarrowedPushConfigRule:
    @pytest.mark.parametrize("command", [
        "git config --get x && git push",
        "git config user.email a@b.c && git push",
        "git config --list && git push",
        "git remote -v && git push",
        "git remote get-url origin && git push",
        "git remote show origin && git push",
        "git -c core.pager=cat push",
        "git -c credential.helper= push",
    ])
    def test_allowed(self, command, clone_tracking_own):
        assert _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_own)!r})") == ["allow", ""]

    @pytest.mark.parametrize("command,detail", [
        ("git config push.default matching && git push", "`git config` earlier in the same command"),
        ('git config "$KEY" v && git push', "`git config` earlier in the same command"),
        ("git config --file f user.name x && git push", "`git config` earlier in the same command"),
        ("git remote set-url origin x && git push", "`git remote` earlier in the same command"),
        ("git -c push.default=upstream push", "-c push.default=upstream"),
        ("git -c core.pager=cat -c remote.pushDefault=x push", "-c remote.pushDefault=x"),
        ('git -c "$X" push', "-c $X"),
        ("git --config-env=a.b=X push", "--config-env a.b=X"),
    ])
    def test_unreadable(self, command, detail, clone_tracking_own):
        assert _git_lib(f"git.classify_push({command!r}, {str(clone_tracking_own)!r})") == [
            "block_unreadable", detail,
        ]


class TestProxyWrapperFirstWord:
    @pytest.mark.parametrize("command,expected", [
        ("rtk git push origin main", [["push", ["origin", "main"]]]),
        ("rtk proxy git push origin main", [["push", ["origin", "main"]]]),
        ("noglob git add -A", [["add", ["-A"]]]),
        ("if nocorrect git commit -m x; then :; fi", [["commit", ["-m", "x"]]]),
        ("rtk grep git commit f", []),
        ("rtk grep -c git add .", []),
        ("rtk wc -l git push origin main", []),
        ("noglob echo git push origin main", []),
        ("echo rtk git push origin main", []),
        ("echo proxy git push", []),
        # The older wrappers are unchanged.
        ("sudo -u bob git commit -m x", [["commit", ["-m", "x"]]]),
        ("nice -n 10 git commit -m x", [["commit", ["-m", "x"]]]),
    ])
    def test_invocations(self, command, expected):
        assert _git_lib(f"git.git_invocations({command!r})") == expected


class TestBackgroundOperatorOrder:
    @pytest.mark.parametrize("command,expected", [
        ("sleep 2 && git commit -m x & git checkout main; wait", True),
        ("git commit -m x & git checkout main", True),
        ("git commit -m x && git checkout main", False),
        ("git commit -m x 2>&1 && git checkout main", False),
        ("git commit -m x &>/dev/null && git checkout main", False),
        ("git commit -m x |& cat && git checkout main", False),
    ])
    def test_truth_table(self, command, expected):
        assert _git_lib(
            f"git.switches_to_protected_branch_before_gated_operation({command!r})"
        ) is expected


# ---------------------------------------------------------------------------
# update_state: read-modify-write under an exclusive lock (plan Task 16)
# ---------------------------------------------------------------------------

def _update_state_in_child(path: Path, mutate_body: str, *, default: str = "{}",
                           lock_timeout: float = 2.0) -> subprocess.CompletedProcess:
    """Call the real `state.update_state` in a child process; it prints the return value.

    *mutate_body* is the body of `mutate(state)`, one statement per line.
    """
    body = "\n".join(f"    {line}" for line in mutate_body.splitlines())
    return run_python(
        "import json\n"
        "from pathlib import Path\n"
        "from _lib import state as state_lib\n"
        "def mutate(state):\n"
        f"{body}\n"
        f"written = state_lib.update_state(Path({str(path)!r}), {default}, mutate, "
        f"lock_timeout={lock_timeout!r})\n"
        "print(json.dumps(written))\n"
    )


def _failure_lines(path: Path) -> list[str]:
    failed = path.with_name(path.name + ".write-failed")
    return failed.read_text().splitlines() if failed.exists() else []


class TestUpdateStateWithTheLockHeld:
    """U1: a writer that cannot take the lock leaves the state file alone."""

    @pytest.mark.parametrize("existing", [None, '{"items": ["kept"]}'])
    def test_lock_held_elsewhere_means_no_write_and_one_failure_line(self, tmp_path, existing):
        import fcntl

        # Arrange
        path = tmp_path / "state.json"
        if existing is not None:
            path.write_text(existing)
        lock_path = path.with_name(path.name + ".lock")
        with lock_path.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            # Act
            blocked = _update_state_in_child(
                path, "state['items'] = ['overwritten']", lock_timeout=0.3,
            )
            # Assert
            assert blocked.returncode == 0, blocked.stderr
            assert json.loads(blocked.stdout) is False
            if existing is None:
                assert not path.exists()
            else:
                assert path.read_text() == existing
            lines = _failure_lines(path)
            assert len(lines) == 1, lines
            assert float(lines[0]) > 0
            fcntl.flock(held, fcntl.LOCK_UN)

        # Act: the lock is free again
        written = _update_state_in_child(path, "state['items'] = ['written']")
        # Assert
        assert written.returncode == 0, written.stderr
        assert json.loads(written.stdout) is True
        assert json.loads(path.read_text()) == {"items": ["written"]}
        assert len(_failure_lines(path)) == 1


class TestUpdateStateUnderRealConcurrency:
    """U2: 20 processes appending at once lose nothing."""

    def test_twenty_concurrent_writers_all_land(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        code = (
            f"import sys; sys.path.insert(0, {str(HOOKS_DIR)!r})\n"
            "from pathlib import Path\n"
            "from _lib import state as state_lib\n"
            "item = sys.argv[1]\n"
            "def mutate(state):\n"
            "    state.setdefault('items', []).append(item)\n"
            f"written = state_lib.update_state(Path({str(path)!r}), {{}}, mutate, lock_timeout=30.0)\n"
            "sys.exit(0 if written else 1)\n"
        )
        # Act
        writers = [
            subprocess.Popen(["python3", "-c", code, f"item-{number}"])
            for number in range(20)
        ]
        exit_codes = [writer.wait(timeout=60) for writer in writers]
        # Assert
        assert exit_codes == [0] * 20
        items = json.loads(path.read_text())["items"]
        assert sorted(items) == sorted(f"item-{number}" for number in range(20))
        assert _failure_lines(path) == []
        leftovers = sorted(
            entry.name for entry in tmp_path.iterdir()
            if entry.name not in {"state.json", "state.json.lock"}
        )
        assert leftovers == [], f"temp files left behind: {leftovers}"


_WRITE_FAILED_LIMIT_BYTES = 64 * 1024


class TestWriteFailureFileStaysSmall:
    """U4 (plan Task 17): a successful update cuts a failure file that has grown
    past 64 kB down to its last line."""

    @staticmethod
    def _failed(path: Path) -> Path:
        return path.with_name(path.name + ".write-failed")

    @staticmethod
    def _failure_lines_over_the_limit() -> list[str]:
        lines = [f"{1_700_000_000 + number}.25" for number in range(6000)]
        assert len("\n".join(lines)) > _WRITE_FAILED_LIMIT_BYTES
        return lines

    def test_large_failure_file_is_cut_to_its_last_line(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        lines = self._failure_lines_over_the_limit()
        self._failed(path).write_text("\n".join(lines) + "\n")
        # Act
        written = _update_state_in_child(path, "state['x'] = 1")
        # Assert
        assert json.loads(written.stdout) is True
        assert self._failed(path).read_text() == lines[-1] + "\n"

    def test_failure_file_at_the_limit_is_left_alone(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        content = ("1700000000.25\n" * 6000)[:_WRITE_FAILED_LIMIT_BYTES]
        self._failed(path).write_text(content)
        assert self._failed(path).stat().st_size == _WRITE_FAILED_LIMIT_BYTES
        # Act
        written = _update_state_in_child(path, "state['x'] = 1")
        # Assert
        assert json.loads(written.stdout) is True
        assert self._failed(path).read_text() == content

    def test_failed_update_appends_and_does_not_cut(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        lines = self._failure_lines_over_the_limit()
        self._failed(path).write_text("\n".join(lines) + "\n")
        # Act
        result = _update_state_in_child(path, "raise RuntimeError('boom')")
        # Assert
        assert json.loads(result.stdout) is False
        after = self._failed(path).read_text().splitlines()
        assert after[:-1] == lines
        assert float(after[-1]) > float(lines[-1])

    def test_symlinked_failure_file_is_not_cut_through_the_link(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        target = tmp_path / "elsewhere.txt"
        content = "\n".join(self._failure_lines_over_the_limit()) + "\n"
        target.write_text(content)
        self._failed(path).symlink_to(target)
        # Act
        written = _update_state_in_child(path, "state['x'] = 1")
        # Assert
        assert json.loads(written.stdout) is True
        assert target.read_text() == content


class TestUpdateStateNeverRaises:
    """U3: every failure is a False return, never an exception."""

    def test_unwritable_directory(self, tmp_path):
        # Arrange
        locked_dir = tmp_path / "locked"
        locked_dir.mkdir()
        path = locked_dir / "state.json"
        locked_dir.chmod(0o555)
        try:
            # Act
            result = _update_state_in_child(path, "state['x'] = 1", lock_timeout=0.2)
        finally:
            locked_dir.chmod(0o755)
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert list(locked_dir.iterdir()) == []

    def test_missing_directory(self, tmp_path):
        # Arrange
        path = tmp_path / "absent" / "state.json"
        # Act
        result = _update_state_in_child(path, "state['x'] = 1", lock_timeout=0.2)
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert not path.parent.exists()

    @pytest.mark.parametrize(
        "corrupt", ["not valid json {{{", "[1, 2]", "", "[" * 100000],
        ids=["not-json", "a-list", "empty", "nested-too-deep"],
    )
    def test_corrupt_file_is_treated_as_the_default(self, tmp_path, corrupt):
        # Arrange
        path = tmp_path / "state.json"
        path.write_text(corrupt)
        # Act
        result = _update_state_in_child(
            path, "state['items'].append('new')", default="{'items': ['from-default']}",
        )
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is True
        assert json.loads(path.read_text()) == {"items": ["from-default", "new"]}
        assert _failure_lines(path) == []

    def test_mutate_that_raises_writes_nothing(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        original = '{"items": ["kept"]}'
        path.write_text(original)
        # Act
        result = _update_state_in_child(
            path, "state['items'].append('half-done')\nraise RuntimeError('boom')",
        )
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert path.read_text() == original
        assert len(_failure_lines(path)) == 1

    def test_failure_file_is_created_private(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        # Act
        result = _update_state_in_child(path, "raise RuntimeError('boom')")
        # Assert
        assert json.loads(result.stdout) is False
        failed = path.with_name(path.name + ".write-failed")
        assert len(_failure_lines(path)) == 1
        assert failed.stat().st_mode & 0o777 == 0o600

    def test_lock_file_is_created_private(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        # Act
        result = _update_state_in_child(path, "state['x'] = 1")
        # Assert
        assert json.loads(result.stdout) is True
        assert path.with_name(path.name + ".lock").stat().st_mode & 0o777 == 0o600

    def test_the_default_passed_in_is_not_changed(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        # Act
        result = run_python(
            "import json\n"
            "from pathlib import Path\n"
            "from _lib import state as state_lib\n"
            "default = {'items': []}\n"
            "def mutate(state):\n"
            "    state['items'].append('one')\n"
            f"state_lib.update_state(Path({str(path)!r}), default, mutate)\n"
            "print(json.dumps(default))\n"
        )
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"items": []}
        assert json.loads(path.read_text()) == {"items": ["one"]}


class TestUpdateStateSideFilesDoNotFollowSymlinks:
    """`<path>.lock` and `<path>.write-failed` are never opened through a symlink."""

    def test_failure_file_symlinked_to_an_existing_file_leaves_it_alone(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        victim = tmp_path / "victim.txt"
        victim.write_bytes(b"do not append here\n")
        path.with_name(path.name + ".write-failed").symlink_to(victim)
        # Act
        result = _update_state_in_child(path, "raise RuntimeError('boom')")
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert victim.read_bytes() == b"do not append here\n"
        assert not path.exists()

    def test_failure_file_as_a_dangling_symlink_creates_nothing(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        target = tmp_path / "not-there.txt"
        path.with_name(path.name + ".write-failed").symlink_to(target)
        # Act
        result = _update_state_in_child(path, "raise RuntimeError('boom')")
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert not target.exists()
        assert not path.exists()

    def test_lock_symlinked_to_an_existing_file_is_a_lock_not_taken(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        original = '{"items": ["kept"]}'
        path.write_text(original)
        victim = tmp_path / "victim.txt"
        victim.write_bytes(b"not a lock\n")
        path.with_name(path.name + ".lock").symlink_to(victim)
        # Act
        result = _update_state_in_child(path, "state['items'] = ['overwritten']", lock_timeout=0.2)
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert path.read_text() == original
        assert victim.read_bytes() == b"not a lock\n"
        assert len(_failure_lines(path)) == 1

    def test_lock_as_a_dangling_symlink_is_a_lock_not_taken(self, tmp_path):
        # Arrange
        path = tmp_path / "state.json"
        target = tmp_path / "not-there.lock"
        path.with_name(path.name + ".lock").symlink_to(target)
        # Act
        result = _update_state_in_child(path, "state['x'] = 1", lock_timeout=0.2)
        # Assert
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) is False
        assert not target.exists()
        assert not path.exists()
        assert len(_failure_lines(path)) == 1


# ---------------------------------------------------------------------------
# and_segments: the command line split at real `&&` operators (plan Task 16)
# ---------------------------------------------------------------------------

class TestAndSegments:
    @pytest.mark.parametrize("command,expected", [
        ("ruff check . && pytest -q", [["ruff", "check", "."], ["pytest", "-q"]]),
        ("ruff check .&&pytest -q", [["ruff", "check", "."], ["pytest", "-q"]]),
        ("pytest -q", [["pytest", "-q"]]),
        ("a && b && c", [["a"], ["b"], ["c"]]),
        ("a 2>&1 && b", [["a"], ["b"]]),
        ("a &>/dev/null && b", [["a"], ["b"]]),
        # Only `&&` splits; the other separators stay in the segment as tokens.
        ("a || b; c | d & e", [["a", "||", "b", ";", "c", "|", "d", "&", "e"]]),
        ("a && b\nc && d", [["a"], ["b", ";", "c"], ["d"]]),
        ("(cd sub && pytest)", [["(cd", "sub"], ["pytest", ")"]]),
        ("a &&", [["a"], []]),
        ("", [[]]),
        # A quoted or escaped `&&` is a word, not an operator.
        ("echo '&&' pytest -q", [["echo", "&&", "pytest", "-q"]]),
        ('echo "&&" pytest', [["echo", "&&", "pytest"]]),
        ("echo \\&\\& pytest", [["echo", "&&", "pytest"]]),
        ("grep -rn '&&' pytest", [["grep", "-rn", "&&", "pytest"]]),
        ("echo 'a && b' && c", [["echo", "a && b"], ["c"]]),
        # An `&&` inside a substitution belongs to the substitution's own command.
        ("echo $(true && pytest -q)", [["echo", "$(true && pytest -q)"]]),
        ("echo `true && pytest -q`", [["echo", "`true && pytest -q`"]]),
        ('echo "$(true && pytest -q)" && ls', [["echo", "$(true && pytest -q)"], ["ls"]]),
        ("x=$(a && b) && c", [["x=$(a && b)"], ["c"]]),
    ])
    def test_segments(self, command, expected):
        assert _git_lib(f"git.and_segments({command!r})") == [expected, True]

    @pytest.mark.parametrize("command", [
        "pytest -q 'unbalanced",
        'a && echo "open',
        "echo $(true && pytest",
    ])
    def test_unparseable_command_has_no_segments(self, command):
        assert _git_lib(f"git.and_segments({command!r})") == [[], False]

    @pytest.mark.parametrize("value", ["None", "7", "['a']", "{'a': 1}"])
    def test_non_string_has_no_segments(self, value):
        assert _git_lib(f"git.and_segments({value})") == [[], False]

    def test_a_heredoc_body_is_not_part_of_the_command_line(self):
        command = "bash <<EOF && ls\ntrue && pytest -q\nEOF\n"
        segments, parsed = _git_lib(f"git.and_segments({command!r})")
        assert parsed is True
        assert segments[0] == ["bash"]
        assert ["pytest", "-q"] not in segments
        assert all("pytest" not in segment for segment in segments)

    def test_tokens_are_unchanged_by_the_segment_bookkeeping(self):
        command = "a 2>&1 && b '&&' c; d"
        assert _git_lib(f"git.tokenize_checked({command!r})") == [
            ["a", "&&", "b", "&&", "c", ";", "d"], True,
        ]
