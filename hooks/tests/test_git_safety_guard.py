"""Tests for git-safety-guard.py hook."""

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

_HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))


def _seed_verification_state(session_id: str, *, test_exit_code=None, lint_exit_code=None):
    """Seed verification state so commit format checks are reached.

    Args:
        session_id: The CLAUDE_SESSION_ID used for state file naming.
        test_exit_code: Exit code for the test command (None = unknown).
        lint_exit_code: Exit code for the lint command (None = unknown).
    """
    session_hash = hashlib.sha256(session_id.encode()).hexdigest()[:12]
    state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
    now = time.time()
    state_file.write_text(json.dumps({
        "verifications": [
            {"command": "pytest tests/", "time": now, "exit_code": test_exit_code},
            {"command": "ruff check .", "time": now, "exit_code": lint_exit_code},
        ],
        "last_updated": now,
    }))


def _init_feature_repo(path: Path) -> None:
    """Init a git repo at *path* on a non-protected branch, then touch a Makefile.

    hooks/tests/conftest.py roots tmp_path INSIDE the checkout (task #12), so a
    bare, git-less tmp_path is no longer guaranteed to resolve outside any repo:
    `git -C tmp_path rev-parse --show-toplevel` now walks up and finds the
    CHECKOUT's own .git, and is_protected_branch() then reports whatever branch
    the checkout happens to be on (main on a push-to-main CI run) instead of
    "not a repo". Giving each test its own git repo on a non-protected branch
    makes the branch check resolve deterministically regardless of the ambient
    checkout branch, mirroring _make_repo_on_branch used elsewhere in this file.
    No commit is needed — `git branch --show-current` and `rev-parse
    --show-toplevel` both resolve correctly on a freshly-initialized repo.
    """
    _git(["init", "-b", "feat/test", str(path)], cwd=path.parent)
    (path / "Makefile").touch()


# One distinctive phrase per staging rule, so a test can say WHICH rule blocked.
_BROAD_ADD_RULE = "adds ALL files"
_SECRET_FILE_RULE = "targets secret/credential file(s)"
_UNPARSEABLE_ADD_RULE = "Cannot parse this `git add` (unbalanced quote)"
_UNREADABLE_ADD_RULE = "Cannot inspect what this `git add` stages"
_BROAD_COMMIT_RULE = "this `git commit` stages every tracked change"
_STAGING_RULES = (
    _BROAD_ADD_RULE, _SECRET_FILE_RULE, _UNPARSEABLE_ADD_RULE,
    _UNREADABLE_ADD_RULE, _BROAD_COMMIT_RULE,
)


def _staging_rules_in(reason: str) -> list[str]:
    """The staging rules whose message appears in *reason*."""
    return [rule for rule in _STAGING_RULES if rule in reason]


@pytest.fixture
def staging_repo(tmp_path):
    """A real git repo on a feature branch with no build markers.

    With no markers the verification checklist does not apply, so any block the
    guard prints for a command run here comes from a staging or branch rule.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _make_repo_on_branch(repo, branch="feat/staging")
    return repo


def _guard_reason(command: str, repo: Path, make_event) -> str:
    """Run the real guard on *command* from *repo*; return its block reason, or ''.

    The command is only handed to the hook as event JSON; it is never executed.
    """
    result = _run_guard_in_bare_env(make_event("Bash", command=command), repo)
    assert result.returncode == 0, f"hook crashed on {command!r}: {result.stderr!r}"
    assert "HOOK CRASH" not in result.stdout, result.stdout
    if result.stdout.strip() == "":
        return ""
    parsed = json.loads(result.stdout)
    assert parsed["decision"] == "block", f"unexpected hook output: {result.stdout!r}"
    return parsed["reason"]


class TestSecretGuard:
    def test_blocks_git_add_env(self, run_hook, make_event):
        event = make_event("Bash", command="git add .env")
        result = run_hook("git-safety-guard.py", event)
        assert result.parsed is not None
        assert result.parsed["decision"] == "block"
        assert "secret" in result.parsed["reason"].lower()

    def test_blocks_git_add_credentials(self, run_hook, make_event):
        event = make_event("Bash", command="git add credentials.json")
        result = run_hook("git-safety-guard.py", event)
        assert result.parsed is not None
        assert result.parsed["decision"] == "block"
        assert "secret" in result.parsed["reason"].lower() or "credential" in result.parsed["reason"].lower()


class TestBroadAddGuard:
    def test_blocks_git_add_all(self, run_hook, make_event):
        event = make_event("Bash", command="git add -A")
        result = run_hook("git-safety-guard.py", event)
        assert result.parsed is not None
        assert result.parsed["decision"] == "block"
        assert "broad" in result.parsed["reason"].lower() or "git add" in result.parsed["reason"].lower()

    @pytest.mark.parametrize("command", [
        "git status && git add -A",
        "git add -u",
        "git add --update",
        "git add -Av",
        "git stage -A",
        "git add ./",
    ])
    def test_broad_add_anywhere_in_the_chain_is_blocked(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _BROAD_ADD_RULE in reason, f"{command!r} was not blocked as a broad add: {reason!r}"

    @pytest.mark.parametrize("command", ["git add -A", "git add .", "git add -- -A"])
    def test_broad_add_that_was_already_blocked_stays_blocked(
        self, command, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _BROAD_ADD_RULE in reason, f"{command!r} lost its broad-add block: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git add src/a.py tests/test_a.py",
        "git add -p src/a.py",
        'git add "my file.py"',
        "git add 'a b.py' c.py",
        "git add -- src/a.py",
    ])
    def test_add_of_named_files_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"an explicit add must not be blocked: {command!r} -> {reason!r}"


class TestSecretInChain:
    """A secret file staged by ANY add in the chain is blocked, not only by the first."""

    @pytest.mark.parametrize("command", [
        "git status && git add .env",
        "git add src/a.py && git add secrets.pem",
    ])
    def test_secret_add_later_in_the_chain_is_blocked(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _SECRET_FILE_RULE in reason, f"{command!r} was not blocked as a secret add: {reason!r}"

    def test_chain_of_safe_adds_is_silent(self, make_event, staging_repo):
        # Act
        reason = _guard_reason("git add src/a.py && git add tests/test_a.py", staging_repo, make_event)
        # Assert
        assert reason == ""


class TestStagingParseFailure:
    """An add whose quotes do not balance cannot be read, so it is refused."""

    @pytest.mark.parametrize("command", [
        'git add ".env',
        "git add 'secrets.pem",
        'git add "-A',
        'git status && git add ".',
    ])
    def test_add_with_unbalanced_quote_is_blocked(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _UNPARSEABLE_ADD_RULE in reason, f"{command!r} was not refused as unparseable: {reason!r}"

    def test_unbalanced_quote_without_an_add_is_silent(self, make_event, staging_repo):
        # Act
        reason = _guard_reason('echo "unbalanced', staging_repo, make_event)
        # Assert
        assert reason == ""


class TestUnreadableAddPaths:
    """An add whose file list the guard cannot read literally is refused."""

    @pytest.mark.parametrize("command", [
        "git add --pathspec-from-file=list.txt",
        "git add --pathspec-from-file list.txt",
        "git add --pathspec-file-nul --pathspec-from-file=-",
        'git add "$FILE"',
        "git add $(git ls-files -m)",
        "git add `cat list.txt`",
        "git add ':(glob)**/*.py'",
    ])
    def test_add_with_uninspectable_paths_is_blocked(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _UNREADABLE_ADD_RULE in reason, f"{command!r} was not refused as unreadable: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git add src/a.py",
        "git add -- src/a.py",
        "git add -p src/a.py",
    ])
    def test_add_with_literal_paths_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == ""


class TestMultiLineStaging:
    """A command on a second line is gated exactly like one after `;`."""

    @pytest.mark.parametrize("command,rule", [
        ("git status\ngit add -A", _BROAD_ADD_RULE),
        ("git status\ngit add .env", _SECRET_FILE_RULE),
        ('git status\ngit commit -a -m "fix: x"', _BROAD_COMMIT_RULE),
    ])
    def test_staging_on_a_second_line_is_blocked(self, command, rule, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"second line of {command!r} was not gated: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git status\ngit add src/a.py",
        # A newline inside quotes is message text: one commit, nothing staged broadly.
        'git commit -m "fix: x\nsecond line of the message"',
        # Backslash-newline continues the line: one add naming two files.
        "git add src/a.py \\\ntests/test_a.py",
    ])
    def test_harmless_multi_line_command_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestGroupedStaging:
    """Staging inside `( )`, `{ }`, backticks or `$( )` is gated like a bare command."""

    @pytest.mark.parametrize("command,rule", [
        ("(git add .env)", _SECRET_FILE_RULE),
        ("{ git add .env; }", _SECRET_FILE_RULE),
        ("( git add .env)", _SECRET_FILE_RULE),
        ("git add .env; echo x", _SECRET_FILE_RULE),
        ('git add .;git commit -m "fix: x"', _BROAD_ADD_RULE),
        ("if true; then git add .env; fi", _SECRET_FILE_RULE),
        ("(git add -A)", _BROAD_ADD_RULE),
        ("`git add .env`", _SECRET_FILE_RULE),
        ("$(git add .env)", _SECRET_FILE_RULE),
    ])
    def test_grouped_or_glued_staging_is_blocked(self, command, rule, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    def test_grouped_add_of_a_named_file_is_silent(self, make_event, staging_repo):
        # Act
        reason = _guard_reason("(git add src/a.py)", staging_repo, make_event)
        # Assert
        assert reason == ""

    @pytest.mark.parametrize("command", [
        # Unquoted: `$(pwd` is taken as the -C value and `)` as the subcommand,
        # so the guard sees no add here. It said nothing before the glued-opener
        # change and must say nothing after it.
        "git -C $(pwd) add src/a.py",
        'git -C "$(pwd)" status',
    ])
    def test_substitution_as_a_global_option_value_is_silent(
        self, command, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} changed behaviour: {reason!r}"


class TestCommitStagesBroadly:
    """`git commit -a` and a broad commit pathspec stage files nobody named."""

    @pytest.mark.parametrize("command", [
        'git commit -a -m "fix: x"',
        'git commit -am "fix: x"',
        'git commit --all -m "fix: x"',
        'git commit -m "fix: x" .',
        'git commit -m "fix: x" -- .',
        'git commit -m "fix: x" ./',
        'git commit --pathspec-from-file=list.txt -m "fix: x"',
    ])
    def test_commit_that_stages_broadly_is_blocked(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _BROAD_COMMIT_RULE in reason, f"{command!r} was not blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        'git commit -m "fix: handle -a flag"',
        "git commit -m a",
        'git commit -m "fix: dot . in message"',
        'git commit -m "fix: x" src/a.py',
        "git commit -F msg.txt",
    ])
    def test_commit_of_staged_or_named_files_passes_the_staging_rule(
        self, command, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert not _staging_rules_in(reason), f"{command!r} hit a staging rule: {reason!r}"


class TestStagingRulesLeaveOtherGitAlone:
    @pytest.mark.parametrize("command", [
        "git status",
        "git log --oneline -5",
        "git stash",
        "git diff --stat",
        "git add README.md",
    ])
    def test_everyday_git_command_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


@pytest.fixture
def main_repo(tmp_path):
    """A real git repo on `main`, where a commit/push/merge is refused outright."""
    repo = tmp_path / "main-repo"
    repo.mkdir()
    _make_repo_on_branch(repo, branch="main")
    return repo


class TestRedirectsInStaging:
    """A redirection is not a command separator and its target is not a staged path."""

    @pytest.mark.parametrize("command,rule", [
        ("git add a.py 2>&1 .env", _SECRET_FILE_RULE),
        ("git add a.py 2>&1 -A", _BROAD_ADD_RULE),
        ("git add a.py &>/dev/null .env", _SECRET_FILE_RULE),
        ("git add a.py >/dev/null 2>&1 .", _BROAD_ADD_RULE),
        ('git commit -m "fix: x" 2>&1 -a', _BROAD_COMMIT_RULE),
        # A lone `&` is a real separator: the second command is gated on its own.
        ("git add a.py & git add -A", _BROAD_ADD_RULE),
    ])
    def test_argument_after_a_redirect_is_still_gated(self, command, rule, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git add a.py 2>&1",
        "git add a.py > /dev/null 2>&1",
        # The redirect target is a file the shell writes, not one git stages.
        "git add a.py 2> errors.pem",
    ])
    def test_add_with_only_a_redirect_after_it_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestHeredocBodies:
    """A heredoc body is data for the command reading it, unless that command is a shell."""

    @pytest.mark.parametrize("command", [
        # Backticks in a body are literal only under a QUOTED delimiter; under an
        # unquoted one the shell runs them (TestLiveSubstitutionInHeredocBody).
        "cat <<'EOF' > notes.md\nRun `git add -A` never\nEOF",
        "cat <<'EOF' > notes.md\nUse `git push` to publish\nEOF",
        "cat <<'EOF' > notes.md\nUse `git merge` with care\nEOF",
        "cat <<EOF > notes.md\nRun git add -A never, and git push neither\nEOF",
        "cat <<'EOF' > notes.md\ndon't run git add here\nEOF",
        "python3 - <<'PY'\nimport subprocess\n# don't stage everything\n"
        'subprocess.run(["git", "add", "a.py"])\nPY',
        'cat <<"EOF" > notes.md\ngit add -A\nEOF',
        "cat <<-'EOF' > notes.md\n\tRun `git add -A` never\n\tEOF",
        # Two heredocs on one line: both bodies are data.
        "cat <<A > a.txt; cat <<B > b.txt\ngit add -A\nA\ngit add .env\nB",
        # No terminator: everything after the operator line is body.
        "cat <<EOF > notes.md\ngit add -A",
    ])
    def test_heredoc_body_of_a_non_shell_command_is_not_gated(
        self, command, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"heredoc body was read as a command: {command!r} -> {reason!r}"

    @pytest.mark.parametrize("command", [
        "cat <<EOF > notes.md\ngit push origin main\nEOF",
        "cat <<'EOF' > notes.md\ngit commit -m wip\nEOF",
    ])
    def test_heredoc_body_line_starting_with_git_is_not_gated_on_main(
        self, command, make_event, main_repo
    ):
        # Act
        reason = _guard_reason(command, main_repo, make_event)
        # Assert
        assert reason == "", f"heredoc body was read as a command: {command!r} -> {reason!r}"

    def test_commit_reading_its_message_from_a_heredoc_passes_the_staging_rules(
        self, make_event, staging_repo
    ):
        # Arrange
        command = "git commit -F - <<'EOF'\nfix: don't git add everything\nEOF"
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert not _staging_rules_in(reason), f"message text hit a staging rule: {reason!r}"

    @pytest.mark.parametrize("command,rule", [
        # A shell reads its heredoc as commands, so the body stays gated.
        ("bash <<'EOF'\ngit add -A\nEOF", _BROAD_ADD_RULE),
        ("/bin/sh -s <<EOF\ngit add .env\nEOF", _SECRET_FILE_RULE),
        ("cat <<EOF | bash\ngit add -A\nEOF", _BROAD_ADD_RULE),
        # A real command AFTER the heredoc.
        ("cat <<EOF\nbody\nEOF\ngit add -A", _BROAD_ADD_RULE),
        # A real command on the operator line, after the operator.
        ("cat <<EOF > notes.txt && git add -A\nbody\nEOF", _BROAD_ADD_RULE),
        ("cat <<A <<B\nx\nA\ny\nB\ngit add -A", _BROAD_ADD_RULE),
        # `<<<` is a here-string: the next line is a command, not a body.
        ("cat <<< EOF\ngit add -A", _BROAD_ADD_RULE),
        # A quoted `<<` is text, not an operator.
        ("echo '<<EOF'\ngit add -A\nEOF", _BROAD_ADD_RULE),
    ])
    def test_command_outside_a_data_heredoc_is_still_gated(
        self, command, rule, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git commit -m \"$(cat <<'EOF'\nfix: x\n\nDon't stage with `git add -A`.\nEOF\n)\"",
        "gh pr create --title t --body \"$(cat <<'EOF'\nDon't `git add -A` or git push here.\nEOF\n)\"",
    ])
    def test_quoted_heredoc_message_form_is_silent_as_before(
        self, command, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} changed behaviour: {reason!r}"


class TestLiteralDollarNames:
    """Only a `$` or backtick the shell will expand makes a path unreadable."""

    @pytest.mark.parametrize("command", [
        "git add 'app/routes/posts.$id.tsx'",
        "git add app/routes/posts.\\$id.tsx",
        "git add 'a`b.py'",
    ])
    def test_literal_dollar_or_backtick_in_a_name_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"a literal file name was refused: {command!r} -> {reason!r}"

    @pytest.mark.parametrize("command", [
        'git add "$FILE"',
        "git add $FILE",
        'git add "posts.$id.tsx"',
        'git add "a`b`.py"',
    ])
    def test_live_dollar_or_backtick_in_a_path_is_blocked(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _UNREADABLE_ADD_RULE in reason, f"{command!r} was not refused: {reason!r}"


class TestSubstitutionAnywhere:
    """A command substitution runs its command wherever in a word it starts."""

    @pytest.mark.parametrize("command,rule", [
        ("x=$(git add .env)", _SECRET_FILE_RULE),
        ("x=`git add -A`", _BROAD_ADD_RULE),
        ("out=$(git commit -a -m x)", _BROAD_COMMIT_RULE),
        ('echo "$(git add -A)"', _BROAD_ADD_RULE),
        ("echo $( git add -A )", _BROAD_ADD_RULE),
        ("` git add .env`", _SECRET_FILE_RULE),
        ('git commit -m "docs: what `git add -A` does"', _BROAD_ADD_RULE),
    ])
    def test_substitution_glued_after_text_is_gated(self, command, rule, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    def test_push_inside_an_assignment_on_main_is_blocked(self, make_event, main_repo):
        # Act
        reason = _guard_reason("x=$(git push)", main_repo, make_event)
        # Assert: the unquoted substitution hides the working directory.
        assert "Ambiguous working directory" in reason, reason

    def test_push_inside_a_quoted_substitution_on_main_is_blocked(self, make_event, main_repo):
        # Act
        reason = _guard_reason('echo "$(git push)"', main_repo, make_event)
        # Assert
        assert "Create a feature branch first" in reason, reason

    @pytest.mark.parametrize("command", [
        # Single quotes: the text is literal, nothing runs.
        "echo '$(git add -A)'",
        "x=$(git rev-parse HEAD)",
        'echo "$(git status)"',
        "for f in $(git ls-files); do echo $f; done",
    ])
    def test_literal_or_read_only_substitution_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    def test_escaped_dollar_before_a_paren_stays_blocked(self, make_event, staging_repo):
        """`echo \\$(git add -A)`: pinned. It was a broad-add block before this change."""
        # Act
        reason = _guard_reason("echo \\$(git add -A)", staging_repo, make_event)
        # Assert
        assert _BROAD_ADD_RULE in reason, reason


class TestSubstitutionAsGlobalOptionValue:
    """`git -C $(pwd) <subcommand>`: the substitution is the option's value, whole."""

    @pytest.mark.parametrize("command,rule", [
        ("git -C $(pwd) add .env", _SECRET_FILE_RULE),
        ("git -C $(pwd) add -A", _BROAD_ADD_RULE),
        ("git -C $(pwd) commit -a -m x", _BROAD_COMMIT_RULE),
        ("git -C $(git rev-parse --show-toplevel) add .env", _SECRET_FILE_RULE),
        ("git -C `pwd` add .env", _SECRET_FILE_RULE),
        ("git --git-dir $(pwd)/.git add -A", _BROAD_ADD_RULE),
    ])
    def test_subcommand_after_a_substituted_value_is_gated(
        self, command, rule, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git -C $(pwd) add src/a.py",
        "git -C $(pwd) status",
    ])
    def test_harmless_subcommand_after_a_substituted_value_is_silent(
        self, command, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


_BRANCH_RULES = ("Ambiguous working directory", "Create a feature branch first")


def _branch_rules_in(reason: str) -> list[str]:
    """The branch-gate messages that appear in *reason*."""
    return [rule for rule in _BRANCH_RULES if rule in reason]


class TestCommentsAreNotScanned:
    """A `#` at the start of a word begins a comment; nothing in it is shell syntax."""

    @pytest.mark.parametrize("command", [
        "# a << b\ngit add -A",
        "git add app.py # see a << b\ngit add -A",
        'echo "# not a comment" ; git add -A',
        "git add -A # trailing comment",
    ])
    def test_command_next_to_a_comment_is_still_gated(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _BROAD_ADD_RULE in reason, f"{command!r} was not gated: {reason!r}"

    @pytest.mark.parametrize("command", [
        '# a << b\ngit commit -m "fix: x"',
        "# a << b\ngit push",
    ])
    def test_commit_or_push_after_a_comment_on_main_is_blocked(self, command, make_event, main_repo):
        # Act
        reason = _guard_reason(command, main_repo, make_event)
        # Assert
        assert "Create a feature branch first" in reason, f"{command!r} -> {reason!r}"

    @pytest.mark.parametrize("command", [
        "# Don't stage everything\ngit add app.py",
        "git add app.py # don't forget",
        "git add 'a#b.py'",
        "git add a#b.py",
        # The comment is not a command.
        "git add app.py # git add -A",
        "git add app.py # .env",
    ])
    def test_comment_text_is_not_gated(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestArithmeticIsNotAHeredoc:
    """A `<<` inside `(( ))`, `$(( ))` or `$[ ]` is a shift: the next line still runs."""

    @pytest.mark.parametrize("command", [
        "(( x << 2 ))\ngit add -A",
        "(( x <<= 2 ))\ngit add -A",
        "echo $(( (1+(2)) << 3 ))\ngit add -A",
        "echo $[1<<2]\ngit add -A",
    ])
    def test_command_after_an_arithmetic_shift_is_gated(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert _BROAD_ADD_RULE in reason, f"{command!r} was not gated: {reason!r}"

    def test_push_after_an_arithmetic_shift_on_main_is_blocked(self, make_event, main_repo):
        # Act
        reason = _guard_reason("(( x << 2 ))\ngit push", main_repo, make_event)
        # Assert
        assert _branch_rules_in(reason), reason

    @pytest.mark.parametrize("command", [
        "echo $((1 << 2))",
        "(( i++ )); git add src/a.py",
    ])
    def test_arithmetic_with_a_harmless_command_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestProcessSubstitutionAsRedirectTarget:
    """`< <(cmd)` runs cmd: the target of that redirect is a command, not a file name."""

    @pytest.mark.parametrize("command,rule", [
        ("while read l; do echo $l; done < <(git add .env)", _SECRET_FILE_RULE),
        ("cat < <(git add -A)", _BROAD_ADD_RULE),
        ("echo x > >(git add -A)", _BROAD_ADD_RULE),
    ])
    def test_staging_inside_a_redirected_process_substitution_is_gated(
        self, command, rule, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    def test_push_inside_a_redirected_process_substitution_on_main_is_blocked(
        self, make_event, main_repo
    ):
        # Act
        reason = _guard_reason("cat < <(git push)", main_repo, make_event)
        # Assert
        assert _branch_rules_in(reason), reason

    @pytest.mark.parametrize("command", [
        "diff <(sort a) <(sort b)",
        "while read l; do echo $l; done < <(git ls-files)",
    ])
    def test_harmless_process_substitution_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestLiveSubstitutionInHeredocBody:
    """With an unquoted delimiter the shell expands `$( )` and backticks in the body."""

    @pytest.mark.parametrize("command,rule", [
        ("cat <<EOF\n$(git add .env)\nEOF", _SECRET_FILE_RULE),
        ("cat <<EOF\n`git add -A`\nEOF", _BROAD_ADD_RULE),
        ("cat <<EOF > notes.md\nDon't run `git add -A`\nEOF", _BROAD_ADD_RULE),
        ("cat <<-EOF\n\tstaged: $(git add -A)\n\tEOF", _BROAD_ADD_RULE),
    ])
    def test_substitution_in_an_unquoted_heredoc_body_is_gated(
        self, command, rule, make_event, staging_repo
    ):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    def test_push_substitution_in_an_unquoted_heredoc_body_on_main_is_blocked(
        self, make_event, main_repo
    ):
        # Act
        reason = _guard_reason("cat <<EOF\n$(git push)\nEOF", main_repo, make_event)
        # Assert
        assert _branch_rules_in(reason), reason

    @pytest.mark.parametrize("command", [
        # A quoted or escaped delimiter switches expansion off: the body is literal.
        "cat <<'EOF' > notes.md\nDon't run `git add -A`\nEOF",
        'cat <<"EOF"\n$(git add -A)\nEOF',
        "cat <<\\EOF\n$(git add -A)\nEOF",
        # Unquoted delimiter: plain text and a harmless substitution are fine.
        "cat <<EOF\nIt's $(date) today\nEOF",
        # A backslash makes the `$(` literal even with an unquoted delimiter.
        "cat <<EOF\n\\$(git add -A)\nEOF",
        'cat <<EOF\nHe said "don\'t" and left an open ( paren\nEOF',
    ])
    def test_literal_heredoc_body_is_silent(self, command, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestAllowedCommands:
    def test_allows_git_add_specific_file(self, run_hook, make_event):
        event = make_event("Bash", command="git add src/main.py")
        result = run_hook("git-safety-guard.py", event)
        # Should produce no output (silent allow)
        assert result.stdout.strip() == ""

    def test_allows_git_status(self, run_hook, make_event):
        event = make_event("Bash", command="git status")
        result = run_hook("git-safety-guard.py", event)
        assert result.stdout.strip() == ""

    def test_allows_non_bash_tool(self, run_hook, make_event):
        event = make_event("Read", file_path="/some/file.py")
        result = run_hook("git-safety-guard.py", event)
        assert result.stdout.strip() == ""

    @pytest.mark.parametrize("command", [
        "grep -e git commit file",
        "grep --color git commit f",
    ])
    def test_allows_text_tool_matching_a_git_command(self, run_hook, make_event, command):
        """`grep -e git commit file` — git is grep's ARGUMENT, so the guard is silent.

        Gate-A regression guard for TRK-048: the blunt `prev.startswith('-')` head
        rule promoted the git token because its predecessor `-e`/`--color` is a
        dash-option, making the hook block a plain text search. The segment head
        `grep` is not an exec-wrapper, so no git invocation is detected and the
        hook allows silently. Mutation lever: restore the dash clause in
        _git_token_is_head and this text search is falsely gated.
        """
        event = make_event("Bash", command=command)
        result = run_hook("git-safety-guard.py", event)
        assert result.stdout.strip() == ""


class TestCommitMessageFormat:
    """Tests for commit message prefix validation."""

    def test_blocks_commit_without_prefix(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "add new feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_allows_commit_with_feat_prefix(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "feat: add new feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_allows_commit_with_fix_prefix(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "fix: resolve crash on startup"')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)


class TestCommitMessageFileFlag:
    """Tests for -F / --file= commit message extraction."""

    def test_validates_message_from_file(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        msg_file = tmp_path / "commit-msg.txt"
        msg_file.write_text("feat: add user authentication\n\nDetailed description here.")
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command=f'git commit -F {msg_file}')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_blocks_bad_prefix_from_file(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        msg_file = tmp_path / "commit-msg.txt"
        msg_file.write_text("add user authentication")
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command=f'git commit -F {msg_file}')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_blocks_unreadable_file(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -F /nonexistent/path.txt')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "UNPARSEABLE" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_validates_double_dash_file(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        msg_file = tmp_path / "commit-msg.txt"
        msg_file.write_text("fix: resolve memory leak")
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command=f'git commit --file={msg_file}')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)


class TestCommitPrefixEnvHatch:
    """Tests for GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE, the PROCESS-GLOBAL escape
    hatch allowing additional commit-message prefixes via an operator-set regex.
    It is read from the environment, so it applies in every repo the process
    touches; the genuinely repo-scoped route is REPO_COMMIT_PREFIX_RES (see
    TestRepoScopedCommitPrefixes below)."""

    def test_env_regex_allows_matching_prefix(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "M0.1: add Makefile"')
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", r"^M\d+\.\d+: "):
                result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_env_regex_still_blocks_nonmatching(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "random msg"')
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", r"^M\d+\.\d+: "):
                result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_no_env_blocks_M_format(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Strictness proof: without the env var, the M-format is NOT loosened."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "M0.1: add Makefile"')
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
                result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_env_invalid_regex_falls_back_strict(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """An invalid operator regex must not crash the hook -- it falls back to strict."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "M0.1: add Makefile"')
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", "["):
                result = run_hook("git-safety-guard.py", event)
            assert result.returncode == 0, f"hook must exit 0, got {result.returncode}; stderr={result.stderr!r}"
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_env_regex_trailing_space_is_significant(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """The operator's trailing space is honored (no .strip()) -- a message
        missing the space after the milestone marker is correctly rejected."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "M0.1:no-space-after-colon"')
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", r"^M\d+\.\d+: "):
                result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)


class TestRepoScopedCommitPrefixes:
    """REPO_COMMIT_PREFIX_RES -- commit prefixes unlocked for ONE repo root.

    Unlike GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE (process-global), an entry here
    applies only when the commit runs in that exact repo root, AND git actually
    confirmed that root, AND the command is a plain local `git commit ...`.

    Three conventions hold throughout this class:

    1. Every test that calls commit_prefix_allowed wraps in
       _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None) -- except the
       two that set it deliberately. conftest.py's ambient scrub list does NOT
       include that variable, so an operator export would otherwise leak in and
       turn a "must reject" assertion into a false clear.
    2. Tests of the INNER helper (_repo_prefix_ok) may use bare paths, because
       it is pure path arithmetic. Tests of the ROUTE (commit_prefix_allowed)
       must chdir into a real `git init` repo, because the route reads its root
       from os.getcwd() via git. Asserting an ALLOW through the inner helper
       alone proves nothing about production and is how the P1-1 fail-open was
       originally encoded as a passing test.
    3. Every route test that must DENY stands INSIDE the mapped repo. That is
       what makes it non-vacuous: with the guard under test removed, the cwd
       root matches the map and the assertion flips to ALLOW.
    """

    # The shipped map key. Deliberately NOT required to exist -- and, equally
    # deliberately, no test asserts it is ALLOWED: on the ubuntu CI runner
    # git.resolve_repo_root() returns None for it, so the repo route denies.
    LOCAL_LORA = "/Users/cevin/src/local-lora-pipeline"
    STAGE_RE = r"^S[0-9]+(\.[A-Za-z0-9]+)?:"
    MILESTONE_RE = r"^M[0-9]+(\.[A-Za-z0-9]+)?:"
    # re.compile raises OverflowError (NOT re.error) on this repetition count.
    OVERFLOW_RE = r"a{999999999999999999999999999999}"

    def _mod(self):
        return _load_hook_module()

    @staticmethod
    def _commit(msg):
        """The only command shape route 2 accepts: a plain, local git commit."""
        return f'git commit -m "{msg}"'

    @staticmethod
    @contextlib.contextmanager
    def _in_dir(path):
        """chdir for the duration of the block; the route reads os.getcwd()."""
        old_cwd = os.getcwd()
        os.chdir(path)
        try:
            yield
        finally:
            os.chdir(old_cwd)

    # --- lookup against a caller-supplied map (pure path arithmetic) ---

    def test_mapped_repo_allows_stage_prefix(self, tmp_path):
        mod = self._mod()
        repo_map = {str(tmp_path): (self.STAGE_RE,)}
        assert mod._repo_prefix_ok("S1: bootstrap", str(tmp_path), repo_map=repo_map) is True

    def test_mapped_repo_allows_dotted_milestone_prefix(self, tmp_path):
        mod = self._mod()
        repo_map = {str(tmp_path): (self.MILESTONE_RE,)}
        assert mod._repo_prefix_ok("M2.3: land loader", str(tmp_path), repo_map=repo_map) is True

    def test_unmapped_repo_rejects_stage_prefix(self, tmp_path):
        mod = self._mod()
        mapped = tmp_path / "mapped"
        other = tmp_path / "other"
        repo_map = {str(mapped): (self.STAGE_RE,)}
        assert mod._repo_prefix_ok("S1: bootstrap", str(other), repo_map=repo_map) is False

    def test_sibling_substring_path_does_not_match(self, tmp_path):
        """Case study #35: path matching is structural, never substring/prefix.

        str(<tmp>/repo-evil).startswith(str(<tmp>/repo)) is True, so a
        startswith implementation would unlock the sibling. Exact resolved-Path
        equality must not. Mutation-sensitive: Task 3 mutation M1.
        """
        mod = self._mod()
        mapped = tmp_path / "repo"
        sibling = tmp_path / "repo-evil"
        repo_map = {str(mapped): (self.STAGE_RE,)}
        assert mod._repo_prefix_ok("S1: x", str(sibling), repo_map=repo_map) is False

    # --- real repo roots, resolved by real git from the real cwd ---

    def test_ordinary_subdirectory_inherits_via_resolver(self, tmp_path):
        """An ordinary subdirectory of the mapped repo IS the mapped repo.

        `git rev-parse --show-toplevel` normalizes any subdirectory up to the
        repo root, so committing from <repo>/src/deep must inherit the repo's
        prefixes. Measured: it inherits.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        sub = repo / "src" / "deep"
        sub.mkdir(parents=True)
        repo_map = {str(repo): (self.STAGE_RE,)}
        with self._in_dir(sub), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed(
                "S1: x", self._commit("S1: x"), repo_map=repo_map) is True

    def test_nested_repo_does_not_inherit(self, tmp_path):
        """A GENUINE nested repo (submodule, vendored checkout) is a different repo.

        `git init` inside the mapped repo, so rev-parse --show-toplevel returns
        the NESTED root, not the mapped one. Contrast with the subdirectory
        test above.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        nested = repo / "vendor" / "inner"
        nested.mkdir(parents=True)
        _init_feature_repo(nested)
        repo_map = {str(repo): (self.STAGE_RE,)}
        with self._in_dir(nested), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed(
                "S1: x", self._commit("S1: x"), repo_map=repo_map) is False

    def test_non_git_cwd_denies_repo_route(self, tmp_path):
        """P1-1: an UNVERIFIED directory must never reach allow.

        The cwd here is a real directory that is not inside any git repo, so
        git.resolve_repo_root() returns None. A system temp dir is used rather
        than tmp_path because conftest roots tmp_path INSIDE this checkout,
        where rev-parse would happily resolve to the checkout's own root.

        The first assertion is the non-vacuity proof: the inner helper DOES
        match this path, so the deny can only come from the verification gate.
        Mutation-sensitive: Task 3 mutation M4.
        """
        mod = self._mod()
        with tempfile.TemporaryDirectory() as outside:
            resolved = str(Path(outside).resolve())
            repo_map = {resolved: (self.STAGE_RE,)}
            assert mod._repo_prefix_ok("S1: x", resolved, repo_map=repo_map) is True
            with self._in_dir(outside), _env_override(
                "GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None
            ):
                assert mod.commit_prefix_allowed(
                    "S1: x", self._commit("S1: x"), repo_map=repo_map) is False

    # --- malformed table entries: every shape denies, none crashes ---

    def test_malformed_regex_after_matching_one_denies(self, tmp_path):
        """A malformed regex positioned AFTER a matching one must still deny.

        `any(re.match(p, msg) for p in patterns)` short-circuits to True before
        the bad pattern is ever compiled -- measured: with (STAGE_RE, "["),
        the lazy form returns True and raises nothing, so the malformed entry
        is invisible. The implementation compiles ALL patterns first, so a
        malformed pattern ANYWHERE in the tuple denies the whole entry.
        """
        mod = self._mod()
        repo_map = {str(tmp_path): (self.STAGE_RE, "[")}
        assert mod._repo_prefix_ok("S1: x", str(tmp_path), repo_map=repo_map) is False

    def test_malformed_entry_elsewhere_in_table_denies(self, tmp_path):
        """A malformed entry under a DIFFERENT key denies the whole table.

        Validating only the selected entry is not enough. Two keys can spell
        the same root ('/repo' and '/repo/'), and a later valid entry would
        then replace -- and hide -- an earlier malformed one, which is exactly
        the reported defect. Both shapes are asserted: an unrelated malformed
        key, and the reported '/repo' + '/repo/' pair.

        Non-vacuity: the matching entry is perfectly well formed, so without
        validate-every-entry both assertions would ALLOW.
        Mutation-sensitive: Task 3 mutation M7.
        """
        mod = self._mod()
        good = tmp_path / "good"
        bad = tmp_path / "bad"
        assert mod._repo_prefix_ok(
            "S1: x", str(good),
            repo_map={str(good): (self.STAGE_RE,), str(bad): (self.STAGE_RE, "[")}) is False
        assert mod._repo_prefix_ok(
            "S1: x", str(good),
            repo_map={str(good): (self.STAGE_RE, "["), str(good) + "/": (self.STAGE_RE,)}) is False

    def test_duplicate_resolved_keys_deny(self, tmp_path):
        """Two keys resolving to ONE root reject the whole table.

        Independent of malformation: both entries below are well formed, but
        they disagree, and picking either answer is arbitrary. Non-vacuity: the
        message matches the SECOND entry only, so without the collision check
        the later key would win the lookup and ALLOW.
        Mutation-sensitive: Task 3 mutation M8.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        assert mod._repo_prefix_ok(
            "ZZZ: x", str(repo),
            repo_map={str(repo): (self.STAGE_RE,), str(repo) + "/": (r"^ZZZ:",)}) is False

    def test_non_tuple_values_deny(self, tmp_path):
        """str / list / dict values are all iterable, and all allow-all.

        - str: a DROPPED TRAILING COMMA (`("^S1:")` -> `"^S1:"`); iterating it
          yields CHARACTERS and `re.match("^", <anything>)` matches.
        - list ["^"] and dict {"^": ...}: measured, both return True for an
          arbitrary message.

        None and 7 are included as CRASH proofs, not allow proofs: without the
        tuple guard they raise TypeError rather than allowing. They matter
        because an exception escaping route 2 also kills route 3 -- see
        test_composition_env_route_survives_a_malformed_map.

        Every assertion uses an UNRELATED message, so a True result can only
        mean allow-all. Mutation-sensitive: Task 3 mutation M3.
        """
        mod = self._mod()
        for bad in (r"^S1:", ["^"], {"^": 1}, None, 7):
            assert mod._repo_prefix_ok(
                "totally unrelated message", str(tmp_path),
                repo_map={str(tmp_path): bad}) is False, bad

    def test_degenerate_patterns_deny(self, tmp_path):
        """Empty patterns and pre-compiled patterns deny.

        Measured: `re.match("", "anything")` is truthy, so a single empty
        pattern turns a mapped repo into ALLOW-ALL. Measured: `re.compile()`
        returns an already-compiled Pattern unchanged, so a hand-"optimized"
        (re.compile("^"),) entry would also match everything. Both halves of
        `isinstance(pattern, str) and pattern` are therefore load-bearing --
        remove either and one of these cases ALLOWS.

        Deliberately NOT asserted here: (7,), (None,) and (). An earlier draft
        claimed those proved the element guard; they do not. 7 and None raise
        TypeError inside re.compile and () yields any([]) -- all three deny with
        the guard removed, so they were vacuous. The empty-tuple guard was
        deleted rather than retested.

        Also not covered by design: a well-formed but deliberately permissive
        regex such as ("^",) is ALLOWED. These guards catch structural
        malformation (typos, dropped commas, wrong types), not an author who
        writes a permissive regex on purpose.
        Mutation-sensitive: Task 3 mutation M12.
        """
        mod = self._mod()
        for bad in (("",), (self.STAGE_RE, ""), (re.compile("^"),)):
            assert mod._repo_prefix_ok(
                "totally unrelated message", str(tmp_path),
                repo_map={str(tmp_path): bad}) is False, bad

    def test_malformed_map_keys_deny(self, tmp_path):
        """Keys must resolve ABSOLUTE, and the map itself must be a dict.

        Each bad key sits ALONGSIDE a MATCHING good key -- that is what makes
        the assertion non-vacuous. Measured: Path("") is '.' and
        Path("rel").resolve() is cwd/rel, so without the is_absolute guard
        neither would collide or fail to compile, the good key would still
        match, and the whole table would ALLOW. An earlier draft asserted these
        keys STANDALONE, which proved nothing: they never matched the target
        either way.

        The int key is a CRASH proof rather than an allow proof: Path(7) raises
        TypeError, which the except tuple turns into a deny. There is no
        isinstance() guard on keys -- it was deleted as redundant.

        A non-dict map IS a genuine allow-class guard of its own:
        repo_map.items() on a str raises AttributeError, which is NOT in the
        except tuple, so without the isinstance check the exception escapes
        route 2 and route 3 never runs.
        Mutation-sensitive: Task 3 mutations M9 (is_absolute), M10 (dict).
        """
        mod = self._mod()
        for bad_key in ("", "relative/path", 7):
            assert mod._repo_prefix_ok(
                "S1: x", str(tmp_path),
                repo_map={str(tmp_path): (self.STAGE_RE,),
                          bad_key: (self.STAGE_RE,)}) is False, bad_key
        assert mod._repo_prefix_ok("S1: x", str(tmp_path), repo_map="not a map") is False

    def test_pathological_target_root_denies(self, tmp_path):
        """Falsy, unresolvable, and raising target roots all deny, none crash.

        Non-vacuity: the empty-string case is mapped against the REAL cwd, so
        without the falsy guard Path("").resolve() would match it and return
        True. (None is covered by the same falsy guard; it is not a separate
        claim.)

        The symlink loop is the only no-mock way to reach the except clause:
        measured, Path(<loop>).resolve() raises RuntimeError on 3.11 AND 3.12
        (the CI matrix). The pytest.raises precondition is deliberate -- if a
        future interpreter stops raising, this test fails and tells you the
        coverage claim expired, rather than silently going vacuous.

        OSError is NOT exercised: resolve(strict=False) does not raise it for
        over-long or very deep paths (measured). It stays in the except tuple
        as defence-in-depth, and this plan does not claim coverage for it.
        Mutation-sensitive: Task 3 mutations M6 (except tuple), M11 (falsy).
        """
        mod = self._mod()
        assert mod._repo_prefix_ok(
            "S1: x", None, repo_map={str(tmp_path): (self.STAGE_RE,)}) is False
        assert mod._repo_prefix_ok(
            "S1: x", "", repo_map={str(Path.cwd()): (self.STAGE_RE,)}) is False
        assert mod._repo_prefix_ok(
            "S1: x", "a\x00b", repo_map={str(tmp_path): (self.STAGE_RE,)}) is False

        loop_a = tmp_path / "loop-a"
        loop_b = tmp_path / "loop-b"
        loop_a.symlink_to(loop_b)
        loop_b.symlink_to(loop_a)
        with pytest.raises((RuntimeError, OSError)):
            loop_a.resolve()  # precondition: this interpreter still raises
        assert mod._repo_prefix_ok(
            "S1: x", str(loop_a), repo_map={str(tmp_path): (self.STAGE_RE,)}) is False

    # --- the SHIPPED constant: structural pins, plus real-repo behavior ---

    def test_shipped_map_key_set_is_pinned(self):
        """Key-SET pin, not a membership check.

        A per-entry assertion catches a removed or renamed key but never an
        ADDED one, and this map is a safety allowlist -- adding a second repo
        must fail a test. Pure structure: asserts nothing about matching, so it
        is identical on macOS and on the ubuntu runner.
        """
        mod = self._mod()
        assert sorted(mod.REPO_COMMIT_PREFIX_RES) == [self.LOCAL_LORA]

    def test_shipped_patterns_are_exactly_the_expected_two(self):
        """Pins the exact regex LANGUAGE and rejects additions.

        Tuple equality (not `in`, not a length check) pins the patterns
        verbatim and in order, so loosening `[0-9]+` to `.*`, or appending a
        third pattern, fails here.
        """
        mod = self._mod()
        assert mod.REPO_COMMIT_PREFIX_RES[self.LOCAL_LORA] == (
            self.STAGE_RE, self.MILESTONE_RE)

    def test_shipped_patterns_behave_correctly_in_a_real_repo(self, tmp_path):
        """The SHIPPED regexes, run through the real resolver in a real repo.

        The shipped tuple is READ from the constant and installed under a
        freshly `git init`-ed repo's key. That is injection through the
        sanctioned repo_map parameter, not patching: the constant is never
        mutated.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        repo_map = {str(repo): mod.REPO_COMMIT_PREFIX_RES[self.LOCAL_LORA]}
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            for msg in ("S1: scaffold", "S2.3: tokenizer", "S10.a: eval",
                        "M1: milestone one", "M2.3: loader", "M11.b: ship"):
                assert mod.commit_prefix_allowed(
                    msg, self._commit(msg), repo_map=repo_map) is True, msg
            for msg in ("Something: not a stage", "SX: not numeric",
                        "S1 missing colon", "M: no number", "s1: lowercase"):
                assert mod.commit_prefix_allowed(
                    msg, self._commit(msg), repo_map=repo_map) is False, msg

    def test_shipped_map_rejects_those_formats_elsewhere(self, tmp_path):
        """The DEFAULT map (no injection) does not match an unrelated repo."""
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            for msg in ("S1: scaffold", "M2.3: loader"):
                assert mod.commit_prefix_allowed(msg, self._commit(msg)) is False, msg

    # --- the command whitelist: only a plain local commit takes route 2 ---

    def test_plain_git_commit_in_mapped_repo_allows(self, tmp_path):
        """Positive control for the whitelist, and for every deny below it.

        Same cwd, same map, same message as the deny tests -- only the command
        shape differs. Without this, a deny test could be passing for the wrong
        reason. The second assertion pins that extra whitespace is not
        structure: shlex tokenizes it away.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        repo_map = {str(repo): (self.STAGE_RE,)}
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed(
                "S1: x", self._commit("S1: x"), repo_map=repo_map) is True
            assert mod.commit_prefix_allowed(
                "S1: x", '  git   commit  -m "S1: x"', repo_map=repo_map) is True

    def test_non_plain_command_shapes_deny_repo_route(self, tmp_path):
        """Every non-plain shape denies route 2 -- verified, not assumed.

        The cwd IS the mapped repo throughout, so with the whitelist removed
        every one of these ALLOWS (the root would come from this cwd while the
        shell commits somewhere else entirely). That is the non-vacuity proof
        and the point of the narrowing. Mutation-sensitive: Task 3 mutation M5.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        other = tmp_path / "other"
        _init_feature_repo(repo)
        _init_feature_repo(other)
        repo_map = {str(repo): (self.STAGE_RE,)}
        shapes = [
            f'cd {other} && git commit -m "S1: x"',
            f'pushd {other} && git commit -m "S1: x"',
            f'env --chdir={other} git commit -m "S1: x"',
            f"""sh -c "cd {other}; git commit -m 'S1: x'" """,
            f'git -C {other} commit -m "S1: x"',
            f'git commit -m "S1: x" && cd {other}',
            f'git commit -m "S1: x" ; cd {other}',
        ]
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            for shape in shapes:
                assert mod.commit_prefix_allowed(
                    "S1: x", shape, repo_map=repo_map) is False, shape

    def test_obfuscated_cd_forms_deny_repo_route(self, tmp_path):
        """The shapes that defeated the earlier `\\bcd\\b` blacklist.

        A backslash-escaped `c\\d`, a quote-split `'c'd`, a newline-chained
        second statement, and a leading VAR=value assignment: none of them
        produces a bare `cd` token, and the round-2 review confirmed the first
        two run the cd builtin in zsh. The whitelist kills the class rather
        than the instances -- note that each is rejected here by STRUCTURE
        (a separator, or a non-`git` first token), not by recognizing `cd`.
        Mutation-sensitive: Task 3 mutation M5.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        other = tmp_path / "other"
        _init_feature_repo(repo)
        _init_feature_repo(other)
        repo_map = {str(repo): (self.STAGE_RE,)}
        shapes = [
            f'c\\d {other} && git commit -m "S1: x"',
            f"'c'd {other} && git commit -m \"S1: x\"",
            f'cd {other}\ngit commit -m "S1: x"',
            f'GIT_DIR={other}/.git git commit -m "S1: x"',
        ]
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            for shape in shapes:
                assert mod.commit_prefix_allowed(
                    "S1: x", shape, repo_map=repo_map) is False, shape

    def test_braced_expansion_denies_repo_route(self, tmp_path):
        """Codex P1: `${GIT_DIR:=/other/.git}` inside the message escapes the whitelist.

        The raw command contains no separator from the pre-fix set (no `;`,
        no `$(` -- only `${`), so the old whitelist ACCEPTED it, while bash's
        `:=` operator assigns-and-exports GIT_DIR during expansion and the
        commit lands in a DIFFERENT repo than the one route 2 verified
        (reproduced live: mapped repo got 0 commits, /other got 1). Bare `$`
        in _SHELL_SEPARATORS rejects the whole dollar class -- `${...}`,
        `$VAR`, and `$(...)` alike.

        Non-vacuity: the cwd IS the mapped repo and the message matches the
        stage regex, so with the pre-fix separator set this ALLOWS. Route 1 is
        the control: a conventional prefix still allows regardless of command
        shape, because route 1 never inspects the command.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        repo_map = {str(repo): (self.STAGE_RE,)}
        stage_msg = "S1: x${GIT_DIR:=/other/.git}"
        feat_msg = "feat: x${GIT_DIR:=/other/.git}"
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed(
                stage_msg, f'git commit -m "{stage_msg}"', repo_map=repo_map) is False
            assert mod.commit_prefix_allowed(
                feat_msg, f'git commit -m "{feat_msg}"', repo_map=repo_map) is True

    def test_non_plain_command_still_allows_conventional_prefix(self, tmp_path):
        """The whitelist narrows route 2 ONLY.

        A conventional prefix is allowed in every repo regardless of command
        shape -- route 1 returns before the command is ever inspected.
        """
        mod = self._mod()
        with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed(
                "feat: x", f'cd {tmp_path} && git commit -m "feat: x"') is True

    def test_dash_F_multiline_message_reaches_repo_route(self, tmp_path):
        """`git commit -F <file>` is the ONLY multi-line path into route 2 (QA finding 3).

        Heredocs and `$(cat ...)` shapes carry `\\n` / `$` in the RAW command,
        so the whitelist denies them; `-F` keeps the newlines in the FILE and
        the command itself stays a plain single-line `git commit`. This pins
        that a multi-line message whose FIRST line matches the stage regex
        takes route 2 end to end: extract_commit_message reads the file, and
        commit_prefix_allowed allows in the mapped repo.

        Gap-pinning, not RED-first: the behavior already holds. Verified
        non-vacuous by mutation on a scratch copy of hooks/: with route 2
        deleted from commit_prefix_allowed, the final assertion flips to False.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        repo_map = {str(repo): (self.STAGE_RE,)}
        msg_file = tmp_path / "commit-msg.txt"
        multiline = "S1: bootstrap the loader\n\nBody line one.\nBody line two."
        msg_file.write_text(multiline + "\n")
        command = f"git commit -F {msg_file}"
        extracted = mod.extract_commit_message(command)
        assert extracted == multiline
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed(extracted, command, repo_map=repo_map) is True

    # --- composition: the exact expression main() evaluates ---

    def test_composition_conventional_prefix_allowed_anywhere(self, tmp_path):
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        with self._in_dir(repo), _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            assert mod.commit_prefix_allowed("feat: x", self._commit("feat: x")) is True
            assert mod.commit_prefix_allowed("chore: x", self._commit("chore: x")) is True

    def test_composition_repo_route_allows_only_in_mapped_repo(self, tmp_path):
        mod = self._mod()
        mapped = tmp_path / "mapped"
        other = tmp_path / "other"
        _init_feature_repo(mapped)
        _init_feature_repo(other)
        repo_map = {str(mapped): (self.STAGE_RE, self.MILESTONE_RE)}
        with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
            with self._in_dir(mapped):
                assert mod.commit_prefix_allowed(
                    "S1: x", self._commit("S1: x"), repo_map=repo_map) is True
                assert mod.commit_prefix_allowed(
                    "M2.3: x", self._commit("M2.3: x"), repo_map=repo_map) is True
            with self._in_dir(other):
                assert mod.commit_prefix_allowed(
                    "S1: x", self._commit("S1: x"), repo_map=repo_map) is False

    def test_composition_env_route_survives(self, tmp_path):
        """R10 regression: codesight-mcp's process-global hatch still allows."""
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        with self._in_dir(repo), _env_override(
            "GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", r"^M\d+\.\d+: "
        ):
            assert mod.commit_prefix_allowed(
                "M0.1: add Makefile", self._commit("M0.1: add Makefile")) is True

    def test_composition_env_route_survives_a_malformed_map(self, tmp_path):
        """Route 2 must never prevent route 3 from being evaluated.

        Route 2 runs BEFORE route 3, so an exception escaping a malformed table
        entry would silently disable the env hatch codesight-mcp depends on --
        a crash masquerading as a config problem.

        Two entry shapes, one per escape mechanism:
          - None value: raises TypeError if the tuple guard is removed.
          - OVERFLOW_RE: re.compile raises OverflowError, which is NOT an
            re.error and was NOT in the original except tuple. Measured on 3.11
            and 3.12: re.compile(r"a{999999999999999999999999999999}") ->
            OverflowError, and isinstance(e, re.error) is False.
        Both must leave route 3 free to allow. Mutation-sensitive: Task 3
        mutations M6 and M6b.
        """
        mod = self._mod()
        repo = tmp_path / "repo"
        _init_feature_repo(repo)
        with self._in_dir(repo), _env_override(
            "GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", r"^M\d+\.\d+: "
        ):
            for bad in (None, (self.OVERFLOW_RE,)):
                assert mod.commit_prefix_allowed(
                    "M0.1: add Makefile", self._commit("M0.1: add Makefile"),
                    repo_map={str(repo): bad}) is True, bad

    def test_deleted_cwd_denies_repo_route_and_env_hatch_survives(self, tmp_path):
        """Pins _verified_repo_route_root's try/except (QA finding 2).

        A DELETED cwd makes os.getcwd() raise FileNotFoundError (an OSError)
        inside _verified_repo_route_root. Without its try/except the exception
        escapes commit_prefix_allowed entirely: route 2 crashes AND route 3
        (the env hatch codesight-mcp depends on) never runs. With it, route 2
        denies quietly and route 3 still allows -- mirror of
        test_composition_env_route_survives_a_malformed_map, one level up.

        No mocks: os.chdir into a fresh temp dir, then rmdir it out from under
        the process. Verified to pin the guard: deleting the try/except flips
        both assertions to raising FileNotFoundError (measured on a scratch
        copy of hooks/).
        """
        mod = self._mod()
        repo_map = {str(tmp_path): (self.STAGE_RE,)}
        old_cwd = os.getcwd()
        doomed = tempfile.mkdtemp(prefix="deleted-cwd-")
        try:
            os.chdir(doomed)
            os.rmdir(doomed)
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
                assert mod.commit_prefix_allowed(
                    "S1: x", self._commit("S1: x"), repo_map=repo_map) is False
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", r"^M\d+\.\d+: "):
                assert mod.commit_prefix_allowed(
                    "M0.1: add Makefile", self._commit("M0.1: add Makefile"),
                    repo_map=repo_map) is True
        finally:
            os.chdir(old_cwd)

    def test_call_site_is_wired_to_the_composed_helper(self):
        """Dark-feature guard: a helper main() never calls has no effect.

        A reachability assertion on main()'s source, not a behavior test -- the
        only check that fails if the line-1124 rewire is forgotten, since every
        other test calls the helpers directly.

        Substring containment is NOT enough: if the new line were ADDED while
        the old expression stayed BELOW it, the old assignment would win, the
        map would be dark, and a containment-only assert would still pass. So
        this parses main() and requires EXACTLY ONE assignment to has_prefix,
        whose value is exactly the expected call -- a second assignment, an
        assignment of anything else, or a different argument list all fail.
        Mutation-sensitive: Task 3 mutation M2.
        """
        import ast
        import inspect
        mod = self._mod()
        tree = ast.parse(inspect.getsource(mod.main))
        assigns = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "has_prefix" for t in node.targets)
        ]
        assert len(assigns) == 1, f"expected exactly 1 has_prefix assignment, got {len(assigns)}"
        call = assigns[0].value
        assert isinstance(call, ast.Call), f"has_prefix must be a call, got {type(call).__name__}"
        assert isinstance(call.func, ast.Name) and call.func.id == "commit_prefix_allowed"
        assert [a.id for a in call.args if isinstance(a, ast.Name)] == ["msg_text", "command"]
        assert len(call.args) == 2 and not call.keywords

    # --- end to end through the real hook subprocess ---

    def test_stage_prefix_blocked_in_unmapped_repo_via_hook(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """Repo-scoping proof at the real entry point: an S-prefix commit in a
        repo that is NOT in the map is still blocked.

        SCOPE-REGRESSION GUARD, not a RED-first test. It touches no new symbol
        and asserts behavior that is already true today (`S1:` is not a
        conventional prefix, so the pre-change hook blocks it too) -- it is
        GREEN before AND after, and that is its job: it proves the new allow
        route did not leak out of the mapped repo. It is the one test in this
        class exempt from the Step 5 all-must-fail rule.
        """
        _init_feature_repo(tmp_path)
        _seed_verification_state(tmp_state_dir)
        with self._in_dir(tmp_path):
            event = make_event("Bash", command='git commit -m "S1: unmapped repo"')
            with _env_override("GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE", None):
                result = run_hook("git-safety-guard.py", event)
            assert result.returncode == 0, f"hook must exit 0, got {result.returncode}; stderr={result.stderr!r}"
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "FORMAT ERROR" in result.parsed["reason"]


class TestCommitMessageUnparseable:
    """Tests for block-by-default when message can't be extracted."""

    def test_blocks_commit_with_no_message_flag(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "UNPARSEABLE" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_allows_amend_without_message(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit --amend --no-edit')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_bypass_rationalization_in_error(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Verify the hook bypass rationalization appears in block messages."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir)
        try:
            event = make_event("Bash", command='git commit -m "add stuff"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "block"
            assert "hook is parsing incorrectly" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)


class TestExitCodeCheck:
    """Tests that the commit gate checks verification exit codes, not just existence."""

    def test_advises_commit_when_tests_failed(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Commit is advisory (not blocked) when most recent test run had non-zero exit code."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=1, lint_exit_code=0)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "allow"
            assert "FAILED" in result.parsed["reason"]
            assert "Tests failed" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_advises_commit_when_lint_failed(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Commit is advisory (not blocked) when most recent lint run had non-zero exit code."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=0, lint_exit_code=1)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "allow"
            assert "FAILED" in result.parsed["reason"]
            assert "Lint failed" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_advises_commit_when_both_failed(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Commit is advisory (not blocked) when both test and lint runs failed."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=2, lint_exit_code=1)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "allow"
            assert "Tests failed" in result.parsed["reason"]
            assert "Lint failed" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_allows_commit_when_both_passed(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Commit allowed when both test and lint exit codes are 0."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=0, lint_exit_code=0)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_allows_commit_when_exit_codes_unknown(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Commit allowed when exit codes are None (unknown — PreToolUse fallback)."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=None, lint_exit_code=None)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_pytest_exit_code_5_treated_as_passing(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Exit code 5 (pytest no tests collected) should not block commits."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=5, lint_exit_code=0)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == ""
        finally:
            os.chdir(old_cwd)

    def test_pre_existing_failure_rationalization_in_message(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """Advisory message includes named rationalization about pre-existing failures."""
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        _seed_verification_state(tmp_state_dir, test_exit_code=1, lint_exit_code=0)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None
            assert result.parsed["decision"] == "allow"
            assert "pre-existing failure" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)


class TestPostToolUseCapture:
    """Tests for PostToolUse behavior with the real tool_response schema."""

    def test_posttooluse_tool_response_event_no_exit_code_captured(
        self, run_hook, make_event, tmp_state_dir
    ):
        """Reality test: a real PostToolUse `tool_response`-keyed event does NOT produce
        a captured non-None exit code in state.

        Documents the REAL wire schema (01-02-PROBE-FINDING.md): CC delivers PostToolUse
        Bash results under `tool_response` (keys: stdout/stderr/interrupted/isImage/
        noOutputExpected — NO exit_code). Because git-safety-guard.py :752 discriminates
        Pre vs Post on `"tool_result" in ev`, a real `tool_response`-only event has NO
        `tool_result` key and is therefore routed to the PreToolUse branch, which records
        exit_code=None. This is WHY de-registering git-safety-guard from PostToolUse is
        safe: even if it received real PostToolUse events it could never capture exit codes
        from them. The hook cannot capture failures from real PostToolUse events.
        """
        import hashlib
        import json
        from pathlib import Path

        # Arrange: REAL PostToolUse wire shape — `tool_response` key, NO `tool_result`,
        # NO exit_code field. Build the dict literally (not via make_event, which only
        # adds `tool_result`).
        real_post_tool_use_event = {
            "tool_name": "Bash",
            "tool_input": {"command": "pytest tests/"},
            "tool_response": {
                "stdout": "FAILED test_foo.py::test_bar - AssertionError",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
                # NO exit_code — matches 01-02-PROBE-FINDING.md ground truth
            },
        }

        # Seed a prior state entry so the hook has a state file to append to
        _seed_verification_state(tmp_state_dir, test_exit_code=None, lint_exit_code=None)

        # Act: run the hook — no `tool_result` key → routes to PreToolUse branch,
        # tracks command with exit_code=None (the PreToolUse fallback behaviour)
        result = run_hook("git-safety-guard.py", real_post_tool_use_event)

        # The hook is silent (no JSON output) for a non-git command
        assert result.returncode == 0, f"Hook crashed: stderr={result.stderr!r}"
        assert result.stdout.strip() == "", (
            f"Hook should emit no output for this event; got: {result.stdout!r}"
        )

        # Assert: the captured exit code is None — the PreToolUse fallback records None
        # because no exit_code field existed on the real `tool_response` payload
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        if state_file.exists():
            st = json.loads(state_file.read_text())
            verifications = st.get("verifications", [])
            pytest_entries = [v for v in verifications if "pytest" in v["command"]]
            if pytest_entries:
                last_pytest = pytest_entries[-1]
                assert last_pytest["exit_code"] is None, (
                    f"Expected exit_code=None (PreToolUse fallback, no exit_code on wire), "
                    f"got {last_pytest['exit_code']!r}"
                )

    def test_failed_state_produces_advisory_not_block_on_commit(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """A state with exit_code=1 recorded produces advisory (not block) on commit."""
        # Arrange: state with a failed pytest run (exit_code=1)
        _seed_verification_state(tmp_state_dir, test_exit_code=1, lint_exit_code=0)

        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            # Act: PreToolUse commit attempt
            ev = make_event("Bash", command='git commit -m "feat: something"')
            result = run_hook("git-safety-guard.py", ev)

            # Assert: advisory (allow + reason), NOT block
            assert result.parsed is not None, (
                f"Expected advisory JSON, got: {result.stdout!r}"
            )
            assert result.parsed["decision"] == "allow", (
                f"Expected advisory (allow), got decision={result.parsed['decision']!r}"
            )
            assert "FAILED" in result.parsed["reason"], (
                "Advisory reason should mention FAILED"
            )
        finally:
            os.chdir(old_cwd)

    def test_posttooluse_none_tool_result_does_not_crash(
        self, run_hook, make_event, tmp_state_dir
    ):
        """PostToolUse with None/string tool_result does not crash and stays silent."""
        # tool_result=None: make_event omits tool_result entirely — use a string instead
        # to exercise the string-path in _extract_exit_code
        ev = make_event("Bash", command="pytest tests/", tool_result="some output text")
        result = run_hook("git-safety-guard.py", ev)
        # Should be silent (no block, no crash)
        assert result.returncode == 0, f"Hook crashed: stderr={result.stderr!r}"
        assert result.stdout.strip() == "", (
            f"Expected silent output for string tool_result, got: {result.stdout!r}"
        )

    def test_posttooluse_missing_tool_result_no_output(
        self, run_hook, make_event, tmp_state_dir
    ):
        """PostToolUse event with no tool_result field (omitted) is treated as PreToolUse.

        Codifies the dormant discriminator: git-safety-guard.py :752 gates on
        `"tool_result" in ev`; a real PostToolUse event (which carries `tool_response`,
        not `tool_result`) therefore falls through to the PreToolUse branch. This is
        consistent with git-safety-guard being de-registered from PostToolUse — it was
        never routing real PostToolUse events correctly anyway.
        """
        # When tool_result is not in the event, the hook treats it as PreToolUse.
        # A non-git command should produce no output (silent pass-through).
        ev = make_event("Bash", command="pytest tests/")
        # No tool_result key → PreToolUse path → tracks as verification, no output
        result = run_hook("git-safety-guard.py", ev)
        assert result.returncode == 0
        assert result.stdout.strip() == ""

    def test_missing_verification_still_blocks(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """Regression: no recent test/lint verification → missing path still BLOCKS."""
        import hashlib
        from pathlib import Path

        # Arrange: empty/no state file (no verification run at all)
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        if state_file.exists():
            state_file.unlink()

        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            ev = make_event("Bash", command='git commit -m "feat: untested change"')
            result = run_hook("git-safety-guard.py", ev)

            # Assert: hard BLOCK (missing path, not advisory)
            assert result.parsed is not None, (
                f"Expected block JSON, got: {result.stdout!r}"
            )
            assert result.parsed["decision"] == "block", (
                f"Expected block for missing verification, got {result.parsed['decision']!r}"
            )
            assert "NOT run" in result.parsed["reason"] or "MUST run" in result.parsed["reason"], (
                f"Expected 'NOT run'/'MUST run' in block reason: {result.parsed['reason']!r}"
            )
        finally:
            os.chdir(old_cwd)

    def test_post_tool_use_does_not_record_commit(self, run_hook, make_event, tmp_state_dir):
        """PostToolUse recording gate excludes commit/push: a command that runs a
        real test runner AND a `git commit` must NOT be appended to the
        verification state, so it cannot self-satisfy a later commit's
        checklist. Pins the second recording gate (is_commit_or_push at
        _handle_post_tool_use).

        Non-vacuous: the command's first `&&` segment is `pytest -q`, so
        is_verification(command) is True; WITHOUT the is_commit_or_push guard,
        _handle_post_tool_use would append the command. (A commit whose MESSAGE
        merely mentions pytest is no longer a verification at all, so it could
        not pin this guard.) The `tool_result` key routes the event to the
        PostToolUse branch (main() discriminates on `"tool_result" in ev`), which
        is the gate under test.
        """
        # Seed a prior state so there is a file to read back and a baseline count.
        _seed_verification_state(tmp_state_dir, test_exit_code=None, lint_exit_code=None)
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        before = json.loads(state_file.read_text())["verifications"]

        # PostToolUse event: the `tool_result` key routes to _handle_post_tool_use.
        commit_command = 'pytest -q && git commit -m "test: add pytest coverage"'
        event = make_event("Bash", command=commit_command,
                           tool_result={"stdout": "", "exit_code": 0})
        result = run_hook("git-safety-guard.py", event)
        assert result.returncode == 0, f"hook crashed: stderr={result.stderr!r}"

        after = json.loads(state_file.read_text())["verifications"]
        # The commit command must NOT have been appended as a verification.
        assert all("git commit" not in v["command"] for v in after), (
            f"commit was recorded as a verification: {after!r}"
        )
        assert len(after) == len(before), (
            f"state length changed (commit recorded?): before={len(before)}, after={len(after)}"
        )


# ---------------------------------------------------------------------------
# Helpers for submodule-pointer (gitlink) tests
# ---------------------------------------------------------------------------

def _git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    """Run a git command in the given directory."""
    return subprocess.run(
        ["git"] + args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=check,
        env={**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@test.com",
             "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@test.com"},
    )


def _make_repo_with_commit(path: Path, branch: str = "feat/test") -> None:
    """Initialise a git repo at *path* with a single commit on *branch*.

    Uses a non-protected branch name by default so the branch guard does not
    fire during tests that focus on the docs-only / pointer-only exemptions.
    """
    _git(["init", "-b", branch, str(path)], cwd=path.parent)
    (path / "README.md").write_text("# inner\n")
    _git(["add", "README.md"], cwd=path)
    _git(["commit", "-m", "chore: initial"], cwd=path)


def _stage_gitlink(outer: Path, inner: Path) -> None:
    """Stage the inner repo as a gitlink in the outer repo.

    git treats an un-tracked directory that is itself a git repo as a
    gitlink (mode 160000) when added — exactly what a submodule pointer is.
    """
    _git(["add", str(inner)], cwd=outer)


def _verify_gitlink_staged(outer: Path, inner: Path) -> bool:
    """Return True if the inner path is staged as mode 160000 in the outer repo."""
    result = _git(["diff", "--cached", "--raw"], cwd=outer)
    rel = inner.relative_to(outer)
    for line in result.stdout.splitlines():
        # Format: :old-mode new-mode old-sha new-sha status\tpath
        if str(rel) in line and "160000" in line:
            return True
    return False


class TestPointerOnlyCommit:
    """Tests for is_pointer_only_commit exemption (submodule gitlink-only commits)."""

    def test_pointer_only_returns_true_and_hook_skips_checklist(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """Staging only a gitlink change → hook allows commit without checklist."""
        # Arrange: outer repo with infrastructure already committed, inner repo staged
        # as a new gitlink entry (mode 160000 addition).
        outer = tmp_path / "outer"
        inner = outer / "sub"
        outer.mkdir()

        # Bootstrap the outer repo with Makefile (so infrastructure check fires).
        _git(["init", "-b", "feat/test", str(outer)], cwd=outer.parent)
        (outer / "Makefile").touch()
        (outer / "README.md").write_text("# outer\n")
        _git(["add", "Makefile", "README.md"], cwd=outer)
        _git(["commit", "-m", "chore: initial"], cwd=outer)

        # Create and bootstrap the inner repo.
        inner.mkdir()
        _make_repo_with_commit(inner)

        # Stage the inner repo as a gitlink (new addition, mode 160000).
        _stage_gitlink(outer, inner)

        assert _verify_gitlink_staged(outer, inner), (
            "Setup failed: inner repo not staged as mode 160000 in outer repo"
        )

        old_cwd = os.getcwd()
        os.chdir(str(outer))
        # Do NOT seed verification state — checklist would block if it fires.
        try:
            command = f'cd {outer} && git commit -m "chore: bump sub pointer"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            # Hook should allow (no block output) because it's pointer-only.
            assert result.stdout.strip() == "", (
                f"Expected silent allow for pointer-only commit, got: {result.stdout!r}"
            )
        finally:
            os.chdir(old_cwd)

    def test_mixed_gitlink_and_py_file_is_not_exempt(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """Staging a gitlink plus a .py file → not pointer-only → checklist applies."""
        # Arrange: outer repo with infrastructure committed first, then both a
        # gitlink and a .py file staged together.
        outer = tmp_path / "outer"
        inner = outer / "sub"
        outer.mkdir()

        # Bootstrap outer with infrastructure only (no sub yet).
        _git(["init", "-b", "feat/test", str(outer)], cwd=outer.parent)
        (outer / "Makefile").touch()
        _git(["add", "Makefile"], cwd=outer)
        _git(["commit", "-m", "chore: initial"], cwd=outer)

        inner.mkdir()
        _make_repo_with_commit(inner)

        # Stage both the gitlink and a .py file

        old_cwd = os.getcwd()
        os.chdir(str(outer))
        # No verification state → checklist fires and blocks.
        try:
            command = f'cd {outer} && git commit -m "feat: add module"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            # Should be blocked by the verification checklist (not pointer-only).
            assert result.parsed is not None, (
                f"Expected block for mixed commit, got empty stdout: {result.stderr!r}"
            )
            assert result.parsed["decision"] == "block"
        finally:
            os.chdir(old_cwd)

    def test_docs_only_commit_still_exempt(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """Regression: a docs-only .md commit remains exempt after pointer logic added."""
        # Arrange: repo with infrastructure committed, then only a .md file staged.
        outer = tmp_path / "outer"
        outer.mkdir()

        _git(["init", "-b", "feat/test", str(outer)], cwd=outer.parent)
        (outer / "Makefile").touch()
        _git(["add", "Makefile"], cwd=outer)
        _git(["commit", "-m", "chore: initial"], cwd=outer)

        (outer / "NOTES.md").write_text("# notes\n")
        _git(["add", "NOTES.md"], cwd=outer)

        old_cwd = os.getcwd()
        os.chdir(str(outer))
        # No verification state — exemption must fire before checklist.
        try:
            command = f'cd {outer} && git commit -m "docs: update notes"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.stdout.strip() == "", (
                f"Expected silent allow for docs-only commit, got: {result.stdout!r}"
            )
        finally:
            os.chdir(old_cwd)

    def test_empty_staged_is_not_pointer_only(
        self, run_hook, make_event, tmp_state_dir, tmp_path
    ):
        """Empty staged set → is_pointer_only_commit returns False (fail-safe)."""
        # Arrange: repo with infrastructure committed, nothing else staged.
        outer = tmp_path / "outer"
        outer.mkdir()

        _git(["init", "-b", "feat/test", str(outer)], cwd=outer.parent)
        (outer / "Makefile").touch()
        _git(["add", "Makefile"], cwd=outer)
        _git(["commit", "-m", "chore: initial"], cwd=outer)
        # Nothing staged now.

        old_cwd = os.getcwd()
        os.chdir(str(outer))
        # No verification state — if fail-safe fires correctly, checklist blocks.
        try:
            command = f'cd {outer} && git commit -m "chore: empty"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            # Should be blocked (by checklist, since nothing is staged and both
            # pointer-only and docs-only must return False for empty staged set).
            assert result.parsed is not None, (
                f"Expected block for empty staged commit, got: {result.stderr!r}"
            )
            assert result.parsed["decision"] == "block"
        finally:
            os.chdir(old_cwd)


# ---------------------------------------------------------------------------
# Helpers for branch-check chaining tests
# ---------------------------------------------------------------------------

def _make_repo_on_branch(path: Path, branch: str = "main") -> None:
    """Initialise a git repo at *path* with a single commit on *branch*."""
    _git(["init", "-b", branch, str(path)], cwd=path.parent)
    (path / "README.md").write_text(f"# repo on {branch}\n")
    _git(["add", "README.md"], cwd=path)
    _git(["commit", "-m", "chore: initial"], cwd=path)


class TestBranchCheckChainingBypass:
    """Tests for the chained-command branch-check bypass bug.

    Bug: git_subcmd = extract_git_command(command) returns the FIRST git
    subcommand.  For `git add f && git commit -m x`, git_subcmd is 'add',
    so the condition `git_subcmd in ('commit', 'push', 'merge')` is False
    and the branch check is skipped — a direct commit to main slips through.

    Fix: replace the fragile first-token condition with is_commit_push_or_merge(command),
    which uses a regex to find commit/push/merge *anywhere* in the command.
    """

    def test_chained_add_then_commit_blocked_on_main(self, run_hook, make_event, tmp_path):
        """BUG REPRO: chained `git add f && git commit -m x` on main → BLOCKED.

        This test must be RED before the fix (the bug lets the commit through).
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")

        # Stage a new file for the chained command to commit.
        (repo / "new_file.py").write_text("x = 1\n")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'cd {repo} && git add new_file.py && git commit -m "feat: add x"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for chained commit on main, got silent allow. "
                f"stderr: {result.stderr!r}"
            )
            assert result.parsed["decision"] == "block"
            assert "feature branch" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_plain_commit_on_main_still_blocked(self, run_hook, make_event, tmp_path):
        """Regression: plain `git commit -m x` on main → still BLOCKED after fix."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'cd {repo} && git commit -m "feat: plain commit"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for plain commit on main, got: {result.stdout!r}"
            )
            assert result.parsed["decision"] == "block"
            assert "feature branch" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_chained_add_then_commit_allowed_on_feature_branch(
        self, run_hook, make_event, tmp_path
    ):
        """Chained `git add f && git commit -m x` on a feature branch → NOT blocked."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature/x")

        (repo / "new_file.py").write_text("x = 1\n")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'cd {repo} && git add new_file.py && git commit -m "feat: add x"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            # The branch check must NOT fire (we're on a feature branch).
            # The verification checklist may fire (no infra in repo), but
            # that's a different block — we verify it's not a branch-guard block.
            if result.parsed is not None and result.parsed.get("decision") == "block":
                reason = result.parsed["reason"]
                assert "feature branch" not in reason.lower(), (
                    f"Branch guard incorrectly fired on feature branch: {reason!r}"
                )
        finally:
            os.chdir(old_cwd)

    def test_sudo_wrapper_commit_on_main_blocked(self, run_hook, make_event, tmp_path):
        """`sudo -u bob git commit` on main → BLOCKED (wrapper-option under-detection fix).

        Before the fix, `sudo -u bob git commit` parsed to NO invocation (the
        predecessor `bob` is sudo's `-u` value, and the blunt dash rule never
        looked past it), so a real commit reached main un-gated. The segment head
        `sudo` is an exec-wrapper, so the git token is now detected as head, Gate A
        resolves the cwd (no dir-change op → base = repo), sees main, and blocks.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = "sudo -u bob git commit -m 'feat: add x'"
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for sudo-wrapped commit on main, got: {result.stdout!r}"
            )
            assert result.parsed["decision"] == "block"
            assert "feature branch" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_git_merge_on_main_blocked(self, run_hook, make_event, tmp_path):
        """git merge on main → BLOCKED (verifies merge is covered by the fix)."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'cd {repo} && git merge feature/x'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for merge on main, got: {result.stdout!r}"
            )
            assert result.parsed["decision"] == "block"
            assert "feature branch" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_delete_only_push_on_main_not_blocked(self, run_hook, make_event, tmp_path):
        """Delete-only push on main → NOT blocked (is_delete_only_push exemption preserved)."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'cd {repo} && git push origin :old-branch'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            # A delete-only push must NOT be blocked by the branch guard.
            if result.parsed is not None and result.parsed.get("decision") == "block":
                reason = result.parsed["reason"]
                assert "feature branch" not in reason.lower(), (
                    f"Branch guard incorrectly blocked delete-only push: {reason!r}"
                )
        finally:
            os.chdir(old_cwd)

    def test_subshell_cd_commit_blocked_on_feature(self, run_hook, make_event, tmp_path):
        """`(cd /elsewhere && git commit)` → BLOCKED as ambiguous even on a feature branch (Fix A).

        A commit hidden in a subshell defeated the dir-change parser, so Gate A
        resolved the cwd and checked the WRONG repo. The commit is still detected
        (the trailing `)` no longer glues to `commit`), and the resolver flags the
        unquoted grouping construct as ambiguous, so Gate A blocks with the
        ambiguous-working-directory message regardless of the branch. Using a
        feature-branch repo proves it is the AMBIGUOUS block, not the branch block.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature/x")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'(cd {repo} && git commit -m "feat: x")'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for subshell commit, got silent allow. "
                f"stderr: {result.stderr!r}"
            )
            assert result.parsed["decision"] == "block"
            assert "ambiguous working directory" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_brace_group_cd_commit_blocked_on_feature(self, run_hook, make_event, tmp_path):
        """`{ cd /elsewhere && git commit; }` → BLOCKED as ambiguous (Fix A)."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature/x")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'{{ cd {repo} && git commit -m "feat: x"; }}'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for brace-group commit, got silent allow. "
                f"stderr: {result.stderr!r}"
            )
            assert result.parsed["decision"] == "block"
            assert "ambiguous working directory" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_conventional_scope_message_not_ambiguous_blocked(self, run_hook, make_event, tmp_path):
        """`git commit -m "fix(parser): x"` on a feature branch → NOT ambiguous-blocked (Fix A guard).

        The quote-aware grouping guard must let a conventional-commit scope
        message (literal parens inside quotes) resolve cleanly. Any block here
        must NOT be the ambiguous-working-directory block.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature/x")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = 'git commit -m "fix(parser): tidy (again)"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            if result.parsed is not None and result.parsed.get("decision") == "block":
                reason = result.parsed["reason"]
                assert "ambiguous working directory" not in reason.lower(), (
                    f"Grouping guard falsely blocked a scoped conventional-commit "
                    f"message: {reason!r}"
                )
        finally:
            os.chdir(old_cwd)

    def test_glued_semicolon_chain_blocked_on_main(self, run_hook, make_event, tmp_path):
        """`git add f;git commit` (glued `;`) on main → BLOCKED (Fix B end-to-end).

        The glued `;` used to fuse `f;git` so the commit was never detected and
        the branch check was skipped. With the tokeniser splitting the glued
        separator, the commit is detected and Gate A blocks on main.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        (repo / "new_file.py").write_text("x = 1\n")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = f'cd {repo} && git add new_file.py;git commit -m "feat: add x"'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, (
                f"Expected BLOCK for glued-`;` commit on main, got silent allow. "
                f"stderr: {result.stderr!r}"
            )
            assert result.parsed["decision"] == "block"
        finally:
            os.chdir(old_cwd)

    def test_post_commit_cd_allowed_on_feature(self, run_hook, make_event, tmp_path):
        """`git commit && cd /tmp` on a feature branch → NOT ambiguous-blocked (Fix C).

        A `cd` positioned AFTER the commit cannot change the commit's cwd, so it
        must not trip the ambiguous-working-directory guard. Any block here must
        NOT be the ambiguous block.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature/x")
        (repo / "new_file.py").write_text("x = 1\n")

        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            command = 'git commit -m "feat: add x" && cd /tmp'
            event = make_event("Bash", command=command)
            result = run_hook("git-safety-guard.py", event)
            if result.parsed is not None and result.parsed.get("decision") == "block":
                reason = result.parsed["reason"]
                assert "ambiguous working directory" not in reason.lower(), (
                    f"Post-commit cd falsely tripped the ambiguous guard: {reason!r}"
                )
        finally:
            os.chdir(old_cwd)


# ---------------------------------------------------------------------------
# Tests for has_project_infrastructure with script-less package.json fix
# ---------------------------------------------------------------------------

class TestHasProjectInfrastructurePackageJson:
    """Unit tests for has_project_infrastructure() with package.json refinement.

    A script-less package.json (scripts: {} or no test/lint keys) must NOT
    count as infrastructure — it provides no runnable verification command
    and would make the verification checklist permanently un-satisfiable.
    """

    def _infra(self, tmp_path: Path) -> bool:
        """Load and call has_project_infrastructure from the hook file directly.

        Uses spec_from_file_location because the filename contains a hyphen and
        cannot be imported as a regular Python module name.  Reloads each call
        so post-fix state is always reflected.
        """
        import importlib.util
        hook_path = Path(__file__).parent.parent / "git-safety-guard.py"
        spec = importlib.util.spec_from_file_location("git_safety_guard", str(hook_path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.has_project_infrastructure(str(tmp_path))

    def test_scriptless_package_json_is_not_infra(self, tmp_path):
        """(a) BUG REPRO: package.json with empty scripts → not infrastructure.

        RED before the fix (currently returns True unconditionally).
        """
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {}}))
        assert self._infra(tmp_path) is False

    def test_package_json_with_test_script_is_infra(self, tmp_path):
        """(b) package.json with a 'test' script → infrastructure."""
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "jest"}}))
        assert self._infra(tmp_path) is True

    def test_package_json_with_lint_script_is_infra(self, tmp_path):
        """(c) package.json with a 'lint' script → infrastructure."""
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {"lint": "eslint ."}}))
        assert self._infra(tmp_path) is True

    def test_package_json_build_only_is_not_infra(self, tmp_path):
        """(d) BUG REPRO: package.json with only a 'build' script → not infrastructure.

        RED before the fix (currently returns True unconditionally).
        """
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {"build": "webpack"}}))
        assert self._infra(tmp_path) is False

    def test_scriptless_package_json_plus_pyproject_is_infra(self, tmp_path):
        """(e) Script-less package.json + pyproject.toml → True (other marker counts)."""
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {}}))
        (tmp_path / "pyproject.toml").write_text("[tool.poetry]\n")
        assert self._infra(tmp_path) is True

    def test_malformed_package_json_is_infra_fail_safe(self, tmp_path):
        """(f) Malformed/truncated package.json → True (fail-safe: assume verification needed)."""
        (tmp_path / "package.json").write_text("{ not json")
        assert self._infra(tmp_path) is True

    def test_empty_dir_is_not_infra(self, tmp_path):
        """(g) Empty dir with no markers → False (docs-only behavior preserved)."""
        assert self._infra(tmp_path) is False


class TestLongCommandVerificationTracking:
    """The full command (not command[:100]) must be stored so (a) the commit gate's
    test/lint regex matches a verify token even past char 100, and (b) the PreToolUse
    dedup distinguishes commands that differ only in their tail."""

    def _state_path(self, session_id: str) -> Path:
        session_hash = hashlib.sha256(session_id.encode()).hexdigest()[:12]
        return Path(f"/tmp/claude-verification-{session_hash}.json")

    def test_full_command_stored_untruncated(self, run_hook, make_event, tmp_state_dir):
        cmd = "cd /repo && echo " + ("x" * 110) + " && cargo test --workspace"
        assert "cargo test" not in cmd[:100]
        run_hook("git-safety-guard.py",
                 make_event("Bash", command=cmd, tool_result={"exit_code": 0}))
        st = json.loads(self._state_path(tmp_state_dir).read_text())
        stored = st["verifications"][-1]["command"]
        assert stored == cmd
        assert "cargo test" in stored

    def test_dedup_distinguishes_commands_differing_only_in_tail(self, run_hook, make_event, tmp_state_dir):
        pad = "x" * 90
        cmd_a = f"cd /repo && echo {pad} && cargo test --workspace --all-features"
        cmd_b = f"cd /repo && echo {pad} && cargo test --workspace --lib"
        assert cmd_a[:100] == cmd_b[:100]
        run_hook("git-safety-guard.py", make_event("Bash", command=cmd_a))
        run_hook("git-safety-guard.py", make_event("Bash", command=cmd_b))
        st = json.loads(self._state_path(tmp_state_dir).read_text())
        stored = [v["command"] for v in st["verifications"]]
        assert cmd_a in stored and cmd_b in stored


# ---------------------------------------------------------------------------
# Tests for check_codex_digest_sync (inline build-digest.py --check gate)
# ---------------------------------------------------------------------------

def _load_hook_module():
    """Import git-safety-guard.py as a module (hyphenated filename)."""
    import importlib.util
    hook_path = Path(__file__).parent.parent / "git-safety-guard.py"
    spec = importlib.util.spec_from_file_location("git_safety_guard", str(hook_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Real-shaped entry: a single '**Design default:**' line is required by
# build-digest.py's design face, and the 3rd table column is required by its
# review face — header text MUST be the real "Check before dispatch" (not the
# abbreviated "Check") so review-face extraction succeeds on these fixtures.
_ENTRY_P1 = (
    "# P1\n\n"
    "| ID | Pattern | Check before dispatch |\n"
    "|----|---------|----------------------|\n"
    "| P1 | Phantom symbol | Grep for every named symbol. |\n\n"
    "**Design default:** Verify every symbol the plan names exists before writing the plan.\n"
)

_ENTRY_C1 = (
    "# C1\n\n"
    "| ID | Pattern | Check before dispatch |\n"
    "|----|---------|----------------------|\n"
    "| C1 | Single-gate path trust | Classify path-shaped fields into tiers. |\n\n"
    "**Design default:** Classify a path-shaped field as identifier / fs-path / repo-relative.\n"
)


def _build_codex_repo(root: Path) -> Path:
    """Create a git repo containing the REAL build-digest.py + real-shaped entries.

    Copies the actual generator script so check_codex_digest_sync runs the real
    code (no mocks). Returns the repo root.
    """
    so = root / "skills" / "second-opinion"
    entries = so / "codex-learnings.d"
    scripts = so / "scripts"
    entries.mkdir(parents=True)
    scripts.mkdir(parents=True)

    # Copy the REAL generator script.
    real_script = Path(__file__).parent.parent.parent / "skills" / "second-opinion" / "scripts" / "build-digest.py"
    (scripts / "build-digest.py").write_text(real_script.read_text(encoding="utf-8"), encoding="utf-8")

    # Write real-shaped entries.
    (entries / "p01-phantom-symbol.md").write_text(_ENTRY_P1, encoding="utf-8")
    (entries / "c01-single-gate-path-trust.md").write_text(_ENTRY_C1, encoding="utf-8")

    # Give the repo verification infrastructure (irrelevant to the digest gate
    # but keeps the fixture realistic).
    (root / "Makefile").touch()

    _git(["init", "-b", "feat/test", str(root)], cwd=root.parent)
    _git(["add", "."], cwd=root)
    _git(["commit", "-m", "chore: initial codex tree"], cwd=root)
    return root


def _regenerate_digest(root: Path) -> None:
    """Run the real build-digest.py (no --check) to write an in-sync design digest."""
    script = root / "skills" / "second-opinion" / "scripts" / "build-digest.py"
    subprocess.run(["python3", str(script)], check=True, capture_output=True, text=True)


def _regenerate_review_digest(root: Path) -> None:
    """Run the real build-digest.py --face review (no --check) to write an in-sync review digest."""
    script = root / "skills" / "second-opinion" / "scripts" / "build-digest.py"
    subprocess.run(
        ["python3", str(script), "--face", "review"], check=True, capture_output=True, text=True
    )


class TestCodexDigestSyncGate:
    """check_codex_digest_sync runs the REAL build-digest.py --check inline."""

    def test_fires_when_entry_edited_and_digest_stale(self, tmp_path):
        """(a) LOAD-BEARING: edited entry + stale digest → returns a block message."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Generate an in-sync digest, commit it, then EDIT an entry's Design
        # default WITHOUT regenerating the digest → digest is now stale.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A COMPLETELY DIFFERENT default that the stale digest does not reflect.\n",
        ), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: tweak p01 default"'
        block = mod.check_codex_digest_sync(command, str(repo))

        # The gate FIRES: returns a non-None block message naming the fix.
        assert block is not None, "Gate must FIRE (return a block message) for a stale digest"
        assert "CODEX DIGEST STALE" in block
        assert "run build-digest.py to regenerate the digest, then re-commit" in block
        assert "the entry change is trivial" in block

    def test_returns_none_when_digest_in_sync(self, tmp_path):
        """(b) entry committed with BOTH digests correctly regenerated → None (allowed)."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Edit an entry AND regenerate BOTH digests so they are in sync, stage all.
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, every time.",
        ), encoding="utf-8")
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: tweak p01 and regen"'
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_both_faces_clean_returns_none(self, tmp_path):
        """BOTH faces clean → allow. Named explicitly per the design/review two-face gate."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, in both faces.",
        ), encoding="utf-8")
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: tweak p01, both digests in sync"'
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_design_clean_review_stale_blocks(self, tmp_path):
        """design digest clean, review digest STALE → block (no early return after design passes).

        Editing ONLY the check-face table cell (leaving the Design default
        sentence untouched) leaves the design render byte-identical to the
        committed baseline (design stays clean) while the review render now
        diverges from the committed baseline (review goes stale). Proves
        19b2: the design face passing must NOT short-circuit the review check.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Establish an in-sync BASELINE for both faces and commit them.
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add both digests"], cwd=repo)

        # Edit ONLY the check-face table cell; the Design default sentence is
        # untouched, so the design render still matches the committed baseline.
        # Deliberately do NOT regenerate either digest — the review digest now
        # diverges from this edit; the design digest still matches (nothing
        # about the Design default line changed).
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "| P1 | Phantom symbol | Grep for every named symbol. |",
            "| P1 | Phantom symbol | Grep for every named symbol, always. |",
        ), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: tweak p01 check face only"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "review face must independently block even when design is clean"
        assert "CODEX DIGEST STALE" in block
        assert "[review face]" in block
        assert "codex-learnings-review-digest.md" in block
        assert "[design face]" not in block, "design face is clean and must not be listed as stale"

    def test_design_stale_review_clean_blocks(self, tmp_path):
        """design digest STALE, review digest clean → block (no early return after review passes).

        Editing ONLY the Design default sentence (leaving the check-face table
        cell untouched) leaves the review render byte-identical to the
        committed baseline (review stays clean) while the design render now
        diverges from the committed baseline (design goes stale). Proves
        19b2: the review face passing must NOT short-circuit the design check.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Establish an in-sync BASELINE for both faces and commit them.
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add both digests"], cwd=repo)

        # Edit ONLY the Design default sentence; the check-face table cell is
        # untouched, so the review render still matches the committed baseline.
        # Deliberately do NOT regenerate either digest — the design digest now
        # diverges from this edit; the review digest still matches.
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A DIFFERENT default; the check-face cell text is untouched.\n",
        ), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: tweak p01 design default only"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "design face must independently block even when review is clean"
        assert "CODEX DIGEST STALE" in block
        assert "[design face]" in block
        assert "codex-learnings-digest.md" in block
        assert "[review face]" not in block, "review face is clean and must not be listed as stale"

    def test_returns_none_for_unrelated_commit(self, tmp_path):
        """(c) commit touching only non-codex files → None and --check NOT run."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Stage an unrelated file outside the codex digest-input set.
        (repo / "unrelated.py").write_text("x = 1\n")
        _git(["add", "unrelated.py"], cwd=repo)

        command = f'cd {repo} && git commit -m "feat: unrelated change"'
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_returns_none_when_script_missing(self, tmp_path):
        """(d) fail-open: codex entries staged but generator script absent → None."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Remove the generator script, then stage a codex entry edit.
        script = repo / "skills" / "second-opinion" / "scripts" / "build-digest.py"
        script.unlink()
        _git(["add", "skills/second-opinion/scripts/build-digest.py"], cwd=repo)

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "c01-single-gate-path-trust.md"
        entry.write_text(_ENTRY_C1.replace("repo-relative.", "repo-relative; always."), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/c01-single-gate-path-trust.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: edit c01"'
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_returns_none_for_push_command(self, tmp_path):
        """A push (not a commit) is out of scope → None even if codex paths involved."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")
        command = f'cd {repo} && git push origin feat/test'
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_fails_open_when_generator_crashes(self, tmp_path):
        """FIX 1: a REAL crashing generator (exit 1) → None (fail OPEN), never a block.

        Python exits 1 on an uncaught exception too. The gate must distinguish a
        genuine crash from a cleanly-determined stale digest (exit 3): a broken
        generator while editing the script must NOT block the commit.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Replace the copied generator with one that genuinely exits 1 (real
        # failing subprocess, not a mock) and STAGE it, so the materialized
        # index check (plain commit) invokes this crashing version. Also stage
        # an entry edit so the gate decides to run --check.
        script = repo / "skills" / "second-opinion" / "scripts" / "build-digest.py"
        script.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
        _git(["add", "skills/second-opinion/scripts/build-digest.py"], cwd=repo)

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, always.",
        ), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: edit p01"'
        # rc==1 (crash) must NOT block: fail open.
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_fires_when_only_generator_script_staged_and_digest_stale(self, tmp_path):
        """FIX 2: staging ONLY the generator script with a stale digest → gate FIRES.

        A change to build-digest.py (sort/extraction/format logic) can silently
        change the rendering, so it is itself a digest input that must trigger
        --check.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Commit an in-sync digest first.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        # Edit the generator so the rendering would change (append a trailing
        # marker line to every rendered digest) WITHOUT regenerating the digest,
        # then stage ONLY the script. The committed digest is now stale.
        script = repo / "skills" / "second-opinion" / "scripts" / "build-digest.py"
        src = script.read_text(encoding="utf-8")
        src = src.replace(
            'text = "\\n".join(clean_lines) + "\\n"',
            'text = "\\n".join(clean_lines) + "\\n<!-- v2 -->\\n"',
            1,
        )
        script.write_text(src, encoding="utf-8")
        _git(["add", "skills/second-opinion/scripts/build-digest.py"], cwd=repo)

        command = f'cd {repo} && git commit -m "feat: change digest format"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "Gate must FIRE when only the generator script is staged and the digest is stale"
        assert "CODEX DIGEST STALE" in block

    def test_commit_dash_am_bypass_is_fixed(self, tmp_path):
        """FIX A: `git commit -am` with a stale tracked entry (NOTHING staged) FIRES.

        `git commit -a/-am` commits tracked modifications not in the index, so
        `git diff --cached` is empty. The gate must consult the tracked-modified
        set so the stale-digest protection is not silently bypassed. Before this
        fix the gate returned None.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Commit an in-sync digest, then modify a tracked entry WITHOUT staging
        # it and WITHOUT regenerating the digest → digest is stale, index empty.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A DIFFERENT default the stale digest does not reflect.\n",
        ), encoding="utf-8")

        # Sanity: nothing is staged.
        assert _git(["diff", "--cached", "--name-only"], cwd=repo).stdout.strip() == ""

        command = f'cd {repo} && git commit -am "fix: tweak p01"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "git commit -am must FIRE the gate for a stale tracked entry"
        assert "CODEX DIGEST STALE" in block

    def test_commit_dash_am_in_sync_returns_none(self, tmp_path):
        """FIX A: `git commit -am` with the working tree in sync (BOTH digests) → None (allowed)."""
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Commit in-sync digests so the entry AND both digests are TRACKED
        # (a -a commit only captures tracked modifications; the digests must
        # be tracked to be part of the to-be-committed tree).
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digests"], cwd=repo)

        # Edit the tracked entry, regenerate BOTH digests so the WORKING TREE is
        # in sync, stage NOTHING (a -a commit captures tracked modifications).
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, consistently.",
        ), encoding="utf-8")
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)

        assert _git(["diff", "--cached", "--name-only"], cwd=repo).stdout.strip() == ""

        command = f'cd {repo} && git commit -am "fix: tweak p01 and regen"'
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_plain_commit_fires_on_staged_drift(self, tmp_path):
        """Plain commit with a staged entry but a STALE digest → FIRES.

        Stage an edited entry but NOT a regenerated digest, so the tracked
        working-tree digest is stale relative to the edited entry. The
        grammar-free working-tree check must FIRE.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Commit an in-sync digest first.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        # Stage an entry edit but NOT a regenerated digest → staged drift.
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A staged-but-unreflected default.\n",
        ), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)

        command = f'cd {repo} && git commit -m "fix: tweak p01"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "Plain commit must FIRE when the staged digest is stale vs the staged entry"
        assert "CODEX DIGEST STALE" in block

    def test_commit_all_excludes_untracked_draft_entry(self, tmp_path):
        """FIX 2: `-a` commit (tracked entry in sync) with an UNTRACKED draft → None.

        `git commit -a` commits tracked modifications but NOT untracked files.
        An untracked draft entry under codex-learnings.d must therefore be
        EXCLUDED from the materialized tree and never cause a false block. A
        working-tree-direct check would wrongly include the draft and could
        block; the materialized (ls-files) check excludes it.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Working tree is in sync: regenerate BOTH digests for the tracked entries.
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digests"], cwd=repo)

        # Edit a TRACKED entry and regenerate so the tracked set stays in sync;
        # stage nothing (a -a commit captures tracked modifications).
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, reliably.",
        ), encoding="utf-8")
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)

        # Drop an UNTRACKED draft entry whose Design default is NOT in the digest.
        draft = repo / "skills" / "second-opinion" / "codex-learnings.d" / "20260620-120000-ab12-draft.md"
        draft.write_text(
            "# C2\n\n"
            "| ID | Pattern | Check |\n"
            "|----|---------|------|\n"
            "| C2 | Draft | Draft check |\n\n"
            "**Design default:** An UNTRACKED draft default not yet in the digest.\n",
            encoding="utf-8",
        )
        # Sanity: the draft is untracked.
        status = _git(["status", "--porcelain", "--", str(draft)], cwd=repo).stdout
        assert status.startswith("??"), status

        command = f'cd {repo} && git commit -am "fix: tweak p01"'
        # The untracked draft is NOT part of the -a commit → no false block.
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_commit_all_fires_when_working_tree_edit_stales_digest(self, tmp_path):
        """FIX 2: `-a` commit of a tracked entry whose working-tree edit stales the digest → FIRES.

        A `-a` commit captures tracked working-tree modifications. Editing a
        tracked entry WITHOUT regenerating the digest makes the to-be-committed
        digest stale; the materialized working-tree check must FIRE.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # In-sync digest committed.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        # Edit a tracked entry in the working tree WITHOUT regenerating the digest
        # and stage NOTHING (a -a commit captures the tracked modification).
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A working-tree edit the stale digest does not reflect.\n",
        ), encoding="utf-8")
        assert _git(["diff", "--cached", "--name-only"], cwd=repo).stdout.strip() == ""

        command = f'cd {repo} && git commit -am "fix: tweak p01"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "-a commit must FIRE when a tracked working-tree edit stales the digest"
        assert "CODEX DIGEST STALE" in block

    def test_tracked_modified_unstaged_entry_fires(self, tmp_path):
        """Tracked entry modified UNSTAGED (no staging) with a stale digest → FIRES.

        This is the `git commit -a` case, now covered WITHOUT any flag parsing:
        the trigger set is the union of staged AND tracked-unstaged-modified
        files, and the check runs against the tracked working tree.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Commit an in-sync digest, then modify a tracked entry WITHOUT staging
        # it and WITHOUT regenerating the digest → digest stale, index empty.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A DIFFERENT default the stale digest does not reflect.\n",
        ), encoding="utf-8")

        # Sanity: nothing is staged — the modification is tracked-unstaged only.
        assert _git(["diff", "--cached", "--name-only"], cwd=repo).stdout.strip() == ""

        # A plain `git commit` here would normally be empty, but the gate keys off
        # the union set; the tracked-modified entry triggers the check.
        command = f'cd {repo} && git commit -m "fix: tweak p01"'
        block = mod.check_codex_digest_sync(command, str(repo))

        assert block is not None, "tracked-modified-unstaged stale entry must FIRE the gate"
        assert "CODEX DIGEST STALE" in block

    def test_untracked_draft_entry_excluded(self, tmp_path):
        """Tracked entry in sync + an UNTRACKED draft entry present → None.

        `git ls-files` lists tracked paths only, so an untracked draft under the
        codex dir is EXCLUDED from the materialized tree and must never cause a
        false block.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Working tree in sync: regenerate + commit BOTH digests for tracked entries.
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-review-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digests"], cwd=repo)

        # Edit a TRACKED entry and regenerate so the tracked set stays in sync.
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, reliably.",
        ), encoding="utf-8")
        _regenerate_digest(repo)
        _regenerate_review_digest(repo)

        # Drop an UNTRACKED draft entry whose Design default is NOT in the digest.
        draft = repo / "skills" / "second-opinion" / "codex-learnings.d" / "20260620-120000-ab12-draft.md"
        draft.write_text(
            "# C2\n\n"
            "| ID | Pattern | Check |\n"
            "|----|---------|------|\n"
            "| C2 | Draft | Draft check |\n\n"
            "**Design default:** An UNTRACKED draft default not yet in the digest.\n",
            encoding="utf-8",
        )
        status = _git(["status", "--porcelain", "--", str(draft)], cwd=repo).stdout
        assert status.startswith("??"), status

        command = f'cd {repo} && git commit -am "fix: tweak p01"'
        # The untracked draft is excluded (ls-files) → no false block.
        assert mod.check_codex_digest_sync(command, str(repo)) is None

    def test_conservative_false_block_on_partial_staging(self, tmp_path):
        """DOCUMENTED CONSERVATIVE CASE: stage an in-sync snapshot, then modify a
        tracked entry unstaged → FIRES.

        This is the intentional conservative FALSE-BLOCK described in
        check_codex_digest_sync's docstring. The STAGED index holds an in-sync
        entry+digest pair (a plain `git commit` would commit only that, cleanly),
        but a further tracked-unstaged edit dirties the working tree. Because the
        grammar-free gate checks the TRACKED WORKING TREE (not the index), it
        conservatively BLOCKS. This is the correct failure direction for a safety
        gate (false-block is recoverable; false-allow ships a stale digest) and
        must NOT be "fixed" by re-introducing command-grammar parsing.
        """
        mod = _load_hook_module()
        repo = _build_codex_repo(tmp_path / "repo")

        # Stage an in-sync entry+digest snapshot.
        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, staged version.",
        ), encoding="utf-8")
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)

        # Now make a FURTHER unstaged edit to the entry that the staged digest
        # does NOT reflect → working tree is dirty + stale.
        entry.write_text(_ENTRY_P1.replace(
            "before writing the plan.",
            "before writing the plan, UNSTAGED edit the staged digest does not reflect.",
        ), encoding="utf-8")

        command = f'cd {repo} && git commit -m "fix: tweak p01"'
        block = mod.check_codex_digest_sync(command, str(repo))

        # Intentional conservative false-block: the tracked working tree is stale.
        assert block is not None, (
            "documented conservative case: a tracked-unstaged edit that stales the "
            "digest must FIRE the grammar-free working-tree gate"
        )
        assert "CODEX DIGEST STALE" in block

    def test_main_gate_beats_docs_only_exemption(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """FIX 4: main() end-to-end — an entries-only commit with a stale digest is BLOCKED.

        Proves section-2.5 (the codex digest gate) preempts the section-3
        docs-only ``.md`` early-return: an edited entry is a ``.md`` file, so the
        docs-only exemption would otherwise skip all checks. Drives the hook's
        main() via the same run_hook/make_event harness the other main()-level
        tests use.
        """
        repo = _build_codex_repo(tmp_path / "repo")

        # In-sync digest committed, then an entry edited WITHOUT regenerating →
        # the committed digest is stale.
        _regenerate_digest(repo)
        _git(["add", "skills/second-opinion/codex-learnings-digest.md"], cwd=repo)
        _git(["commit", "-m", "chore: add digest"], cwd=repo)

        entry = repo / "skills" / "second-opinion" / "codex-learnings.d" / "p01-phantom-symbol.md"
        entry.write_text(_ENTRY_P1.replace(
            "**Design default:** Verify every symbol the plan names exists before writing the plan.\n",
            "**Design default:** A DIFFERENT default the stale digest does not reflect.\n",
        ), encoding="utf-8")
        _git(["add", "skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], cwd=repo)

        # Sanity: ONLY the entry .md is staged (so docs-only would otherwise exempt).
        staged = _git(["diff", "--cached", "--name-only"], cwd=repo).stdout.split()
        assert staged == ["skills/second-opinion/codex-learnings.d/p01-phantom-symbol.md"], staged

        old = os.getcwd()
        os.chdir(str(repo))
        try:
            result = run_hook(
                "git-safety-guard.py",
                make_event("Bash", command=f'cd {repo} && git commit -m "docs: tweak p01"'),
            )
        finally:
            os.chdir(old)

        # main() must BLOCK with the stale-digest reason, NOT fall through the
        # docs-only exemption.
        assert "CODEX DIGEST STALE" in result.stdout, (
            f"main() did not block on stale digest (docs-only exemption leaked?): {result.stdout!r}"
        )

    def test_commit_gate_sees_test_and_lint_tokens_past_char_100(self, run_hook, make_event, tmp_state_dir, tmp_path):
        outer = tmp_path / "outer"
        outer.mkdir()
        _git(["init", "-b", "feat/x", str(outer)], cwd=outer.parent)
        (outer / "Makefile").touch()
        _git(["add", "Makefile"], cwd=outer)
        _git(["commit", "-m", "chore: init"], cwd=outer)
        (outer / "mod.py").write_text("x = 1\n")
        _git(["add", "mod.py"], cwd=outer)
        long_cmd = ("cd " + str(outer) + " && echo " + ("y" * 110)
                    + " && cargo test --workspace && cargo clippy --workspace")
        assert "cargo test" not in long_cmd[:100] and "clippy" not in long_cmd[:100]
        old = os.getcwd()
        os.chdir(str(outer))
        try:
            run_hook("git-safety-guard.py",
                     make_event("Bash", command=long_cmd, tool_result={"exit_code": 0}))
            result = run_hook("git-safety-guard.py",
                              make_event("Bash", command=f'cd {outer} && git commit -m "feat: add mod"'))
            assert result.stdout.strip() == "", f"gate false-failed: {result.stdout!r}"
        finally:
            os.chdir(old)


# ---------------------------------------------------------------------------
# Compound commands: the hook has no opinion on the shape, only on the git op
# ---------------------------------------------------------------------------

# The only variables the hook subprocess gets in these tests. Everything else in
# the ambient env is left out, so no operator flag of any name can change the
# answer: what is asserted is what the hook does with nothing switched on.
_BARE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")


def _run_guard_in_bare_env(event: dict, cwd: Path) -> subprocess.CompletedProcess:
    """Run the real git-safety-guard on *event* from *cwd* with a minimal env."""
    env = {key: os.environ[key] for key in _BARE_ENV_KEYS if key in os.environ}
    return subprocess.run(
        [sys.executable, str(_HOOKS_DIR / "git-safety-guard.py")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=10,
        cwd=str(cwd),
        env=env,
    )


class TestCompoundWithoutDenyPath:
    """A compound is not blocked for being a compound; a gated git op inside one still is."""

    @pytest.mark.parametrize("command", [
        "ls; pwd",
        "echo a && echo b",
        "ls | wc -l",
        "for f in *; do echo x; done",
    ])
    def test_compound_without_git_op_is_silent(self, command, make_event, tmp_path):
        # Arrange
        event = make_event("Bash", command=command)
        # Act
        result = _run_guard_in_bare_env(event, tmp_path)
        # Assert
        assert result.returncode == 0, f"hook crashed on {command!r}: {result.stderr!r}"
        assert result.stdout == "", f"hook must say nothing about {command!r}: {result.stdout!r}"

    @pytest.mark.parametrize("command", [
        "echo x && git add .env",
        "echo x; git add .env",
        "echo x | git add .env",
    ])
    def test_secret_add_inside_compound_is_blocked(self, command, make_event, tmp_path):
        # Arrange
        event = make_event("Bash", command=command)
        # Act
        result = _run_guard_in_bare_env(event, tmp_path)
        # Assert
        parsed = json.loads(result.stdout)
        assert parsed["decision"] == "block"
        assert "secret" in parsed["reason"].lower()

    @pytest.mark.parametrize("template,reason", [
        ('cd {repo} && git add new_file.py && git commit -m "feat: add x"', "feature branch"),
        ('git add new_file.py; git commit -m "feat: add x"', "feature branch"),
        ('echo x | git commit -m "feat: add x"', "feature branch"),
        # A brace group hides which directory the commit runs in, so the branch
        # gate refuses it outright instead of guessing.
        ('{{ git commit -m "feat: add x"; }}', "ambiguous working directory"),
    ])
    def test_commit_inside_compound_on_main_is_blocked(
        self, template, reason, make_event, tmp_path
    ):
        # Arrange
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        (repo / "new_file.py").write_text("x = 1\n")
        event = make_event("Bash", command=template.format(repo=repo))
        # Act
        result = _run_guard_in_bare_env(event, repo)
        # Assert
        parsed = json.loads(result.stdout)
        assert parsed["decision"] == "block"
        assert reason in parsed["reason"].lower()

    def test_safe_add_inside_compound_on_feature_branch_is_silent(self, make_event, tmp_path):
        # Arrange
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature-x")
        (repo / "safe.py").write_text("x = 1\n")
        event = make_event("Bash", command=f"cd {repo} && git add safe.py && echo done")
        # Act
        result = _run_guard_in_bare_env(event, repo)
        # Assert
        assert result.returncode == 0, f"hook crashed: {result.stderr!r}"
        assert result.stdout == "", f"a safe add must not be blocked: {result.stdout!r}"

    @pytest.mark.parametrize("command", ["$(", "`", ";;;", "&& ||", "echo a && ", "()", "><"])
    def test_malformed_compound_does_not_crash_the_hook(self, command, make_event, tmp_path):
        # Arrange
        event = make_event("Bash", command=command)
        # Act
        result = _run_guard_in_bare_env(event, tmp_path)
        # Assert
        assert result.returncode == 0, f"crashed on {command!r}: {result.stderr!r}"
        assert "HOOK CRASH" not in result.stdout


@contextlib.contextmanager
def _env_override(key: str, value: str | None):
    """Temporarily set (value given) or unset (value None) an env var; restore after.

    Direct os.environ save/restore — mirrors conftest.py's tmp_state_dir fixture
    idiom. subprocess.run inherits the current process env when no explicit
    `env=` kwarg is passed, so this also covers run_hook subprocess calls made
    inside the `with` block.
    """
    old = os.environ.get(key)
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old


class TestNvmBootstrapGuard:
    """nvm bootstrap is blocked (sourcing nvm dead-ends/prompts); node/npm/npx pass."""

    @pytest.mark.parametrize("command", [
        "source ~/.nvm/nvm.sh && nvm use 20",
        ". ~/.nvm/nvm.sh",
        "nvm use 20.19.6",
        "nvm install 20 && node -v",
        "export FOO=1; nvm use",
        "nvm",
    ])
    def test_blocks_nvm_bootstrap(self, command, run_hook, make_event):
        # Arrange
        event = make_event("Bash", command=command)
        # Act
        result = run_hook("git-safety-guard.py", event)
        # Assert
        assert result.parsed is not None
        assert result.parsed["decision"] == "block"
        assert "nvm" in result.parsed["reason"].lower()

    @pytest.mark.parametrize("command", [
        "node --version",
        "npm install",
        "npx tsc",
        "ls ~/.nvm",
        "cat ~/.nvm/nvm.sh",
        "which nvm",
        "echo nvm is great",
    ])
    def test_allows_non_bootstrap_node_commands(self, command, run_hook, make_event):
        # Arrange
        event = make_event("Bash", command=command)
        # Act
        result = run_hook("git-safety-guard.py", event)
        # Assert: hook must not crash AND must produce no block output.
        # returncode == 0 is load-bearing: a crashed hook also produces empty stdout
        # (the crash exits non-zero), so checking only stdout.strip() == "" is vacuous.
        assert result.returncode == 0, f"hook crashed on {command!r}: stderr={result.stderr!r}"
        assert result.stdout.strip() == ""


# ---------------------------------------------------------------------------
# TRK-136: git global options between `git` and its subcommand
# ---------------------------------------------------------------------------


class TestGitGlobalOptionsReachGates:
    """A global option between `git` and its subcommand must not hide the subcommand.

    The guard used to detect subcommands with `re.search(r'\\bgit\\s+commit\\b')`.
    Every git global option — `-C <dir>`, `-c k=v`, `--no-pager`, `--git-dir=` —
    sits between `git` and the subcommand and defeats that pattern, so
    `git -C /repo commit -m x` on main walked straight past the branch guard.
    The call sites now ask _lib.git.has_git_subcommand / git_invocations, which
    parse the option grammar instead of matching adjacency.
    """

    def _assert_branch_block(self, run_hook, make_event, repo: Path, command: str):
        """Run *command* with cwd inside *repo* and assert the branch guard fired."""
        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        finally:
            os.chdir(old_cwd)
        assert result.parsed is not None, (
            f"Expected BLOCK for {command!r} on main, got silent allow. "
            f"stdout={result.stdout!r} stderr={result.stderr!r}"
        )
        assert result.parsed["decision"] == "block"
        assert "feature branch" in result.parsed["reason"].lower(), (
            f"Blocked, but not by the branch guard: {result.parsed['reason']!r}"
        )
        return result

    def _assert_no_branch_block(self, run_hook, make_event, repo: Path, command: str):
        """Run *command* with cwd inside *repo* and assert the branch guard did NOT fire.

        Other gates (verification checklist) may legitimately fire; only a
        branch-guard block is a failure here.
        """
        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        finally:
            os.chdir(old_cwd)
        if result.parsed is not None and result.parsed.get("decision") == "block":
            assert "feature branch" not in result.parsed["reason"].lower(), (
                f"Branch guard wrongly fired on {command!r}: {result.parsed['reason']!r}"
            )
        return result

    # --- Gate sites: the option forms must now reach the branch check ---

    def test_dash_c_commit_blocked_on_main(self, run_hook, make_event, tmp_path):
        """`git -C <abs> commit` on main -> BLOCKED (the -C form now reaches the gate)."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_branch_block(
            run_hook, make_event, repo, f'git -C {repo} commit -m "feat: x"'
        )

    def test_bare_commit_still_blocked_on_main(self, run_hook, make_event, tmp_path):
        """Regression: plain `git commit` on main -> still BLOCKED, unchanged by TRK-136."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_branch_block(run_hook, make_event, repo, 'git commit -m "feat: x"')

    def test_dash_lowercase_c_config_commit_blocked_on_main(self, run_hook, make_event, tmp_path):
        """`git -c k=v commit` on main -> BLOCKED (per-command config option)."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_branch_block(
            run_hook, make_event, repo, 'git -c user.name=x commit -m "feat: y"'
        )

    def test_no_pager_commit_blocked_on_main(self, run_hook, make_event, tmp_path):
        """`git --no-pager commit` on main -> BLOCKED (valueless global flag)."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_branch_block(
            run_hook, make_event, repo, 'git --no-pager commit -m "feat: y"'
        )

    # --- The --git-dir coincidence pair ---

    def test_git_dir_commit_blocked_on_main(self, run_hook, make_event, tmp_path):
        """`git --git-dir=<abs>/.git commit` on main -> BLOCKED (treated as a commit).

        Pairs with test_git_dir_status_not_treated_as_commit. Note this case is
        NOT by itself proof of option parsing: the old regex also matched it, by
        coincidence, on the `.git commit` substring. The discriminating case is
        test_subcommand_named_only_inside_an_argument_is_not_a_commit.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_branch_block(
            run_hook, make_event, repo, f'git --git-dir={repo}/.git commit -m "feat: x"'
        )

    def test_git_dir_status_not_treated_as_commit(self, run_hook, make_event, tmp_path):
        """`git --git-dir=<abs>/.git status` on main -> NOT gated as a commit."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        result = self._assert_no_branch_block(
            run_hook, make_event, repo, f'git --git-dir={repo}/.git status'
        )
        assert result.returncode == 0, f"hook crashed: stderr={result.stderr!r}"

    def test_subcommand_named_only_inside_an_argument_is_not_a_commit(
        self, run_hook, make_event, tmp_path
    ):
        """`git log --grep="git commit"` on main -> NOT gated as a commit.

        This is the case that separates option parsing from substring matching in
        the direction that matters for over-blocking: the words "git commit"
        appear in the command, but only inside an ARGUMENT to `log`. The old
        regex saw them and fired the branch guard on a read-only command.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        result = self._assert_no_branch_block(
            run_hook, make_event, repo, 'git log --oneline --grep="git commit"'
        )
        assert result.returncode == 0, f"hook crashed: stderr={result.stderr!r}"

    # --- Exemption site: delete-only push must survive the -C form ---

    def test_dash_c_delete_flag_push_not_branch_blocked(self, run_hook, make_event, tmp_path):
        """`git -C <abs> push --delete origin foo` on main -> delete-only exemption applies.

        Once the -C form reaches the branch gate, is_delete_only_push must also
        see it, or the carve-out silently disappears for -C-style pushes.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_no_branch_block(
            run_hook, make_event, repo, f'git -C {repo} push --delete origin foo'
        )

    def test_dash_c_colon_refspec_push_not_branch_blocked(self, run_hook, make_event, tmp_path):
        """`git -C <abs> push origin :foo` on main -> colon-form delete exemption applies."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_no_branch_block(
            run_hook, make_event, repo, f'git -C {repo} push origin :foo'
        )

    def test_dash_c_normal_push_still_branch_blocked(self, run_hook, make_event, tmp_path):
        """`git -C <abs> push origin main` on main -> BLOCKED.

        The mirror of the two exemption tests: widening is_delete_only_push must
        not turn every -C push into an exempt one.
        """
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        self._assert_branch_block(
            run_hook, make_event, repo, f'git -C {repo} push origin main'
        )

    # --- Over-blocking guard: read-only -C commands stay allowed (TRK-048) ---

    @pytest.mark.parametrize("subcommand", ["log --oneline", "status", "diff"])
    def test_dash_c_read_only_commands_allowed(
        self, subcommand, run_hook, make_event, tmp_path
    ):
        """`git -C <abs> log|status|diff` -> silent allow, even on main."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        command = f'git -C {repo} {subcommand}'
        old_cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        finally:
            os.chdir(old_cwd)
        assert result.returncode == 0, f"hook crashed on {command!r}: stderr={result.stderr!r}"
        assert result.stdout.strip() == "", (
            f"Read-only command wrongly produced output: {result.stdout!r}"
        )


class TestBranchCheckAmbiguousCwd:
    """Gate A fail-safe blocks a commit/push/merge whose target dir is ambiguous (TRK-137).

    A compound that changes directory more than once (or via pushd/env --chdir/a
    non-leading or relative cd) hides which repo/branch the commit lands in, so
    the branch guard cannot confirm the branch. It blocks and steers to the
    single `git -C <abs>` form. Clean single-`cd`/absolute-`-C` forms still
    resolve and gate on the actual branch.
    """

    @pytest.mark.parametrize("command", [
        "cd /A && cd /B && git commit -m x",   # >1 dir-change op
        "pushd /B && git commit -m x",         # pushd, not cd
        "env --chdir=/B git commit -m x",      # wrapper carrying --chdir
        "foo && cd /B && git commit -m x",     # non-leading cd
        "cd relative && git commit -m x",      # single relative cd
    ])
    def test_ambiguous_cwd_commit_blocked(self, command, run_hook, make_event):
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        assert result.parsed is not None, (
            f"Expected BLOCK for ambiguous cwd, got silent allow: {result.stderr!r}"
        )
        assert result.parsed["decision"] == "block"
        assert "ambiguous working directory" in result.parsed["reason"].lower()

    def test_clean_absolute_c_on_main_still_blocks_branch(
        self, run_hook, make_event, tmp_path
    ):
        """`git -C <mainrepo> commit` resolves cleanly → branch guard fires."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        command = f'git -C {repo} commit -m "feat: x"'
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        assert result.parsed is not None, (
            f"Expected feature-branch BLOCK, got: {result.stdout!r}"
        )
        assert result.parsed["decision"] == "block"
        assert "feature branch" in result.parsed["reason"].lower()

    def test_clean_absolute_c_on_feature_not_branch_blocked(
        self, run_hook, make_event, tmp_path
    ):
        """`git -C <featrepo> commit` resolves cleanly → no ambiguous/branch block."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature/x")
        command = f'git -C {repo} commit -m "feat: x"'
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        if result.parsed is not None and result.parsed.get("decision") == "block":
            reason = result.parsed["reason"].lower()
            assert "ambiguous working directory" not in reason, (
                f"Clean -C form wrongly blocked as ambiguous: {reason!r}"
            )
            assert "feature branch" not in reason, (
                f"Branch guard wrongly fired on a feature branch: {reason!r}"
            )

    def test_single_leading_cd_on_main_still_blocks_branch(
        self, run_hook, make_event, tmp_path
    ):
        """`cd <mainrepo> && git commit` (one leading absolute cd) → branch guard fires."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="main")
        command = f'cd {repo} && git commit -m "feat: x"'
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        assert result.parsed is not None, (
            f"Expected feature-branch BLOCK, got: {result.stdout!r}"
        )
        assert result.parsed["decision"] == "block"
        assert "feature branch" in result.parsed["reason"].lower()


class TestHeadAnchoredMentionsAllowed:
    """Textual mentions of a git command must not trip any gate (TRK-048 / TRK-139)."""

    @pytest.mark.parametrize("command", [
        "echo git commit -m x",
        "grep git commit file",
        "ls # git commit here",
        "printf git push",
        'track add "note: git commit -m foo"',
    ])
    def test_mention_is_silently_allowed(self, command, run_hook, make_event):
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        # A mention must not produce a git-safety block.
        if result.parsed is not None and result.parsed.get("decision") == "block":
            reason = result.parsed["reason"].lower()
            assert "feature branch" not in reason
            assert "ambiguous working directory" not in reason
            assert "verification" not in reason



class TestMakeCheckSatisfiesChecklist:
    """Defect 1 (TRK-176): `make check` IS recorded as a verification,
    but the checklist's has_tests/has_lint regexes never matched the literal
    string 'make check' (it contains neither 'test' nor a lint token), so a repo
    whose canonical verification is `make check` was falsely blocked. The fix adds
    `make` as a SUBSTRING token (like the existing pytest/ruff tokens) and excludes
    commit/push from being recorded, so a commit's own message cannot self-satisfy
    its checklist."""

    def test_make_check_satisfies_checklist(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """(a) A genuine recorded `make check` run satisfies BOTH has_tests and
        has_lint -> the commit is silently ALLOWED."""
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        now = time.time()
        state_file.write_text(json.dumps({
            "verifications": [
                {"command": "make check", "time": now, "exit_code": None},
            ],
            "last_updated": now,
        }))
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.returncode == 0, f"hook must exit 0; stderr={result.stderr!r}"
            assert result.stdout.strip() == "", (
                "make check should satisfy BOTH has_tests and has_lint -> silent allow; "
                f"got: {result.stdout!r}"
            )
        finally:
            os.chdir(old_cwd)

    def test_commit_message_make_check_does_not_self_satisfy(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """(d) SCOPE-REGRESSION GUARD (GREEN before AND after the fix, like (c)):
        the commit command's OWN message contains 'make check'. PRE-fix it blocks
        because `make check` is not recognized by the checklist at all; POST-fix it
        blocks because commit/push are excluded from being recorded as
        verifications (is_commit_or_push at BOTH recording gates). Because the two
        Defect-1 changes land as ONE atomic edit, the live hook never passes
        through a state where `make` is recognized but commit/push is not yet
        excluded -- so this commit is NEVER able to self-satisfy its own checklist.
        Exempt from the RED-first rule, exactly like the precedent at ~957-962."""
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        if state_file.exists():
            state_file.unlink()
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            event = make_event("Bash", command='git commit -m "fix: recognize make check"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, f"expected block JSON, got: {result.stdout!r}"
            assert result.parsed["decision"] == "block"
            assert "NOT run" in result.parsed["reason"] or "MUST run" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_make_test_alone_still_blocks_on_missing_lint(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """`make test` satisfies has_tests but NOT has_lint -> commit still BLOCKS
        on missing lint. Pins the asymmetric make-token behavior so a regex
        regression that collapsed (?:check|test) or widened make\\s+test to satisfy
        lint would be caught."""
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        now = time.time()
        state_file.write_text(json.dumps({
            "verifications": [{"command": "make test", "time": now, "exit_code": None}],
            "last_updated": now,
        }))
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, f"expected block JSON, got: {result.stdout!r}"
            assert result.parsed["decision"] == "block"
            # blocks specifically on lint (tests are satisfied by `make test`)
            assert "lint" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)

    def test_make_lint_alone_still_blocks_on_missing_tests(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """`make lint` satisfies has_lint but NOT has_tests -> commit still BLOCKS
        on missing tests."""
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        now = time.time()
        state_file.write_text(json.dumps({
            "verifications": [{"command": "make lint", "time": now, "exit_code": None}],
            "last_updated": now,
        }))
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, f"expected block JSON, got: {result.stdout!r}"
            assert result.parsed["decision"] == "block"
            assert "test" in result.parsed["reason"].lower()
        finally:
            os.chdir(old_cwd)


class TestRecencyWindowNotEvictedByChurn:
    """Defect 2 (TRK-176): the blunt [-20:] count cap at both write sites evicted
    a still-in-window verification under churn. When >20 verification commands ran
    inside the 30-min window (e.g. a concurrent implementer running repeated
    ruff+pytest cycles), the genuine pytest pass was dropped while later ruff
    entries stayed -> has_tests flipped False -> false 'tests not run' block. The
    30-min recency window must be the real bound; under realistic churn no
    in-window entry is evicted."""

    def test_in_window_pytest_survives_churn(self, run_hook, make_event, tmp_state_dir, tmp_path):
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            # 1) record a real pytest pass through the hook's OWN write path
            #    (seeding state directly would not exercise the write-time cap).
            run_hook("git-safety-guard.py", make_event("Bash", command="pytest tests/"))
            # 2) 25 DISTINCT lint runs -- distinct so the 5s already_tracked dedup
            #    does not collapse them; identical commands would record only once.
            for i in range(25):
                run_hook("git-safety-guard.py",
                         make_event("Bash", command=f"ruff check mod{i}.py"))
            # 3) commit: pytest is now >20 entries back. Old [-20:] cap evicted it
            #    (only ruff remains -> has_tests False -> BLOCK). Window prune keeps
            #    all 26 in-window entries -> pytest survives -> ALLOW.
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.returncode == 0, f"hook must exit 0; stderr={result.stderr!r}"
            assert result.stdout.strip() == "", (
                "in-window pytest pass must survive >20-entry churn -> silent allow; "
                f"got block: {result.stdout!r}"
            )
        finally:
            os.chdir(old_cwd)

    def test_zero_verifications_still_blocks(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """(c) Negative control (guard purpose intact): a commit with ZERO recent
        verifications is STILL BLOCKED after the pruning change. This is a
        SCOPE-REGRESSION GUARD -- GREEN before AND after the fix (the pre-fix hook
        already blocks a no-verification commit), so it is exempt from the RED-first
        rule, exactly like the precedent at lines ~957-962 in this file."""
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        if state_file.exists():
            state_file.unlink()
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            event = make_event("Bash", command='git commit -m "feat: untested change"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, f"expected block JSON, got: {result.stdout!r}"
            assert result.parsed["decision"] == "block"
            assert "NOT run" in result.parsed["reason"] or "MUST run" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)

    def test_out_of_window_verification_does_not_satisfy_checklist(self, run_hook, make_event, tmp_state_dir, tmp_path):
        """A verification older than RECENCY_WINDOW_SECONDS (30 min) must NOT
        satisfy the checklist. Seeds a `make check` at now-1801 (just outside the
        window) as the ONLY entry -> commit still BLOCKS. Pins the age boundary /
        the < RECENCY_WINDOW_SECONDS comparator against a constant or comparator
        mutation."""
        session_hash = hashlib.sha256(tmp_state_dir.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        now = time.time()
        state_file.write_text(json.dumps({
            "verifications": [{"command": "make check", "time": now - 1801, "exit_code": None}],
            "last_updated": now,
        }))
        _init_feature_repo(tmp_path)
        old_cwd = os.getcwd()
        os.chdir(tmp_path)
        try:
            event = make_event("Bash", command='git commit -m "feat: add feature"')
            result = run_hook("git-safety-guard.py", event)
            assert result.parsed is not None, f"expected block JSON, got: {result.stdout!r}"
            assert result.parsed["decision"] == "block"
            assert "NOT run" in result.parsed["reason"] or "MUST run" in result.parsed["reason"]
        finally:
            os.chdir(old_cwd)


# ---------------------------------------------------------------------------
# Plan Task 15: pull/rebase on main, a checkout chained in front of a gated
# operation, and a push whose destination is main
# ---------------------------------------------------------------------------

_ON_MAIN_RULE = "Create a feature branch first"
_AMBIGUOUS_DIR_RULE = "Ambiguous working directory"
_PULL_ON_MAIN_RULE = "`git pull` on main is blocked"
_REBASE_ON_MAIN_RULE = "`git rebase` on main is blocked"
_CHAINED_CHECKOUT_RULE = "This command switches to main (or to a branch the guard cannot read)"
_PUSH_TO_MAIN_RULE = "Direct push to main/master is not allowed from any branch. Open a PR."
_PUSH_UNREADABLE_RULE = (
    "Cannot confirm this push does not target main/master. Name the remote and "
    "branch literally, for example `git push -u origin HEAD`."
)
_BRANCH_AND_PUSH_RULES = (
    _ON_MAIN_RULE, _AMBIGUOUS_DIR_RULE, _PULL_ON_MAIN_RULE, _REBASE_ON_MAIN_RULE,
    _CHAINED_CHECKOUT_RULE, _PUSH_TO_MAIN_RULE, _PUSH_UNREADABLE_RULE,
)


def _make_clone_with_origin(root: Path) -> Path:
    """Build a bare `origin.git` and a clone on `main` with `main` pushed; return the clone.

    The clone has no build markers, so the verification checklist does not
    apply and any block the guard prints comes from a staging, branch or push rule.
    """
    root.mkdir(parents=True, exist_ok=True)
    origin = root / "origin.git"
    _git(["init", "--bare", "-b", "main", str(origin)], cwd=root)
    clone = root / "clone"
    clone.mkdir()
    _make_repo_on_branch(clone, branch="main")
    _git(["remote", "add", "origin", str(origin)], cwd=clone)
    _git(["push", "-u", "origin", "main"], cwd=clone)
    return clone


def _start_branch(clone: Path, branch: str, upstream: str | None = None) -> None:
    """Create and check out *branch* in *clone*.

    *upstream* is None (no upstream), "own" (pushed, tracking `origin/<branch>`)
    or "main" (tracking `origin/main`).
    """
    _git(["checkout", "-b", branch], cwd=clone)
    if upstream == "own":
        _git(["push", "-u", "origin", branch], cwd=clone)
    elif upstream == "main":
        _git(["branch", "--set-upstream-to=origin/main"], cwd=clone)


@pytest.fixture(scope="module")
def clone_on_main(tmp_path_factory):
    """A clone sitting on `main`, which tracks `origin/main`. Never modified by a test."""
    return _make_clone_with_origin(tmp_path_factory.mktemp("on-main"))


@pytest.fixture(scope="module")
def clone_on_feature(tmp_path_factory):
    """A clone sitting on `feature`, which tracks `origin/feature`. Never modified by a test."""
    clone = _make_clone_with_origin(tmp_path_factory.mktemp("on-feature"))
    _start_branch(clone, "feature", upstream="own")
    return clone


@pytest.fixture
def fresh_clone(tmp_path):
    """A clone on `main` of its own, for a test that changes branches or config."""
    return _make_clone_with_origin(tmp_path / "fresh")


class TestPullOnMain:
    @pytest.mark.parametrize("command", ["git pull", "git pull --rebase", "git pull origin main"])
    def test_plain_pull_on_main_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_PULL_ON_MAIN_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git pull --ff-only origin main",
        "git pull --ff-only",
        "git fetch origin main:main",
    ])
    def test_fast_forward_update_on_main_is_silent(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", ["git pull", "git pull --rebase", "git fetch origin main:main"])
    def test_pull_on_a_feature_branch_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    def test_ff_only_followed_by_rebase_flag_is_not_a_fast_forward(self, make_event, clone_on_main):
        # Act
        reason = _guard_reason("git pull --ff-only --rebase", clone_on_main, make_event)
        # Assert
        assert reason.startswith(_PULL_ON_MAIN_RULE), reason


class TestRebaseOnMain:
    @pytest.mark.parametrize("command", [
        "git rebase origin/main",
        "git rebase -i HEAD~2",
        "git status && git rebase feature",
        "git rebase --continue",
    ])
    def test_rebase_on_main_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_REBASE_ON_MAIN_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git rebase main",
        "git rebase origin/main",
        # The word is inside the commit message: this is a commit, not a rebase.
        'git commit -m "docs: explain rebase"',
    ])
    def test_rebase_on_a_feature_branch_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestCheckoutChainedInFrontOfAGatedOperation:
    """The branch is read before the command runs, so a checkout inside it must be counted."""

    @pytest.mark.parametrize("command", [
        "git checkout main && git merge feature",
        'git switch main && git commit -m "fix: x"',
        "git checkout main && git rebase feature",
        "git checkout main && git pull",
        "git checkout -B main origin/main && git push",
        "git checkout main\ngit merge feature",
        "git switch -C main origin/main && git push origin feature",
        "git checkout master && git merge feature",
        # `git checkout main --` is still a switch: nothing follows the `--`.
        "git checkout main -- && git merge feature",
        "git checkout --track origin/main && git merge feature",
        # An unreadable target may be main.
        "git checkout - && git merge feature",
        'git checkout "$BASE" && git pull',
        "git checkout @{-1} && git merge feature",
        "git checkout `cat base.txt` && git merge feature",
    ])
    def test_switch_to_main_then_gated_operation_is_blocked(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_CHAINED_CHECKOUT_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git checkout main",
        "git switch main",
        "git checkout main && git pull --ff-only",
        "git fetch origin main:main && git checkout main && git branch -d feature",
        # A new branch started from main: the target is feature2.
        'git checkout -b feature2 main && git commit -m "fix: x"',
        'git switch -c feature2 main && git commit -m "fix: x"',
        # A file restore, not a switch.
        'git checkout main -- README.md && git commit -m "fix: x" README.md',
        "git checkout --detach main",
        'git checkout feature && git commit -m "fix: x"',
        # An unreadable target with nothing gated after it.
        'git checkout "$BASE"',
        "git checkout -",
        'git checkout "$BASE" && git pull --ff-only',
        # skills/release/SKILL.md:132-134, exactly as written.
        'git fetch origin "$BASE":"$BASE"   # fast-forward LOCAL base to the merged origin/base via a FETCH\n'
        'git checkout "$BASE"\n'
        'git branch -d "$FEATURE"           # only if the local feature branch still exists',
        # skills/release/pointer-amend-recipe.md step 2.
        "git -C skills/coding-team checkout main\ngit -C skills/coding-team pull --ff-only",
    ])
    def test_switch_without_a_gated_operation_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestPushWithAnExplicitRefspec:
    @pytest.mark.parametrize("command", [
        "git push origin HEAD:main",
        "git push origin feature:refs/heads/main",
        "git push origin HEAD:heads/main",
        "git push origin +main",
        "git push origin main",
        "git push origin :main",
        "git push origin --delete main",
        "git push origin -d main",
        "git push -d origin main",
        "git push origin feature main",
        "git push --mirror",
        "git push --all",
        "git push --branches origin",
        "git push -o ci.skip origin HEAD:main",
        "git push --force-with-lease=main origin main",
        "git push origin HEAD:master",
        "git push -fd origin main",
        "git push origin :main 2>&1",
        "git push -- origin HEAD:main",
        "(git push origin HEAD:main)",
        "git push origin feature\ngit push origin HEAD:main",
    ])
    def test_push_to_main_from_a_feature_branch_is_blocked(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git push origin feature",
        "git push -u origin HEAD",
        "git push origin --delete old-feature",
        "git push origin -d old-feature",
        "git push origin :old-feature",
        "git push origin :old-feature 2>&1",
        "git push --force-with-lease origin feature",
        "git push --force-with-lease=feature origin feature",
        "git push origin v1.2.3",
        "git push -o ci.skip origin feature",
        "git push origin feature:refs/heads/feature",
        "git push origin HEAD:refs/tags/v1",
        # A name that merely starts with "main".
        "git push origin maintenance",
        "git push origin main-fix:main-fix",
    ])
    def test_push_elsewhere_from_a_feature_branch_is_silent(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    def test_delete_of_another_branch_while_on_main_is_silent(self, make_event, clone_on_main):
        # Act
        reason = _guard_reason("git push origin :old-feature 2>&1", clone_on_main, make_event)
        # Assert
        assert reason == "", reason

    def test_delete_only_push_does_not_exempt_a_commit_chained_after_it(
        self, make_event, clone_on_main
    ):
        # Arrange
        command = 'git push origin -d old-feature && git commit -m "fix: x"'
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_ON_MAIN_RULE), reason

    def test_delete_only_push_does_not_exempt_a_second_push(self, make_event, clone_on_main):
        # Arrange
        command = "git push origin -d old-feature && git push origin feature"
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_ON_MAIN_RULE), reason


class TestPushWithNoRefspec:
    @pytest.mark.parametrize("command", ["git push", "git push origin", "git push -u"])
    def test_branch_tracking_origin_main_is_blocked(self, command, make_event, fresh_clone):
        # Arrange
        _start_branch(fresh_clone, "feature-a", upstream="main")
        # Act
        reason = _guard_reason(command, fresh_clone, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), f"{command!r}: {reason!r}"

    def test_branch_tracking_origin_main_with_push_default_upstream_is_blocked(
        self, make_event, fresh_clone
    ):
        # Arrange
        _start_branch(fresh_clone, "feature-a", upstream="main")
        _git(["config", "push.default", "upstream"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason

    def test_branch_tracking_origin_main_named_with_dash_c_is_blocked(
        self, make_event, fresh_clone, tmp_path
    ):
        """The lookup runs in the repository the command names, not where the hook starts."""
        # Arrange
        _start_branch(fresh_clone, "feature-a", upstream="main")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        _make_repo_on_branch(elsewhere, branch="feat/elsewhere")
        # Act
        reason = _guard_reason(f"git -C {fresh_clone} push", elsewhere, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason

    @pytest.mark.parametrize("command", ["git push", "git push origin"])
    def test_branch_tracking_its_own_remote_branch_is_silent(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    def test_branch_with_no_upstream_is_silent(self, make_event, fresh_clone):
        # Arrange
        _start_branch(fresh_clone, "feature-b")
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason == "", reason

    def test_push_default_matching_is_blocked_as_unreadable(self, make_event, fresh_clone):
        # Arrange
        _start_branch(fresh_clone, "feature-c", upstream="own")
        _git(["config", "push.default", "matching"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason.startswith(_PUSH_UNREADABLE_RULE), reason
        assert "push.default=matching" in reason

    def test_configured_remote_push_refspec_is_blocked_as_unreadable(self, make_event, fresh_clone):
        # Arrange
        _start_branch(fresh_clone, "feature-c", upstream="own")
        _git(["config", "remote.origin.push", "refs/heads/*:refs/heads/*"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason.startswith(_PUSH_UNREADABLE_RULE), reason
        assert "remote.origin.push" in reason

    def test_explicit_refspec_is_not_affected_by_push_default_matching(self, make_event, fresh_clone):
        # Arrange
        _start_branch(fresh_clone, "feature-c", upstream="own")
        _git(["config", "push.default", "matching"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push origin feature-c", fresh_clone, make_event)
        # Assert
        assert reason == "", reason


class TestPushTheGuardCannotRead:
    @pytest.mark.parametrize("command", [
        "git push origin HEAD:refs/for/main",
        "git push origin 'refs/heads/*:refs/heads/*'",
        'git push origin "$BRANCH"',
        "git push origin $(git branch --show-current)",
        'git push origin "feature',
        "git push origin --delete=main",
        "git push --repo=origin feature",
        "git push --repo origin feature",
        "git push origin feature:",
        'git push "$REMOTE" feature',
        "git push origin `git branch --show-current`",
        "git push origin --mirror=fetch",
    ])
    def test_unreadable_push_is_blocked(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_UNREADABLE_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        # A literal dollar in single quotes is a name, not an expansion.
        "git push origin 'fix-$5-bug'",
        "git push --signed=if-asked --recurse-submodules=check origin feature",
        "git push --recurse-submodules check --receive-pack git-receive-pack origin feature",
    ])
    def test_readable_push_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestMultiLineBlocksWithAPush:
    """A second line after `git push` is a separate command, never a refspec."""

    @pytest.mark.parametrize("command", [
        # phases/ci-fix-protocol.md:70-73
        'git push\ngh pr checks "$PR_NUM" --watch --fail-fast',
        # skills/release/SKILL.md:101-104, with a backtick and `*` in the body
        'git push -u origin HEAD\ngh pr create --title "t" --body "uses `code` and *bold*"',
    ])
    def test_skill_block_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestGlobalTargetTheGuardCannotRead:
    """`git -C "$(pwd)" commit`: the branch gate cannot tell which repository that is."""

    @pytest.mark.parametrize("command", [
        'git -C "$(pwd)" commit -m "fix: x"',
        'git -C "${PWD}" merge feature',
        'git -C "$PWD" rebase feature',
        'git -C "$PWD" pull',
        'git --git-dir "$PWD/.git" commit -m "fix: x"',
        'git --work-tree="$PWD" commit -m "fix: x"',
        'git -C "`pwd`" merge feature',
        # The readable commit is judged through the same first target.
        'git -C "$PWD" status && git commit -m "fix: x"',
    ])
    def test_gated_operation_with_a_live_target_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_AMBIGUOUS_DIR_RULE), f"{command!r}: {reason!r}"

    def test_push_with_a_live_target_is_blocked(self, make_event, clone_on_main):
        # Act
        reason = _guard_reason('git -C "$PWD" push origin feature', clone_on_main, make_event)
        # Assert
        assert reason.startswith(_AMBIGUOUS_DIR_RULE), reason

    def test_gated_operation_with_a_live_target_is_blocked_on_a_feature_branch_too(
        self, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason('git -C "$PWD" commit -m "fix: x"', clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_AMBIGUOUS_DIR_RULE), reason

    @pytest.mark.parametrize("command", [
        'git -C "$(pwd)" status',
        'git -C "$PWD" log --oneline -3',
        'git -C "${PWD}" diff',
        'git -C "$PWD" add README.md',
        'git -C "$PWD" pull --ff-only',
        # A literal dollar in single quotes is a directory name like any other.
        "git -C '$PWD' status",
    ])
    def test_read_only_command_with_a_live_target_is_silent(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        '(git commit -m "feat: x")',
        "(git merge feature)",
        "out=$(git push origin main)",
        "(git rebase feature)",
        "(git pull)",
    ])
    def test_grouped_gated_operation_on_main_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert [rule for rule in _BRANCH_AND_PUSH_RULES if rule in reason], (
            f"{command!r} was not blocked by a branch or push rule: {reason!r}"
        )


class TestAllowedFlowsStayAllowed:
    @pytest.mark.parametrize("command", [
        "git checkout main",
        "git branch -d old-feature",
        "git branch -D old-feature",
        "git push",
        "git push -u origin HEAD",
        "git push origin -d old-feature",
        "git fetch origin main:main",
        "git status",
        "git log --oneline -5",
        "git stash",
        "git merge main",
        "git merge origin/main",
    ])
    def test_everyday_command_on_a_feature_branch_is_silent(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git pull --ff-only",
        "git fetch origin main:main",
        "git branch -d old-feature",
        "git checkout -b feature-next",
        "git status",
        "git log --oneline -5",
        "git stash",
        "git push origin -d old-feature",
    ])
    def test_everyday_command_on_main_is_silent(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command,rule", [
        ('git commit -m "fix: x"', _ON_MAIN_RULE),
        ("git merge feature", _ON_MAIN_RULE),
        ("git push", _ON_MAIN_RULE),
        ("git push origin feature", _ON_MAIN_RULE),
        ("git push -u origin HEAD", _ON_MAIN_RULE),
    ])
    def test_commit_merge_and_push_on_main_are_still_blocked(
        self, command, rule, make_event, clone_on_main
    ):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(rule), f"{command!r}: {reason!r}"


# ---------------------------------------------------------------------------
# Plan Task 15, audit round 1
# ---------------------------------------------------------------------------

_CHECKLIST_RULE = "PRE-COMPLETION CHECKLIST FAILED"


class TestCheckoutWithAnAttachedBranchName:
    """`-Bmain` is `-B main`: a short option's value may be glued to it."""

    @pytest.mark.parametrize("command", [
        "git checkout -Bmain && git commit -m 'fix: x'",
        "git switch -Cmain && git merge feature",
        "git checkout -qBmain && git commit -m 'fix: x'",
        "git checkout -Bmain origin/main && git push",
        "git checkout -qB main && git commit -m 'fix: x'",
    ])
    def test_attached_main_then_gated_operation_is_blocked(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_CHAINED_CHECKOUT_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git checkout -qb x main && git commit -m 'fix: x'",
        "git checkout -bfix main && git commit -m 'fix: x'",
        "git switch -qcfix main && git commit -m 'fix: x'",
    ])
    def test_new_branch_started_from_main_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestDetachCancelledByNoDetach:
    def test_no_detach_after_detach_is_a_switch(self, make_event, clone_on_feature):
        # Arrange
        command = "git checkout --detach --no-detach main && git merge feature"
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_CHAINED_CHECKOUT_RULE), reason

    @pytest.mark.parametrize("command", [
        "git checkout --detach main && git merge feature",
        "git checkout --no-detach --detach main && git merge feature",
        "git switch -qd main && git merge feature",
    ])
    def test_detached_checkout_is_not_a_switch_to_main(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestPullFfOnlyWithAMergeStrategy:
    @pytest.mark.parametrize("command", [
        "git pull --ff-only -s ours",
        "git pull --ff-only --strategy=ours",
        "git pull --ff-only --strategy ours . feature",
        "git pull --ff-only -X theirs",
        "git pull --ff-only --strategy-option=theirs",
    ])
    def test_strategy_on_main_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_PULL_ON_MAIN_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git pull --ff-only",
        "git pull --ff-only origin main",
        "git pull --ff-only --no-rebase",
        "git pull --ff-only --stat",
        'git pull --ff-only origin "$BASE"',
    ])
    def test_plain_ff_only_on_main_is_silent(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestPushWhoseConfigTheSameCommandSupplies:
    """A push with no refspec goes where the config says, and this command changes the config."""

    @pytest.mark.parametrize("command", [
        "git -c remote.origin.push=refs/heads/feature:refs/heads/main push",
        "git -c push.default=matching push",
        "git config push.default matching && git push",
        "git config remote.origin.push HEAD:main && git push",
        "git branch -u origin/main && git config push.default upstream && git push",
        "git branch --set-upstream-to=origin/main && git push",
        "git remote set-url --push origin ../elsewhere.git && git push",
        "git --config-env=push.default=MODE push",
    ])
    def test_no_refspec_push_is_blocked_as_unreadable(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_UNREADABLE_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git -c core.pager=cat log",
        "git config user.name x",
        # An explicit refspec is judged by the refspec.
        "git -c x.y=z push -u origin HEAD",
        "git config user.name x && git push origin feature",
        "git push",
        # The config change comes after the push.
        "git push && git config user.name x",
    ])
    def test_config_without_an_implicit_push_after_it_is_silent(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    def test_explicit_refspec_to_main_with_dash_c_is_still_a_push_to_main(
        self, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason("git -c x.y=z push origin HEAD:main", clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason


class TestImplicitPushDestinationReadExactly:
    def test_local_branch_named_like_the_tracking_ref_does_not_hide_main(self, make_event, fresh_clone):
        # Arrange
        _start_branch(fresh_clone, "feature-a", upstream="main")
        _git(["config", "push.default", "upstream"], cwd=fresh_clone)
        _git(["branch", "origin/main"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason

    def test_branch_tracking_local_main_with_push_default_upstream_is_blocked(
        self, make_event, fresh_clone
    ):
        # Arrange
        _git(["checkout", "-b", "feature-l"], cwd=fresh_clone)
        _git(["branch", "--set-upstream-to=main"], cwd=fresh_clone)
        _git(["config", "push.default", "upstream"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason

    def test_branch_tracking_another_local_branch_is_silent(self, make_event, fresh_clone):
        # Arrange
        _git(["branch", "base-work"], cwd=fresh_clone)
        _git(["checkout", "-b", "feature-l"], cwd=fresh_clone)
        _git(["branch", "--set-upstream-to=base-work"], cwd=fresh_clone)
        _git(["config", "push.default", "upstream"], cwd=fresh_clone)
        # Act
        reason = _guard_reason("git push", fresh_clone, make_event)
        # Assert
        assert reason == "", reason


_NOT_DELETE_ONLY_PUSHES = [
    "git push origin HEAD --delete --no-delete",
    "git push --delete --no-delete origin HEAD",
    "git push -d --no-delete -u origin HEAD",
    # `-d` is the value of the option in front of it.
    "git push origin HEAD -o -d",
    "git push --push-option -d origin HEAD",
]

_DELETE_ONLY_PUSHES = [
    "git push origin --delete old-feature",
    "git push origin -d old-feature",
    "git push origin :old-feature",
    "git push origin :old-feature 2>&1",
    "git push -fd origin old-feature",
    "(git push origin :old-feature)",
]


class TestDeleteOnlyPushIsReadByThePushGrammar:
    @pytest.mark.parametrize("command", _NOT_DELETE_ONLY_PUSHES)
    def test_push_that_only_looks_like_a_delete_is_blocked_on_main(
        self, command, make_event, clone_on_main
    ):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_ON_MAIN_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", _NOT_DELETE_ONLY_PUSHES)
    def test_push_that_only_looks_like_a_delete_gets_the_checklist_on_a_feature_branch(
        self, command, make_event, tmp_path, tmp_state_dir
    ):
        # Arrange: a repo with project files and no test or lint run on record.
        repo = tmp_path / "project"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature")
        (repo / "Makefile").touch()
        # Act
        reason = _guard_reason(command, repo, make_event)
        # Assert
        assert reason.startswith(_CHECKLIST_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", _DELETE_ONLY_PUSHES)
    def test_real_delete_skips_the_checklist_on_a_feature_branch(
        self, command, make_event, tmp_path, tmp_state_dir
    ):
        # Arrange
        repo = tmp_path / "project"
        repo.mkdir()
        _make_repo_on_branch(repo, branch="feature")
        (repo / "Makefile").touch()
        # Act
        reason = _guard_reason(command, repo, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", _DELETE_ONLY_PUSHES)
    def test_real_delete_is_silent_on_main(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git push origin :main",
        "git push origin --delete main",
        "git push origin -d main",
        "git push -fd origin main",
        "(git push origin :main)",
    ])
    @pytest.mark.parametrize("branch_fixture", ["clone_on_main", "clone_on_feature"])
    def test_delete_of_main_is_blocked_everywhere(self, command, branch_fixture, make_event, request):
        # Arrange
        repo = request.getfixturevalue(branch_fixture)
        # Act
        reason = _guard_reason(command, repo, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), f"{command!r}: {reason!r}"


class TestChainedCheckoutCountsOnlyBeforeAGatedOperation:
    @pytest.mark.parametrize("command", [
        "git push -u origin HEAD && git checkout main",
        'git commit -m "fix: x" && git checkout main',
        "git pull && git checkout main",
        "git merge other; git checkout main",
        'git commit -m "fix: x" && git checkout main && git pull --ff-only',
        'git commit -m "fix: x" && git checkout main && git push origin -d old-feature',
    ])
    def test_switch_after_the_gated_operation_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git checkout main && git merge feature",
        "git commit -m x && git checkout main && git push",
        "git merge other; git checkout main; git merge feature",
        # The switch runs inside a substitution: its place in the order is not known.
        'git merge other && echo "$(git checkout main)"',
    ])
    def test_gated_operation_after_the_switch_is_blocked(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_CHAINED_CHECKOUT_RULE), f"{command!r}: {reason!r}"


class TestShellKeywordsDoNotHideGit:
    @pytest.mark.parametrize("command,rule", [
        ('if git commit -m "fix: x"; then echo ok; fi', _ON_MAIN_RULE),
        ("if git merge feature; then echo ok; fi", _ON_MAIN_RULE),
        ("until git pull; do sleep 1; done", _PULL_ON_MAIN_RULE),
        ("if git rebase feature; then :; fi", _REBASE_ON_MAIN_RULE),
        ("while git merge feature; do :; done", _ON_MAIN_RULE),
        ("if false; then :; elif git merge feature; then :; fi", _ON_MAIN_RULE),
        ("case x in x) git commit -m 'fix: x';; esac", _AMBIGUOUS_DIR_RULE),
    ])
    def test_gated_operation_behind_a_keyword_is_blocked_on_main(
        self, command, rule, make_event, clone_on_main
    ):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(rule), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command,rule", [
        ("if git push origin main; then :; fi", _PUSH_TO_MAIN_RULE),
        ("while git push origin main; do :; done", _PUSH_TO_MAIN_RULE),
        ("if git checkout main; then git merge feature; fi", _CHAINED_CHECKOUT_RULE),
        ("git checkout main && if git merge feature; then :; fi", _CHAINED_CHECKOUT_RULE),
        ("case x in x) git push origin main;; esac", _PUSH_TO_MAIN_RULE),
    ])
    def test_push_or_switch_behind_a_keyword_is_blocked_on_a_feature_branch(
        self, command, rule, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(rule), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command,rule", [
        ("if git add -A; then :; fi", _BROAD_ADD_RULE),
        ("if git add .env; then :; fi", _SECRET_FILE_RULE),
        ("case x in x) git add -A;; esac", _BROAD_ADD_RULE),
    ])
    def test_staging_behind_a_keyword_is_gated(self, command, rule, make_event, staging_repo):
        # Act
        reason = _guard_reason(command, staging_repo, make_event)
        # Assert
        assert rule in reason, f"{command!r} was not gated: {reason!r}"

    @pytest.mark.parametrize("command", [
        "if git status; then echo ok; fi",
        "if [ -f x ]; then git add app.py; fi",
        # A word in argument position, not a keyword.
        "echo if git push origin main",
        "echo while git commit -m x",
        'case "$x" in a) echo hi;; esac',
    ])
    def test_harmless_command_with_a_keyword_is_silent_on_main(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestPrefixCommandsDoNotHideGit:
    def test_rtk_push_to_main_from_a_feature_branch_is_blocked(self, make_event, clone_on_feature):
        # Act
        reason = _guard_reason("rtk git push origin main", clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason

    @pytest.mark.parametrize("command", [
        "rtk git commit -m 'fix: x'",
        "noglob git commit -m 'fix: x'",
        "nocorrect git commit -m 'fix: x'",
        "rtk git push",
    ])
    def test_prefixed_gated_operation_on_main_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_ON_MAIN_RULE), f"{command!r}: {reason!r}"

    @pytest.mark.parametrize("command", ["rtk git status", "rtk git diff", "noglob git log --oneline -3"])
    def test_prefixed_read_only_command_is_silent_on_main(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


class TestAmbiguousDirectoryMessageNamesWhatItFiresFor:
    @pytest.mark.parametrize("command", ["(git pull)", "(git rebase feature)", 'git -C "$PWD" pull'])
    def test_message_names_every_gated_operation(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_AMBIGUOUS_DIR_RULE), reason
        assert "commit, merge, rebase, pull or push" in reason, reason
        assert "commit/push/merge in a compound" not in reason, reason


# ---------------------------------------------------------------------------
# Plan Task 15, audit round 2: narrow three rules that blocked harmless commands
# ---------------------------------------------------------------------------

class TestOnlyDestinationChangingConfigMakesAPushUnreadable:
    @pytest.mark.parametrize("command", [
        "git config --get x && git push",
        'git config user.email a@b.c && git commit -m "fix: x" && git push',
        "git config --global --get user.name; git push",
        "git config core.hooksPath .githooks && git push",
        "git remote -v && git push",
        "git remote && git push",
        "git remote get-url origin && git push",
        "git remote show origin && git push",
        "git config --list && git push",
        "git config -l && git push",
        "git config get push.default && git push",
        "git config set user.name x && git push",
        "git config --type bool core.bare false && git push",
    ])
    def test_harmless_config_or_remote_before_a_push_is_silent(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git config push.default matching && git push",
        "git config remote.origin.push HEAD:main && git push",
        "git branch -u origin/main && git config push.default upstream && git push",
        "git branch -u origin/feature && git push",
        "git remote set-url origin x && git push",
        "git remote add other ../x.git && git push",
        'git config "$KEY" v && git push',
        "git config --file other.cfg user.name x && git push",
        "git config -e && git push",
        "git config --unset-all && git push",
        "git config Branch.feature.merge refs/heads/main && git push",
        "git config --global url.x.insteadOf y && git push",
        "git config includeIf.gitdir:x.path p && git push",
        "git config set push.default matching && git push",
        "git config unset branch.feature.merge && git push",
        "git config --unset branch.feature.merge && git push",
        "git config edit && git push",
    ])
    def test_destination_changing_config_before_a_push_is_blocked(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_UNREADABLE_RULE), f"{command!r}: {reason!r}"


class TestOnlyDestinationKeysOnThePushItselfMakeItUnreadable:
    @pytest.mark.parametrize("command", [
        "git -c core.pager=cat push",
        "git -c http.extraHeader=x push",
        "git -c credential.helper= push",
        'git -c core.sshCommand="ssh -i k" push',
        'git -c core.sshCommand="ssh -i $KEYFILE" push',
    ])
    def test_unrelated_key_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "git -c remote.origin.push=refs/heads/feature:refs/heads/main push",
        "git -c push.default=matching push",
        "git -c push.default=upstream push",
        "git -c branch.feature.merge=refs/heads/main -c push.default=upstream push",
        "git -c core.pager=cat -c push.default=upstream push",
        "git -c remote.pushDefault=x push",
        "git -c PUSH.default=matching push",
        "git --config-env=a.b=X push",
        "git --config-env a.b=X push",
        'git -c "$X" push',
    ])
    def test_destination_key_or_unreadable_key_is_blocked(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_UNREADABLE_RULE), f"{command!r}: {reason!r}"


class TestProxyWrappersRunOnlyTheirFirstWord:
    @pytest.mark.parametrize("command", ["rtk grep git commit f", "rtk rg -n git merge docs/"])
    def test_git_as_an_argument_is_silent_on_main(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "noglob echo git push origin main",
        "rtk echo git add -A",
        "rtk grep -c git add .",
        "rtk wc -l git push origin main",
        "echo rtk git push origin main",
    ])
    def test_git_as_an_argument_is_silent_on_a_feature_branch(
        self, command, make_event, clone_on_feature
    ):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"

    @pytest.mark.parametrize("command", [
        "rtk git push origin main",
        "noglob git push origin main",
        "nocorrect git push origin main",
        "rtk proxy git push origin main",
        "if rtk git push origin main; then :; fi",
        "sudo rtk git push origin main",
    ])
    def test_wrapped_push_to_main_is_blocked(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), f"{command!r}: {reason!r}"

    def test_wrapped_broad_add_is_blocked(self, make_event, staging_repo):
        # Act
        reason = _guard_reason("rtk git add -A", staging_repo, make_event)
        # Assert
        assert _BROAD_ADD_RULE in reason, reason

    @pytest.mark.parametrize("command", [
        "rtk git commit -m 'fix: x'",
        "rtk git push",
        # The older wrappers still run a git that follows their own options.
        "sudo -u bob git commit -m 'fix: x'",
        "env -i git commit -m 'fix: x'",
    ])
    def test_wrapped_gated_operation_on_main_is_blocked(self, command, make_event, clone_on_main):
        # Act
        reason = _guard_reason(command, clone_on_main, make_event)
        # Assert
        assert reason.startswith(_ON_MAIN_RULE), f"{command!r}: {reason!r}"


class TestBackgroundOperatorMakesTheOrderUnknown:
    def test_switch_after_a_backgrounded_commit_is_blocked(self, make_event, clone_on_feature):
        # Arrange
        command = "sleep 2 && git commit -m 'fix: x' & git checkout main; wait"
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason.startswith(_CHAINED_CHECKOUT_RULE), reason

    @pytest.mark.parametrize("command", [
        "git push -u origin HEAD && git checkout main",
        'git commit -m "fix: x" 2>&1 && git checkout main',
        'git commit -m "fix: x" &>/dev/null && git checkout main',
        'git commit -m "a & b" && git checkout main',
    ])
    def test_switch_after_a_foreground_operation_is_silent(self, command, make_event, clone_on_feature):
        # Act
        reason = _guard_reason(command, clone_on_feature, make_event)
        # Assert
        assert reason == "", f"{command!r} must not be blocked: {reason!r}"


# ---------------------------------------------------------------------------
# Plan Task 16: one verification classifier, anchored at the command head
# ---------------------------------------------------------------------------

_TEST, _LINT, _BOTH, _NEITHER = {"test"}, {"lint"}, {"test", "lint"}, set()

# One row per accepted form of the grammar in `classify`'s docstring.
_CLASSIFIED_FORMS = [
    ("pytest -q", _TEST),
    (".venv/bin/pytest -q", _TEST),
    ("py.test", _TEST),
    ("python -m pytest", _TEST),
    ("python3 -m pytest", _TEST),
    ("python3 -m pytest -q hooks/tests/test_lib.py", _TEST),
    ("python3.11 -m pytest", _TEST),
    (".venv/bin/python -m pytest", _TEST),
    ("python3 -m unittest discover", _TEST),
    ("rtk pytest -q", _TEST),
    ("FOO=1 BAR=2 pytest", _TEST),
    ("! pytest -q", _TEST),
    ("env FOO=1 pytest", _TEST),
    ("env -u FOO pytest", _TEST),
    ("env -i FOO=1 -- pytest", _TEST),
    ("/usr/bin/env pytest", _TEST),
    ("time pytest", _TEST),
    ("time -p pytest", _TEST),
    ("timeout 600 pytest -q", _TEST),
    ("timeout -k 5 600 pytest", _TEST),
    ("timeout --preserve-status -s TERM 600 python3 -m pytest", _TEST),
    ("uv run pytest", _TEST),
    ("uv run --frozen --with x pytest", _TEST),
    ("poetry run pytest", _TEST),
    ("pipenv run pytest", _TEST),
    ("npx jest", _TEST),
    ("npx -y vitest run", _TEST),
    ("npx --package jest jest", _TEST),
    ("pnpm exec vitest", _TEST),
    ("bun test", _TEST),
    ("cargo test", _TEST),
    ("cargo +nightly test", _TEST),
    ("go test ./...", _TEST),
    ("npm test", _TEST),
    ("npm run test:unit", _TEST),
    ("pnpm test", _TEST),
    ("pnpm run test", _TEST),
    ("pnpm test:unit", _TEST),
    ("yarn test", _TEST),
    ("yarn run test", _TEST),
    ("bun run test", _TEST),
    ("make test", _TEST),
    ("make -C sub -j4 test", _TEST),
    ("make -f Other.mk -s -k -j test", _TEST),
    ("rtk timeout 600 uv run pytest", _TEST),
    ("ruff check .", _LINT),
    ("rtk ruff check .", _LINT),
    ("ruff check /abs/repo/hooks/tests/test_x.py", _LINT),
    ("uv run ruff check", _LINT),
    ("python3 -m mypy src", _LINT),
    ("python3 -m ruff check .", _LINT),
    ("npx tsc --noEmit", _LINT),
    ("npx eslint .", _LINT),
    ("./node_modules/.bin/eslint .", _LINT),
    ("pyright", _LINT),
    ("pylint src", _LINT),
    ("flake8", _LINT),
    ("mypy src", _LINT),
    ("shellcheck a.sh", _LINT),
    ("cargo clippy", _LINT),
    ("go vet ./...", _LINT),
    ("golangci-lint run", _LINT),
    ("npm run lint", _LINT),
    ("npm run typecheck", _LINT),
    ("yarn lint", _LINT),
    ("pnpm lint", _LINT),
    ("make lint", _LINT),
    ("bash -n a.sh", _LINT),
    ("pytest hooks/tests/test_lint_warning_enforcer.py", _TEST),
    ("make check", _BOTH),
    ("npm run check", _BOTH),
    ("ruff check . && pytest -q", _BOTH),
    ("cd /repo && echo hi && cargo test --workspace && cargo clippy --workspace", _BOTH),
    ("ruff check .&&pytest -q", _BOTH),
    ("pytest -q 2>&1", _TEST),
]

_UNCLASSIFIED_FORMS = [
    # a mention is not a run
    "pytester",
    "cat pytest.ini",
    "grep -c pytest Makefile",
    'git commit -m "run pytest"',
    "echo pytest",
    "echo 'ruff check . && pytest -q'",
    "ls hooks/tests/test_lib.py",
    "",
    # a wrapper followed by a flag that is not in its row
    "python3 -X dev -m pytest",
    "uv run --unknown-flag pytest",
    "rtk -v pytest",
    "timeout --kill-after=5 600 pytest",
    "npx --quiet jest",
    "env -S pytest",
    "time -v pytest",
    # a wrapper with nothing behind it
    "timeout 600",
    "uv run",
    "python3 -m",
    "env",
    # runners outside the grammar
    "tox",
    "nox",
    "hatch run test",
    "./scripts/run-tests.sh",
    "bazel test //...",
    "dotnet test",
    # the right tool, the wrong subcommand
    "ruff format .",
    "ruff",
    "cargo build",
    "go build ./...",
    "bun install",
    "npm install",
    "npm run build",
    "make build",
    "make",
    "make -j 4 test",
    "make --unknown test",
    "bash a.sh",
    "unittest",
    "uv pytest",
    # flags that make the tool exit 0 without verifying
    "pytest --collect-only",
    "pytest --co -q",
    "pytest --setup-plan",
    "pytest --fixtures",
    "pytest --help",
    "pytest -h",
    "pytest --version",
    "ruff check --exit-zero",
    "ruff check --show-files",
    "ruff check -V",
    "cargo test --no-run",
    "npm run test --if-present",
    "npx jest --passWithNoTests",
    "npx jest --listTests",
    "go test -h",
    # the runner is not the head of an `&&` segment
    "echo hi; pytest -q",
    "true || pytest -q",
    "echo $(pytest -q)",
    "x=$(pytest -q)",
    "( pytest -q )",
    "if pytest -q; then echo ok; fi",
    # tokenisation failed
    "pytest -q 'unbalanced",
]


@pytest.fixture(scope="module")
def guard_module():
    return _load_hook_module()


class TestClassifyVerificationCommand:
    @pytest.mark.parametrize("command,expected", _CLASSIFIED_FORMS)
    def test_accepted_form(self, guard_module, command, expected):
        assert guard_module.classify(command) == expected

    @pytest.mark.parametrize("command", _UNCLASSIFIED_FORMS)
    def test_form_that_is_not_a_verification(self, guard_module, command):
        assert guard_module.classify(command) == _NEITHER

    @pytest.mark.parametrize("command", [None, 7, ["pytest"]])
    def test_non_string_command_is_not_a_verification(self, guard_module, command):
        assert guard_module.classify(command) == _NEITHER

    @pytest.mark.parametrize("command,expected", [
        ("pytest -q", True),
        ("ruff check .", True),
        ("grep -c pytest Makefile", False),
        ("ruff format .", False),
    ])
    def test_is_verification_follows_classify(self, guard_module, command, expected):
        assert guard_module.is_verification(command) is expected

    def test_one_runner_in_an_and_chain_is_enough(self, guard_module):
        assert guard_module.classify("pytest --collect-only && ruff check .") == _LINT


_PREFIX_TIME_BUDGET_SECONDS = 1.0
_HOOK_TIME_BUDGET_SECONDS = 5.0


class TestPrefixStrippingIsLinearAndCapped:
    @pytest.mark.parametrize("prefix,count", [
        ("! ", 50000),
        ("rtk ", 50000),
        ("A=1 ", 50000),
        ("env ", 50000),
        ("uv run ", 30000),
        ("timeout 5 ", 30000),
        ("time -p ", 30000),
    ])
    def test_a_long_run_of_prefixes_is_fast_and_not_classified(self, guard_module, prefix, count):
        # Arrange
        command = prefix * count + "pytest -q"
        # Act
        started = time.perf_counter()
        kinds = guard_module.classify(command)
        elapsed = time.perf_counter() - started
        # Assert
        assert kinds == _NEITHER
        assert elapsed < _PREFIX_TIME_BUDGET_SECONDS, f"{elapsed:.2f}s for {len(command)} bytes"

    @pytest.mark.parametrize("flags", [
        "--with x " * 30000,
        "--frozen " * 50000,
    ])
    def test_a_long_run_of_wrapper_flags_is_fast(self, guard_module, flags):
        # Arrange
        command = f"uv run {flags}pytest -q"
        # Act
        started = time.perf_counter()
        kinds = guard_module.classify(command)
        elapsed = time.perf_counter() - started
        # Assert
        assert kinds == _TEST
        assert elapsed < _PREFIX_TIME_BUDGET_SECONDS, f"{elapsed:.2f}s for {len(command)} bytes"

    @pytest.mark.parametrize("command", [
        "! ! pytest -q",
        "FOO=1 BAR=2 rtk env X=1 pytest -q",
        "! " * 16 + "pytest -q",
        "rtk " * 16 + "pytest -q",
        "A=1 " * 15 + "python3 -m pytest -q",
        "! " * 14 + "uv run timeout 60 pytest -q",
    ])
    def test_up_to_sixteen_prefixes_still_classify(self, guard_module, command):
        assert guard_module.classify(command) == _TEST

    @pytest.mark.parametrize("command", [
        "! " * 17 + "pytest -q",
        "rtk " * 17 + "pytest -q",
        "A=1 " * 17 + "pytest -q",
        "! " * 15 + "uv run timeout 60 pytest -q",
    ])
    def test_a_seventeenth_prefix_leaves_the_segment_unclassified(self, guard_module, command):
        assert guard_module.classify(command) == _NEITHER

    def test_the_cap_is_per_segment(self, guard_module):
        command = "! " * 17 + "pytest -q && " + "! " * 16 + "ruff check ."
        assert guard_module.classify(command) == _LINT

    def test_a_300_kb_prefix_does_not_silence_the_push_rule(self, make_event, clone_on_feature):
        # Arrange
        command = "! " * 150_000 + "git push origin main"
        assert len(command) > 300_000
        # Act
        started = time.perf_counter()
        reason = _guard_reason(command, clone_on_feature, make_event)
        elapsed = time.perf_counter() - started
        # Assert
        assert reason.startswith(_PUSH_TO_MAIN_RULE), reason[:200]
        assert elapsed < _HOOK_TIME_BUDGET_SECONDS, f"{elapsed:.2f}s"


class TestOnlyRealAndOperatorsSplit:
    @pytest.mark.parametrize("command", [
        "echo '&&' pytest -q",
        'echo "&&" pytest',
        "echo \\&\\& pytest",
        "grep -rn '&&' pytest",
        "echo 'x' '&&' ruff check .",
    ])
    def test_a_quoted_or_escaped_and_is_an_argument(self, guard_module, command):
        assert guard_module.classify(command) == _NEITHER

    @pytest.mark.parametrize("command,expected", [
        ("ruff check . && pytest -q", _BOTH),
        ("cd /repo && pytest -q", _TEST),
        ("grep -rn '&&' src && pytest -q", _TEST),
    ])
    def test_a_real_and_still_splits(self, guard_module, command, expected):
        assert guard_module.classify(command) == expected


class TestRunnersInsideShellConstructs:
    @pytest.mark.parametrize("command,expected", [
        ("(cd sub && pytest)", _TEST),
        ("(cd sub && ruff check . && pytest -q)", _BOTH),
        ("{ cd sub && pytest; }", _TEST),
        ("[ -f Makefile ] && make check", _BOTH),
    ])
    def test_a_runner_after_and_inside_a_group_is_a_real_run(self, guard_module, command, expected):
        assert guard_module.classify(command) == expected

    @pytest.mark.parametrize("command", [
        # inside a substitution
        "echo $(true && pytest -q)",
        'echo "$(true && pytest -q)"',
        "echo `true && pytest -q`",
        "x=$(cd sub && pytest -q)",
        # inside [[ ... ]]
        "[[ -f x && pytest ]]",
        # inside a function definition
        "f() { true && pytest; }",
        "f () { true && pytest; }",
        "function f { true && pytest; }",
        # inside a loop or conditional body
        "while false; do x && pytest; done",
        "until true; do x && pytest; done",
        "if true; then true && pytest -q; fi",
        "if false; then :; else true && pytest -q; fi",
        "if false; then :; elif true && pytest -q; then :; fi",
        "for f in a b; do true && pytest -q; done",
        "case x in x) true && pytest -q;; esac",
        # one such construct anywhere leaves the whole command unclassified
        "pytest -q && if true; then echo ok; fi",
        "ruff check . && for f in a b; do echo $f; done",
    ])
    def test_a_runner_inside_a_construct_is_not_counted(self, guard_module, command):
        assert guard_module.classify(command) == _NEITHER


class TestOnlyRunnerCommandsAreRecorded:
    """What the PreToolUse recorder writes to the state file."""

    def _recorded(self, session_id: str) -> list[str]:
        session_hash = hashlib.sha256(session_id.encode()).hexdigest()[:12]
        state_file = Path(f"/tmp/claude-verification-{session_hash}.json")
        if not state_file.exists():
            return []
        return [entry["command"] for entry in json.loads(state_file.read_text())["verifications"]]

    @pytest.mark.parametrize("command", [
        "grep -c pytest Makefile",
        "cat pytest.ini",
        "ruff format .",
        "pytest --collect-only",
    ])
    def test_a_mention_of_a_runner_writes_no_entry(self, command, run_hook, make_event, tmp_state_dir):
        # Act
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        # Assert
        assert result.returncode == 0, result.stderr
        assert self._recorded(tmp_state_dir) == []

    @pytest.mark.parametrize("command", ["rtk pytest -q", "pytest -q", "ruff check ."])
    def test_a_real_runner_writes_one_entry(self, command, run_hook, make_event, tmp_state_dir):
        # Act
        result = run_hook("git-safety-guard.py", make_event("Bash", command=command))
        # Assert
        assert result.returncode == 0, result.stderr
        assert self._recorded(tmp_state_dir) == [command]
