"""Git command parsing utilities for Claude Code hooks."""

import functools
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import NamedTuple


# --- git global-option grammar ---------------------------------------------
#
# A git command is `git [<global-option>...] <subcommand> [<args>...]`, so a
# parser that takes the first non-dash token after `git` mistakes an option
# VALUE for the subcommand: `git -C /abs commit` reads as `/abs`, and the
# commit gate never fires. ~/.claude/command-hygiene.md tells agents to prefer
# `git -C /abs` over `cd`, which makes the option-carrying spelling the house
# style — the default path through these helpers, not an edge case.

# Global options that consume the FOLLOWING token as their value.
GIT_GLOBAL_OPTS_WITH_VALUE = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace",
    "--exec-path", "--super-prefix", "--config-env", "--attr-source",
})

# Global options that stand alone and consume nothing.
GIT_GLOBAL_FLAGS = frozenset({
    "-p", "-P", "--paginate", "--no-pager", "--bare", "--no-replace-objects",
    "--literal-pathspecs", "--no-literal-pathspecs", "--glob-pathspecs",
    "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks",
    "--html-path", "--man-path", "--info-path", "--version", "--help",
})

# Tokens that end one command in a shell chain and begin the next.
# `;;`, `;&` and `;;&` end a `case` branch; `|&` is a pipe.
_SHELL_SEPARATORS = frozenset({"&&", "||", ";", "|", "&", ";;", ";&", ";;&", "|&"})

# Shell keywords / grouping tokens that open a new simple-command position, so a
# `git` token immediately after one is a real invocation (`do git push`,
# `then git commit`, `{ git commit; }`, `( git commit )`, `! git commit`).
# A standalone `)` is here for `case x in x) git commit;; esac`: the scan splits
# the pattern's `)` off, and the only thing that can follow it as a command
# word is the branch's first command.
_HEAD_STARTERS = frozenset({"do", "then", "else", "{", "(", "!", ")"})

# Keywords that are followed by a command whose exit status they test
# (`if git commit; then`, `while git pull; do`). Unlike _HEAD_STARTERS these
# are common English words, so one only counts when it is itself at command
# position: `echo if git push` is an echo (see _follows_condition_keyword).
_CONDITION_KEYWORDS = frozenset({"if", "while", "until", "elif"})

# Command wrappers that exec their trailing argv as a new command, so the `git`
# token that follows one (possibly past assignments/options) still runs git
# (`sudo git push`, `time git commit`, `xargs git commit`, `sudo -u bob git
# commit`, `nice -n 10 git commit`). Deliberately a closed allowlist: an unknown
# wrapper is NOT assumed to exec git. A git token past a wrapper's OWN options is
# recognised via the SEGMENT-HEAD clause in _git_token_is_head — the segment head
# being a wrapper is what separates `sudo -u bob git commit` (git is real) from
# `grep -e git commit` (git is an argument); the immediate predecessor is a
# dash-option in both and cannot tell them apart.
_EXEC_WRAPPERS = frozenset({
    "env", "sudo", "time", "command", "exec", "nohup",
    "nice", "ionice", "stdbuf", "xargs", "timeout", "builtin",
})


def _follows_condition_keyword(tokens: list[str], index: int) -> bool:
    """True iff tokens[index] is the command an `if` / `while` / `until` / `elif` tests.

    The keyword must itself stand where a command can start: at the start, or
    after a separator or another keyword. `echo if git push` has `if` in
    argument position, so the `git` after it is an argument too.
    """
    if index < 1 or tokens[index - 1] not in _CONDITION_KEYWORDS:
        return False
    return _git_token_is_head(tokens[index - 2] if index >= 2 else None)


# Prefix commands that run the command named right after them: `rtk` (also as
# `rtk proxy`), and the zsh precommand modifiers `noglob` / `nocorrect`. Only
# the FIRST word after one is a command. They are not in _EXEC_WRAPPERS: that
# list makes every later git token in the segment an invocation (right for
# `sudo -u bob git commit`), which would read `rtk grep git commit f` as a commit.
_FIRST_WORD_WRAPPERS = frozenset({"rtk", "noglob", "nocorrect"})


def _at_command_position(tokens: list[str], index: int) -> bool:
    """True iff tokens[index] stands where a command can start."""
    prev = tokens[index - 1] if index > 0 else None
    return (
        _git_token_is_head(prev)
        or _follows_condition_keyword(tokens, index)
        or _follows_first_word_wrapper(tokens, index)
    )


def _follows_first_word_wrapper(tokens: list[str], index: int) -> bool:
    """True iff tokens[index] is the command a first-word wrapper runs:
    `rtk git push`, `rtk proxy git push`, `noglob git commit`. The wrapper must
    itself be at command position (`echo rtk git push` is an echo)."""
    if index < 1:
        return False
    wrapper_index = index - 1
    if index >= 2 and tokens[wrapper_index] == "proxy" and tokens[index - 2] == "rtk":
        wrapper_index = index - 2
    if tokens[wrapper_index] not in _FIRST_WORD_WRAPPERS:
        return False
    return _at_command_position(tokens, wrapper_index)

# Leading `NAME=value` environment assignment, e.g. `FOO=1 git commit`.
_ASSIGN_RE = re.compile(r"^[A-Za-z_]\w*=")

# Shell builtins/commands that change the process working directory.
_DIR_CHANGE_COMMANDS = frozenset({"cd", "pushd", "popd", "chdir"})

# Wrappers that can carry a directory-change OPTION (--chdir / -C) before their
# argv, e.g. `env --chdir=/B git commit`. Detected separately from a plain `cd`
# because the safety guard can never confirm which directory they land in.
_CHDIR_WRAPPERS = frozenset({"env", "command"})


def _git_token_is_head(prev: str | None, segment_head: str | None = None) -> bool:
    """True iff a git token preceded by *prev* is in command-head position.

    Over-detects on ambiguity (security-safe): only DEMOTES a git token to an
    argument when the preceding token is a plain command/argument word
    (`echo git commit`, `grep git commit f`). Every ambiguous predecessor is
    treated as head so a real git invocation still reaches the gates.

    A git token is head-position iff EITHER a boundary condition on *prev* holds
    (start-of-segment, a separator, a glued separator, a head-starter keyword, an
    exec-wrapper, a `VAR=val` assignment, or git-after-git), OR *segment_head* —
    the command word that starts this pipeline/compound segment — is a known
    exec-wrapper. The segment-head clause is the distinguishing fact: `sudo -u bob
    git commit`, `nice -n 10 git commit` and `env --chdir=/B git commit` all run a
    REAL git past the wrapper's OWN options, while `grep -e git commit f` has git
    sitting in a text tool's argument list. The immediate predecessor is a
    dash-option (`-e`, `--chdir=/B`) or an option value (`bob`, `10`) in BOTH, so
    it cannot tell them apart — the segment head can (`sudo`/`nice`/`env` are
    wrappers, `grep` is not).
    """
    if prev is None:
        return True
    if prev in _SHELL_SEPARATORS:
        return True
    if prev and prev[-1] in ";&|":
        # Glued separator that survived tokenisation: `git add f; git commit`
        # renders as [..., 'f;', 'git', ...], so the ';' rides on the prev token.
        return True
    if prev in _HEAD_STARTERS:
        return True
    if prev in _EXEC_WRAPPERS:
        return True
    if _ASSIGN_RE.match(prev):
        return True
    if _is_git_token(prev):
        # Defensive: `git ... git commit` without a separator (unusual) — still
        # treat the second git as head so its subcommand is seen.
        return True
    if segment_head is not None and segment_head in _EXEC_WRAPPERS:
        # The command that starts this segment execs its trailing argv, so a git
        # token past the wrapper's own options/assignments is a REAL invocation
        # (`sudo -u bob git commit`, `nice -n 10 git commit`). This is what a
        # blunt `prev.startswith("-")` clause could not do without also
        # false-matching `grep -e git commit` (segment head `grep`, git is an
        # argument) — a TRK-048 regression.
        return True
    return False


def _segment_heads(tokens: list[str]) -> list[str | None]:
    """Return, per token position, the command word that starts its shell segment.

    The segment head is the FIRST non-assignment token after the most recent
    shell separator (start-of-command counts as a separator); leading `VAR=val`
    assignment tokens are skipped, so `FOO=1 sudo git commit` has head `sudo`.
    _parse_invocations uses this to tell a git token run past a wrapper's own
    options (a real invocation) from a git token in a text tool's argument list.
    """
    heads: list[str | None] = []
    current_head: str | None = None
    awaiting_head = True
    for token in tokens:
        is_keyword = token in _HEAD_STARTERS or token in _CONDITION_KEYWORDS
        if awaiting_head and not _ASSIGN_RE.match(token) and not is_keyword:
            # A leading keyword (`if env -i git commit`, `then sudo -u bob git
            # commit`) is not the command: the word after it is.
            current_head = token
            awaiting_head = False
        heads.append(current_head)
        if token in _SHELL_SEPARATORS or (token and token[-1] in ";&|"):
            # A separator (or a glued `f;`) ends this segment; the next token
            # starts a fresh one whose head we have not seen yet.
            current_head = None
            awaiting_head = True
    return heads


# Grouping / substitution openers that shlex leaves glued to the command word
# that follows them: `(git`, `$(git`, `` `git ``, `<(git`, `>(git`, and repeats
# such as `((git`. The tokenizer does not pad them (padding would turn the value
# of `-C $(pwd)` into two tokens), so the parser recognises them here instead.
_GLUED_OPENER_RE = re.compile(r"^(?:\$\(|<\(|>\(|\(|`)+")


def _glued_opener(token: str) -> str:
    """Return the run of grouping/substitution openers glued to the front of *token*.

    `$(git` gives `$(`, `((git` gives `((`, and a token with none gives "".
    """
    match = _GLUED_OPENER_RE.match(token)
    return match.group(0) if match else ""


def _is_bare_git_token(token: str) -> bool:
    """True iff *token*, with no opener in front of it, invokes git itself."""
    if token.startswith("-"):
        return False
    return token == "git" or token.endswith("/git")


def _is_glued_opener_git_token(token: str) -> bool:
    """True iff *token* is git with a grouping/substitution opener glued on.

    Such a token is ALWAYS in command-head position, whatever precedes it: the
    opener itself starts a new command (`echo $(git add .env)` runs the add).
    """
    opener = _glued_opener(token)
    return bool(opener) and _is_bare_git_token(token[len(opener):])


def _is_git_token(token: str) -> bool:
    """True iff *token* invokes git itself (`git`, `/usr/bin/git`, `(git`, `$(git`).

    Deliberately exact: `gitk`, `legit` and `git-foo` are other programs.

    The leading-dash rejection is load-bearing, not tidiness: no binary is
    invoked as `-something`, but an OPTION VALUE can end in `/git`
    (`--git-dir=/abs/repo/git`). Without it that option reads as a second git
    invocation, the option is dropped, and git_global_target_dir answers None —
    sending the safety guard to inspect the wrong repository.

    A grouping/substitution opener glued to the front (`(git`, `$(git`,
    `` `git ``, `<(git`) does not hide git: shlex keeps the opener attached, and
    without this a staging command inside `( ... )` or `$( ... )` reaches no gate.
    """
    return _is_bare_git_token(token) or _is_glued_opener_git_token(token)


# Shell separator characters that combine into `;`, `|`, `&`, `&&`, `||`. A run
# of these outside quotes is a statement boundary that shlex leaves GLUED to an
# adjacent word when no whitespace surrounds it.
_GLUED_SEP_CHARS = frozenset(";|&")

# Closing grouping tokens. shlex glues a trailing `)`/`}` onto the preceding word
# (`git commit)` -> subcommand 'commit)'), which HIDES the subcommand from the
# gates. Splitting the CLOSING grouper surfaces the subcommand so it is detected;
# the OPENING `(` of a subshell or `<( ... )` is deliberately NOT split: a git
# token that keeps it (`(git`, `<(git`) is recognised by _is_git_token instead.
# A command substitution (`$( ... )`, backticks) never reaches that path: the
# scan below lifts its body out as a command of its own. Only a backslash-
# escaped opener (`\$(git`, `` \`git ``) still arrives as a glued token.
_CLOSING_GROUP_CHARS = frozenset(")}")


# --- one pass over the command line ----------------------------------------
#
# Every parser in this module reads the tokens this scan produces, so what is
# and is not a command is decided in ONE place: separators, redirections,
# heredoc bodies and command substitutions.

# Private-use characters that stand in for a `$` / backtick the shell WILL
# expand (unquoted or inside double quotes, not backslash-escaped). shlex strips
# the quotes, so without them `'a$b'` (a literal name) and `"a$b"` (a variable)
# are the same token. They never leave this module: tokens handed to callers
# have them turned back into `$` and a backtick.
_LIVE_DOLLAR = "\ue000"
_LIVE_BACKTICK = "\ue001"
_UNMARK_LIVE = str.maketrans({_LIVE_DOLLAR: "$", _LIVE_BACKTICK: "`"})
# A command that already contains a marker character must not be able to forge one.
_STRIP_MARKERS = str.maketrans({_LIVE_DOLLAR: "\ufffd", _LIVE_BACKTICK: "\ufffd"})

# Commands that read a heredoc as COMMANDS. For anything else the body is data.
_HEREDOC_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})

# A run of characters with no meaning to the scan, copied in one piece.
_PLAIN_RUN_RE = re.compile(r"[^\s\\'\"$`&;|<>(){}]+")
_DOUBLE_QUOTED_RUN_RE = re.compile(r"[^\\\"$`]+")
# In a heredoc body the shell expands: an escaped character, or the opener of a
# command substitution. Nothing else in the body is syntax.
_HEREDOC_LIVE_RE = re.compile(r"\\.|\$\(|`", re.DOTALL)

# What the scan does with the word it is reading: keep it, or drop it because
# it is the target of a redirection (`> out.txt`, `2>&1`).
_KEEP, _DROP_NEXT_WORD, _DROP_THIS_WORD = 0, 1, 2


class _ShellScan:
    """One pass over a command line that rewrites it into shlex-ready text.

    ``run()`` returns the line itself; ``lifted`` collects, as separate texts,
    the commands that run INSIDE it (a `$( ... )` or backtick body, a heredoc
    fed to a shell). Each is tokenized on its own, so a command inside a
    substitution is in head position like any other, and a quoting mistake in
    one cannot corrupt the tokens of another.

    What the rewrite does, all of it only OUTSIDE quotes unless stated:
      * separators (`;`, `|`, `&`, `&&`, `||`) and closing `)` / `}` get
        whitespace around them; a newline becomes `;`; backslash-newline goes;
      * a redirection (`>out`, `2>&1`, `&>/dev/null`, `<in`, `<<<word`) is
        removed together with its fd number and its target word, so its `&` is
        never taken for a separator and its target never for an argument;
      * a heredoc body is removed, unless a shell reads it (then it is lifted);
      * `$( ... )` and backticks, also inside double quotes, are lifted, and
        the word they sit in keeps their text as ONE token;
      * a live `$` / backtick is replaced by its marker.
    """

    def __init__(self, command: str) -> None:
        self.text = command.translate(_STRIP_MARKERS)
        self.lifted: list[str] = []
        self.dropped: list[tuple[int, int]] = []  # heredoc bodies, as text spans
        self.unbalanced = False  # a quote or substitution was still open at the end
        # (delimiter, strip leading tabs, pipeline of the operator, body is expanded)
        self._pending_heredocs: list[tuple[str, bool, int, bool]] = []
        self._shell_pipelines: set[int] = set()
        self._pipelines = 0
        self._substitution_depth = 0
        # The command line itself, cut at each `&&` OPERATOR (never at a quoted
        # or escaped `&&`, never inside a substitution or a heredoc body).
        self.and_segment_texts: list[str] = []
        self._next_scan_is_the_command_line = False

    def run(self) -> str:
        self._next_scan_is_the_command_line = True
        return self._scan(0, len(self.text), None)[0]

    def text_without_heredoc_bodies(self) -> str:
        """The original text minus every heredoc body that is only data."""
        pieces: list[str] = []
        cursor = 0
        for start, end in sorted(self.dropped):
            pieces.append(self.text[cursor:start])
            cursor = end
        pieces.append(self.text[cursor:])
        return "".join(pieces)

    def _scan(self, start: int, end: int, closer: str | None) -> tuple[str, int]:
        """Rewrite text[start:end]; return (rewritten text, index after it).

        *closer* is `)` or a backtick when this is the body of a substitution:
        the scan then stops at the matching closer instead of at *end*.
        """
        text = self.text
        out: list[str] = []
        word: list[str] = []  # pieces of the word being read, to recognise a shell or an fd
        word_started = False
        word_out_start = 0
        drop = _KEEP
        in_single = False
        in_double = False
        paren_depth = 0
        self._pipelines += 1
        pipeline = self._pipelines
        # Only the scan run() starts is the command line; every nested scan (a
        # substitution body, a heredoc fed to a shell) is a command of its own.
        is_command_line = self._next_scan_is_the_command_line
        self._next_scan_is_the_command_line = False
        and_operator_positions: list[int] = []  # indexes into `out`

        def emit(piece: str) -> None:
            if drop == _KEEP:
                out.append(piece)

        def start_word() -> None:
            nonlocal word_started, word_out_start, drop
            if not word_started:
                word_started = True
                word_out_start = len(out)
                if drop == _DROP_NEXT_WORD:
                    drop = _DROP_THIS_WORD

        def take(piece: str) -> None:
            start_word()
            word.append(piece)
            emit(piece)

        def end_word(at_command_boundary: bool) -> None:
            nonlocal word_started, drop
            if word_started:
                if drop == _KEEP and "".join(word).rsplit("/", 1)[-1] in _HEREDOC_SHELLS:
                    self._shell_pipelines.add(pipeline)
                word.clear()
                word_started = False
                drop = _KEEP
            elif at_command_boundary:
                drop = _KEEP  # a redirection with no target word

        def expand(at: int) -> int:
            """Handle the `$` or backtick at *at*; return the index to resume from.

            Only ever called for one the shell will act on: outside quotes or
            inside double quotes, and not backslash-escaped.

            A plain `$` (a variable) becomes its marker. A command substitution
            (`$( ... )`, backticks) has its body scanned as a command of its own
            and lifted; in place it leaves its whole text as part of the current
            word, so `-C $(pwd)` is one value and `x=$(cmd)` one word.
            """
            # Arithmetic (`$(( ... ))`, `$[ ... ]`) is not a command: nothing in
            # it runs, and its `<<` is a shift, not a heredoc. `$((` counts as
            # arithmetic only when its parentheses close with `))`; otherwise
            # it is a substitution whose body starts with a subshell.
            arithmetic_end = -1
            if text.startswith("$[", at, end):
                arithmetic_end = self._matching_close(at + 2, end, "[]", 1)
            elif text.startswith("$((", at, end):
                candidate = self._matching_close(at + 3, end, "()", 2)
                if candidate != -1 and text.startswith("))", candidate - 2):
                    arithmetic_end = candidate
            if arithmetic_end != -1:
                stop = arithmetic_end
                live = _LIVE_DOLLAR + text[at + 1:stop]
            elif text[at] == "$" and not text.startswith("(", at + 1, end):
                take(_LIVE_DOLLAR)
                return at + 1
            elif text[at] == "$":
                self._substitution_depth += 1
                body, stop = self._scan(at + 2, end, ")")
                self._substitution_depth -= 1
                self.lifted.append(body)
                live = _LIVE_DOLLAR + text[at + 1:stop]
            else:
                body, stop = self._scan(at + 1, end, "`")
                self.lifted.append(body)
                live = text[at:stop].replace("`", _LIVE_BACKTICK)
            if in_double:
                # Still inside the caller's double quotes: keep it there.
                take(live.replace("\\", "\\\\").replace('"', '\\"'))
            else:
                take("'" + live.replace("'", "'\"'\"'") + "'")
            return stop

        def redirect(at: int) -> int:
            """Remove the redirection operator at *at*; return the index after it."""
            nonlocal word_started, drop
            cursor = at + 1 if text[at] == "&" else at  # `&>` and `&>>`
            if word_started and drop == _KEEP and "".join(word).isdigit():
                # `2>`: the digits glued in front are the fd, not an argument.
                del out[word_out_start:]
                word.clear()
                word_started = False
            else:
                end_word(True)
            operator = text[cursor]
            cursor += 1
            if operator == "<" and text.startswith("<", cursor, end):
                if text.startswith("<", cursor + 1, end):
                    cursor += 2  # `<<<` here-string: its word is a target like any other
                else:
                    # `<<` / `<<-` heredoc: remember the delimiter; the body is
                    # stepped over when the scan reaches the end of this line.
                    cursor += 1
                    strip_tabs = text.startswith("-", cursor, end)
                    delimiter_start = cursor + strip_tabs
                    delimiter, cursor = self._heredoc_delimiter(delimiter_start, end)
                    # Any quoting of the delimiter (`'EOF'`, `"EOF"`, `\EOF`)
                    # switches expansion off for the whole body.
                    written = text[delimiter_start:cursor]
                    expands = not any(quoting in written for quoting in "'\"\\")
                    if delimiter:
                        self._pending_heredocs.append((delimiter, strip_tabs, pipeline, expands))
                    emit(" ")
                    return cursor
            elif cursor < end and text[cursor] in (">&|" if operator == ">" else "&>"):
                cursor += 1  # `>>`, `>&`, `>|`, `<&`, `<>`
            emit(" ")
            drop = _DROP_NEXT_WORD
            return cursor

        index = start
        while index < end:
            char = text[index]
            if in_single:
                close = text.find("'", index, end)
                stop = end if close == -1 else close
                if stop > index:
                    take(text[index:stop])
                if close == -1:
                    index = end
                    break
                emit("'")
                in_single = False
                index = close + 1
                continue
            if in_double:
                if char == '"':
                    emit(char)
                    in_double = False
                    index += 1
                elif char == "\\" and index + 1 < end:
                    take(text[index:index + 2])
                    index += 2
                elif char == "$" or char == "`":
                    index = expand(index)
                else:
                    run = _DOUBLE_QUOTED_RUN_RE.match(text, index, end)
                    take(run.group() if run else char)  # no run: a lone trailing backslash
                    index = run.end() if run else index + 1
                continue
            # Unquoted (normal) state.
            if char == "\\":
                if text.startswith("\n", index + 1, end):
                    # Backslash-newline is a line continuation: the shell drops both
                    # characters and reads the next line as part of this command.
                    index += 2
                    continue
                # Escaped char — kept verbatim so an escaped `;`/`&`/`$` is not
                # treated as shell syntax and a shlex escape (`c\d`) is preserved.
                take(text[index:min(index + 2, end)])
                index += 2
                continue
            if char == "\n":
                # An unquoted newline ends the command exactly as `;` does. shlex
                # would swallow it as plain whitespace and hide the next line's
                # command from every gate, so it is emitted as a `;` token.
                end_word(True)
                emit(" ; ")
                index += 1
                self._pipelines += 1
                pipeline = self._pipelines
                if self._pending_heredocs:
                    index = self._consume_heredoc_bodies(index, end)
                continue
            if char == "'" or char == '"':
                start_word()
                emit(char)
                in_single = char == "'"
                in_double = char == '"'
                index += 1
                continue
            if char == "$" or char == "`":
                if char == closer:
                    end_word(True)
                    return "".join(out), index + 1
                index = expand(index)
                continue
            if char in "<>" or (char == "&" and text.startswith(">", index + 1, end)):
                if char != "&" and text.startswith("(", index + 1, end):
                    # Process substitution `<(cmd)`: the opener stays glued to the
                    # command word, where _is_git_token recognises it. As the
                    # target of a redirection (`done < <(cmd)`) it is still a
                    # command that runs, so it is kept, not dropped as a file name.
                    if drop == _DROP_NEXT_WORD:
                        drop = _KEEP
                    take(char)
                    index += 1
                    continue
                index = redirect(index)
                continue
            if char in _GLUED_SEP_CHARS:
                run_end = index + 1
                while (
                    run_end < end
                    and text[run_end] in _GLUED_SEP_CHARS
                    and not (text[run_end] == "&" and text.startswith(">", run_end + 1, end))
                ):
                    run_end += 1
                separator = text[index:run_end]
                end_word(True)  # also resets `drop`, so the emit below always appends
                if is_command_line and separator == "&&":
                    and_operator_positions.append(len(out))
                emit(" " + separator + " ")
                if separator not in ("|", "|&"):
                    self._pipelines += 1
                    pipeline = self._pipelines
                index = run_end
                continue
            if char == "(":
                if not word_started and text.startswith("(", index + 1, end):
                    # `(( ... ))` as a command is arithmetic: nothing in it runs
                    # and its `<<` is a shift, so it is stepped over whole. When
                    # the parentheses do not close with `))` it is two nested
                    # subshells instead, and is scanned as commands.
                    arithmetic_end = self._matching_close(index + 2, end, "()", 2)
                    if arithmetic_end != -1 and text.startswith("))", arithmetic_end - 2):
                        emit(" ")
                        index = arithmetic_end
                        continue
                if closer == ")":
                    paren_depth += 1
                take(char)
                index += 1
                continue
            if char in _CLOSING_GROUP_CHARS:
                if char == ")" and closer == ")":
                    if paren_depth == 0:
                        end_word(True)
                        return "".join(out), index + 1
                    paren_depth -= 1
                end_word(True)
                emit(" " + char + " ")
                index += 1
                continue
            if char == "#" and not word_started:
                # A `#` that starts a word begins a comment: the shell ignores
                # the rest of the line, so its quotes, `<<`, `>` and `$(` are
                # not syntax. A `#` inside a word (`a#b`, `$#`) is not one.
                newline = text.find("\n", index, end)
                comment_end = end if newline == -1 else newline
                if closer == "`":
                    # Inside backticks the closing backtick ends the comment too.
                    backtick = text.find("`", index, comment_end)
                    if backtick != -1:
                        comment_end = backtick
                index = comment_end
                continue
            run = _PLAIN_RUN_RE.match(text, index, end)
            if run:
                take(run.group())
                index = run.end()
                continue
            if char.isspace():
                end_word(False)
                emit(char)
            else:
                take(char)  # an opening `{`
            index += 1
        end_word(True)
        if in_single or in_double or closer is not None:
            self.unbalanced = True
        if is_command_line:
            segment_start = 0
            for position in (*and_operator_positions, len(out)):
                self.and_segment_texts.append("".join(out[segment_start:position]))
                segment_start = position + 1  # step over the ` && ` piece itself
        return "".join(out), end

    def _matching_close(self, index: int, end: int, brackets: str, depth: int) -> int:
        """Return the index just after the bracket that closes *depth* open ones.

        *brackets* is the pair to count, `()` or `[]`; the scan starts at
        *index* with *depth* of them already open. Returns -1 when the text
        runs out first. Used only for arithmetic, where nothing is quoted.
        """
        text = self.text
        opener, closer = brackets
        while index < end:
            char = text[index]
            if char == opener:
                depth += 1
            elif char == closer:
                depth -= 1
                if depth == 0:
                    return index + 1
            index += 1
        return -1

    def _lift_substitutions_in_body(self, start: int, end: int) -> None:
        """Scan the `$( ... )` and backtick bodies inside an expanding heredoc body.

        With an UNQUOTED delimiter (`<<EOF`) the body text[start:end] is data,
        but the shell still runs the command substitutions in it. Quotes mean
        nothing in a heredoc body, so its apostrophes are plain text and only a
        backslash makes a `$(` or a backtick literal. Arithmetic runs nothing.

        A substitution left open by the body's own prose is not the command's
        parse failure, so the unbalanced flag is put back afterwards.
        """
        text = self.text
        unbalanced_before = self.unbalanced
        index = start
        while index < end:
            found = _HEREDOC_LIVE_RE.search(text, index, end)
            if found is None:
                break
            opener = found.group()
            if opener.startswith("\\"):
                index = found.end()  # an escaped character, whatever it is
                continue
            if opener == "`":
                body, index = self._scan(found.end(), end, "`")
            else:
                if text.startswith("$((", found.start(), end):
                    arithmetic_end = self._matching_close(found.start() + 3, end, "()", 2)
                    if arithmetic_end != -1 and text.startswith("))", arithmetic_end - 2):
                        index = arithmetic_end
                        continue
                self._substitution_depth += 1
                body, index = self._scan(found.end(), end, ")")
                self._substitution_depth -= 1
            self.lifted.append(body)
        self.unbalanced = unbalanced_before

    def _heredoc_delimiter(self, index: int, end: int) -> tuple[str, int]:
        """Read the delimiter word after `<<` / `<<-`; return (its text, index after it).

        The delimiter may be bare, quoted either way, or backslash-escaped
        (`EOF`, `'EOF'`, `"EOF"`, `\\EOF`); its quotes are not part of it.
        """
        text = self.text
        while index < end and text[index] in " \t":
            index += 1
        chars: list[str] = []
        while index < end:
            char = text[index]
            if char in "'\"":
                close = text.find(char, index + 1, end)
                if close == -1:
                    break
                chars.append(text[index + 1:close])
                index = close + 1
            elif char == "\\" and index + 1 < end:
                chars.append(text[index + 1])
                index += 2
            elif char.isspace() or char in ";|&<>()":
                break
            else:
                chars.append(char)
                index += 1
        return "".join(chars), index

    def _consume_heredoc_bodies(self, index: int, end: int) -> int:
        """Step over the body of every pending heredoc; return the index after them.

        *index* is the start of the line after the one carrying the operators.
        A body runs to the line that is exactly its delimiter (leading tabs
        ignored for `<<-`), or to *end* when there is none. Inside `$( ... )`
        a line `DELIM)` also ends it, as bash accepts. The body is dropped,
        unless a shell on the operator's pipeline reads it: then it is commands.
        """
        text = self.text
        pending, self._pending_heredocs = self._pending_heredocs, []
        for delimiter, strip_tabs, pipeline, expands in pending:
            body_start = index
            body_end = resume = end
            line_start = index
            while line_start < end:
                newline = text.find("\n", line_start, end)
                line_end = end if newline == -1 else newline
                line = text[line_start:line_end]
                content = line.lstrip("\t") if strip_tabs else line
                if content == delimiter:
                    body_end = line_start
                    resume = min(line_end + 1, end)
                    break
                if self._substitution_depth and content.startswith(delimiter + ")"):
                    body_end = line_start
                    resume = line_end - (len(content) - len(delimiter))
                    break
                line_start = line_end + 1
            if pipeline in self._shell_pipelines:
                self.lifted.append(self._scan(body_start, body_end, None)[0])
            else:
                self.dropped.append((body_start, resume))
                if expands:
                    self._lift_substitutions_in_body(body_start, body_end)
            index = resume
        return index


class _Scanned(NamedTuple):
    """What one scan of a command line produced."""

    marked_tokens: tuple[str, ...]  # live `$` / backtick still as markers
    tokens: tuple[str, ...]
    parsed: bool  # False: a quote was unbalanced, some tokens are a whitespace split
    normalized: str
    without_heredoc_bodies: str
    # How many of the tokens belong to the command line itself. The tokens
    # after them come from commands lifted out of it (substitution bodies,
    # heredocs fed to a shell), whose place in the order of execution is not
    # known. 0 (the default, and the fallback scan) claims no order at all.
    outer_token_count: int = 0
    # The command line itself (no lifted commands), still shlex-ready text with
    # live markers, cut at each `&&` operator. Empty for the fallback scan.
    and_segment_texts: tuple[str, ...] = ()


@functools.lru_cache(maxsize=8)
def _scan_command(command: str) -> _Scanned:
    """Scan and tokenize *command* once; every gate reads the same result.

    Cached because one hook run asks for the tokens of the same command string
    many times. The result is immutable; callers copy the tuples into lists.
    *command* must be a str (callers check before calling: the cache would
    raise on an unhashable value).

    Never raises: on any scan bug it degrades to a whitespace split marked as
    not parsed, so the hook that imports this module cannot be block-closed by
    a tokeniser bug and the fail-closed staging rule still sees the text.
    """
    try:
        scan = _ShellScan(command)
        outer = scan.run()
        pieces = [outer, *scan.lifted]
        parsed = not scan.unbalanced
        marked: list[str] = []
        outer_token_count = 0
        for position, piece in enumerate(pieces):
            if position:
                marked.append(";")
            try:
                marked.extend(shlex.split(piece))
            except ValueError:
                marked.extend(piece.split())
                parsed = False
            if position == 0:
                outer_token_count = len(marked)
        return _Scanned(
            marked_tokens=tuple(marked),
            tokens=tuple(token.translate(_UNMARK_LIVE) for token in marked),
            parsed=parsed,
            normalized=" ; ".join(pieces).translate(_UNMARK_LIVE),
            without_heredoc_bodies=scan.text_without_heredoc_bodies(),
            outer_token_count=outer_token_count,
            and_segment_texts=tuple(scan.and_segment_texts),
        )
    except Exception:  # noqa: BLE001 — tokeniser fail-safe, see the docstring.
        tokens = tuple(command.split())
        return _Scanned(tokens, tokens, False, command, command)


def _split_glued_separators(command: str) -> str:
    """Insert whitespace around UNQUOTED shell separators/closing groupers.

    shlex leaves a separator glued to an adjacent word when no whitespace
    surrounds it (`git add f&&git commit` -> ['add', 'f&&git', 'commit'],
    `git commit; echo` -> ['commit;', 'echo'], `(cd /r && git commit)` ->
    [..., 'commit)']), which hides the second command from the git parser and the
    cd-path resolver. This pass rewrites such runs of `;`, `|`, `&` (covering
    `;`, `|`, `&`, `&&`, `||`) and each closing `)`/`}` with surrounding
    whitespace, so `shlex.split` then yields them as standalone tokens.

    Quote- and escape-aware: a separator inside single/double quotes (or one that
    is backslash-escaped) is left untouched, so a quoted commit message such as
    -m "a;b && c" keeps its `;`/`&&` as literal message text, not a split, and a
    conventional-commit scope like -m "fix(x): y" keeps its parens intact.

    The rewriting itself is _ShellScan's: redirections and data heredoc bodies
    are gone from the result, and a command that runs inside the line (a
    substitution body, a heredoc fed to a shell) follows it after a ` ; `.

    Never raises: returns the original command on any unexpected input, so the
    hook that imports this module cannot be block-closed by a tokeniser bug.
    """
    if not isinstance(command, str):
        return command
    return _scan_command(command).normalized


def _tokenize(command: str) -> list[str]:
    """Split *command* into shell tokens, degrading to a whitespace split.

    Unbalanced quotes make shlex raise ValueError. These parsers run inside a
    hook that blocks closed on an exception, so a malformed command must still
    produce tokens rather than propagate.

    Glued shell separators (`f&&git`, `commit;`) and closing groupers (`commit)`)
    are normalised via _split_glued_separators FIRST — quote-aware, so a
    separator inside a quoted message is left intact — so the downstream head
    anchoring, subcommand matching and cd-path resolution all see clean tokens.

    The isinstance check is not decoration: `shlex.split(None)` does not raise,
    it READS STDIN, which would hang the PreToolUse hook and freeze the session.
    That check, and the split itself, live in tokenize_checked; a caller that
    must know whether shlex succeeded calls it directly.
    """
    return tokenize_checked(command)[0]


def tokenize_checked(command: str) -> tuple[list[str], bool]:
    """Tokenize *command* and say whether the tokens can be trusted.

    Returns ``(tokens, ok)``. ``ok`` is False when shlex could not parse the
    command (an unbalanced quote) and the tokens are only a whitespace split:
    a quote character is then still stuck to a word (`".env`), so a check that
    compares tokens to file names or flags can miss what the shell will run.
    A non-string command gives ``([], False)``.

    The scan behind it is cached per command string; the list returned is a
    fresh copy every time, so a caller may change it freely.

    Never raises.
    """
    if not isinstance(command, str):
        return [], False  # checked BEFORE the cache: an unhashable value would raise there
    scanned = _scan_command(command)
    return list(scanned.tokens), scanned.parsed


def and_segments(command: str) -> tuple[list[list[str]], bool]:
    """Tokens of the command line itself, split at each real `&&` operator.

    Returns ``(segments, ok)``; each segment is the list of tokens between two
    `&&` operators (other separators, `;` `|` `||` `&`, stay in it as tokens).
    tokenize_checked cannot give this: shlex strips quotes, so a quoted or
    escaped `&&` (`echo '&&' x`, `echo \\&\\& x`) comes out as the same token as
    the operator. Here the cut is made by the scan, where the difference is
    still known, so such a word stays an argument inside its segment.

    Only the command line is returned. A command that runs inside it (a
    `$( ... )` or backtick body, a heredoc fed to a shell) is a command of its
    own: its `&&` does not cut the line, and its tokens are not in any segment
    (the substitution stays one token, as in tokenize_checked).

    ``ok`` is False, with no segments, when the command is not a string or
    could not be parsed (an unbalanced quote or substitution).

    Never raises.
    """
    if not isinstance(command, str):
        return [], False  # checked BEFORE the cache: an unhashable value would raise there
    scanned = _scan_command(command)
    if not scanned.parsed:
        return [], False
    segments: list[list[str]] = []
    for text in scanned.and_segment_texts:
        try:
            marked = shlex.split(text)
        except ValueError:
            return [], False
        segments.append([token.translate(_UNMARK_LIVE) for token in marked])
    return segments, True


def git_parse_failed(command: str) -> bool:
    """True iff *command* is text that shlex could not tokenize (unbalanced quote).

    Never raises — a non-string command is not a parse failure, it is no command.
    """
    return isinstance(command, str) and not tokenize_checked(command)[1]


# Characters that end one shell command; `git` and `add` on opposite sides of
# one belong to different commands.
_COMMAND_BREAK_RE = re.compile(r"[|;&\n]")
_GIT_WORD_RE = re.compile(r"\bgit\b")
_STAGING_WORD_RE = re.compile(r"\b(?:add|stage)\b")


def mentions_git_staging(command: str) -> bool:
    """True iff the raw text has `git` followed by `add`/`stage` in one command.

    For commands that could NOT be tokenized: with no reliable tokens, the only
    safe question left is whether the text looks like a staging command at all.
    Same language as the regex ``\\bgit\\b[^|;&\\n]*\\b(add|stage)\\b``, but
    checked one separator-delimited piece at a time so the cost stays linear
    (the single regex re-scans the rest of the line from every `git`).

    A heredoc body that is only data (`cat <<EOF ... EOF`) is left out of the
    text first: prose or a script that mentions `git add` is not a command.

    Never raises — returns False on a non-string command.
    """
    if not isinstance(command, str):
        return False
    for piece in _COMMAND_BREAK_RE.split(_scan_command(command).without_heredoc_bodies):
        git_word = _GIT_WORD_RE.search(piece)
        if git_word and _STAGING_WORD_RE.search(piece, git_word.end()):
            return True
    return False


def _parse_invocations(tokens: list[str]) -> list[dict]:
    """Split *tokens* into one record per git invocation.

    Each record is ``{"globals": [(option, value)], "subcommand": str | None,
    "args": [str]}``. Both git_invocations and git_global_target_dir read these
    records, so the option grammar is written once rather than twice.

    A `git` token only starts a record when it is in command-HEAD position
    (see _git_token_is_head): a git token in argument position — `echo git
    commit`, `grep git commit f`, `ls # git commit` — is skipped, so a textual
    mention of a git command never trips the gates (TRK-048 / TRK-139).

    The arg scan ends at a git-looking token as well as at a shell separator,
    because a separator does not always survive tokenisation: shlex renders
    `git add f; git commit -m x` as [..., 'f;', 'git', 'commit', ...], and
    without that stop the trailing commit would be absorbed as an argument and
    escape the gate. The cost is that a positional ARGUMENT ending in /git also
    ends the scan, which over-reports rather than under-reports — the only
    direction a security gate may err.
    """
    records = []
    index = 0
    total = len(tokens)
    heads = _segment_heads(tokens)
    while index < total:
        if not _is_git_token(tokens[index]):
            index += 1
            continue
        prev = tokens[index - 1] if index > 0 else None
        opener = _glued_opener(tokens[index])
        is_head = (
            _git_token_is_head(prev, heads[index])
            or _follows_condition_keyword(tokens, index)
            or _follows_first_word_wrapper(tokens, index)
        )
        if not opener and not is_head:
            # A git token in argument position (`echo git commit`, `grep git
            # commit f`, `grep -e git commit f`, `ls # git commit`) is NOT an
            # invocation — skip it so the gates never fire on a mere textual
            # mention (TRK-048 / TRK-139). The segment head (`grep`/`echo`) is
            # not an exec-wrapper, so the dash-option predecessor `-e` does not
            # promote git to head. A git token with a glued opener (`$(git`) is
            # never skipped: the opener starts a command wherever it appears.
            index += 1
            continue
        head_index = index  # token position of this invocation's `git` (TRK-139 Fix C)
        index += 1
        # A backtick-opened invocation ends at the token carrying the closing
        # backtick, which shlex leaves glued on (`` `git add .env` `` ends in
        # the token `` .env` ``). The backtick is stripped so the argument is
        # read as the path it is, and the scan stops there.
        closes_on_backtick = "`" in opener
        closed = False

        globals_seen: list[tuple[str, str | None]] = []
        subcommand = None
        while index < total:
            token = tokens[index]
            if token in _SHELL_SEPARATORS or _is_git_token(token):
                break
            if closes_on_backtick and token.endswith("`"):
                last_word = token.rstrip("`")
                if last_word and not last_word.startswith("-"):
                    subcommand = last_word
                closed = True
                index += 1
                break
            if token in GIT_GLOBAL_OPTS_WITH_VALUE:
                # Separate-value form: `-C /abs`, `--work-tree /abs`.
                value = tokens[index + 1] if index + 1 < total else None
                globals_seen.append((token, value))
                index += 2
                continue
            option_name, separator, attached_value = token.partition("=")
            if (
                token.startswith("--")
                and separator
                and option_name in GIT_GLOBAL_OPTS_WITH_VALUE
            ):
                # Attached-value form: `--git-dir=/abs/.git`.
                globals_seen.append((option_name, attached_value))
                index += 1
                continue
            if token in GIT_GLOBAL_FLAGS or token.startswith("-"):
                # An UNRECOGNISED option is skipped as a flag, never as a
                # value-taker. Consuming the next token on a guess could step
                # over the real subcommand and hide a commit from the gate.
                index += 1
                continue
            subcommand = token
            index += 1
            break

        args = []
        while index < total and not closed:
            token = tokens[index]
            if token in _SHELL_SEPARATORS:
                break
            if _is_git_token(token):
                if _is_glued_opener_git_token(token):
                    # `git add (git ls-files -m)`: the glued-opener git token
                    # starts its own invocation (the next record), and it also
                    # stays in this one's args, so the outer command does not
                    # look as if it had no argument there.
                    args.append(token)
                break
            if closes_on_backtick and token.endswith("`"):
                last_word = token.rstrip("`")
                if last_word:
                    args.append(last_word)
                index += 1
                break
            args.append(token)
            index += 1

        records.append(
            {"globals": globals_seen, "subcommand": subcommand, "args": args,
             "head_index": head_index}
        )
    return records


def git_invocations(command: str) -> list[tuple[str, list[str]]]:
    """Return (subcommand, remaining args) for EVERY git invocation in *command*.

    A chain such as `git add f && git -C /abs commit -m x` yields both
    ``('add', ['f'])`` and ``('commit', ['-m', 'x'])``: callers gate on a
    commit anywhere in the chain, not only on the first invocation.

    Never raises — returns [] on any parse failure.
    """
    try:
        return [
            (record["subcommand"], record["args"])
            for record in _parse_invocations(_tokenize(command))
            if record["subcommand"] is not None
        ]
    except Exception:  # noqa: BLE001 — GUARANTEED fail-safe: git-safety-guard imports this module and BLOCKS CLOSED on an uncaught exception, so a parse bug here would deny every Bash call in every session. A specific exception tuple cannot cover an unforeseen input shape (a non-str command reaches shlex as AttributeError, not ValueError); [] degrades to "no git command detected", the only failure mode that keeps the session usable.
        return []


def git_subcommands(command: str) -> set[str]:
    """Return the set of git subcommands invoked anywhere in *command*.

    Never raises — returns an empty set on any parse failure.
    """
    return {subcommand for subcommand, _args in git_invocations(command)}


def has_git_subcommand(command: str, *names: str) -> bool:
    """True iff *command* invokes any of the git subcommands in *names*.

    Never raises — returns False on any parse failure.
    """
    return bool(git_subcommands(command) & set(names))


def git_global_target_dir(command: str) -> str | None:
    """Return the directory a git global option targets, or None if there is none.

    Precedence: the first `-C`, else the first `--work-tree`, else the first
    `--git-dir` (whose trailing `.git` segment is stripped to give the worktree
    root). Both the `-C <path>` and `--git-dir=<path>` spellings are handled.

    When a chain carries two different targets the FIRST wins; reconciling
    divergent targets across a compound is TRK-137 territory, not this helper's.

    Never raises — returns None on any parse failure.
    """
    try:
        records = _parse_invocations(_tokenize(command))
        seen = [pair for record in records for pair in record["globals"]]
        for option in ("-C", "--work-tree", "--git-dir"):
            for option_name, value in seen:
                if option_name != option or not value:
                    continue
                if option == "--git-dir":
                    git_dir = Path(value)
                    return str(git_dir.parent) if git_dir.name == ".git" else value
                return value
        return None
    except Exception:  # noqa: BLE001 — GUARANTEED fail-safe, same contract as git_invocations: this module is imported by a hook that blocks closed on an uncaught exception. None degrades to "no global target", which returns callers to the pre-existing cd/cwd answer.
        return None


def extract_cd_target(command: str) -> str | None:
    """Extract the directory from a leading `cd <path>` in a bash command.

    The harness runs git as `cd /abs/path && git commit ...`; that `cd` only
    affects the command subshell, not the hook process, so a hook that wants the
    real target directory must parse it back out of the command string.

    Handles `cd "x"`, `cd 'x'`, `cd x`, and `cd x && git ...`. Returns the path
    string, or None if there is no leading `cd`.
    """
    match = re.match(r'\s*cd\s+("([^"]*)"|\'([^\']*)\'|([^\s&|;]+))', command)
    if not match:
        return None
    # Whichever capture group matched the quoted or bare path.
    return match.group(2) or match.group(3) or match.group(4)


def resolve_repo_root(directory: str) -> str | None:
    """Resolve a directory to its git repo root via rev-parse --show-toplevel.

    Returns the absolute repo-root path, or None if `directory` is not inside a
    git repository (or git is unavailable).
    """
    try:
        result = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=3,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    if result.returncode != 0:
        return None
    root = result.stdout.strip()
    return root or None


def resolve_command_target_dir(command: str) -> str:
    """Resolve the directory a bash command actually targets.

    A leading `cd <path>` sets the base directory (the command runs in a
    subshell, so that `cd` never reaches the hook process); a git global option
    such as `-C` then applies RELATIVE TO THAT BASE. With neither, the base is
    the hook process cwd. The result is a candidate directory; callers may
    further resolve it to a git repo root via resolve_repo_root.

    Never raises — any failure in the git-option step degrades to the plain
    `cd`/cwd answer this function returned before `-C` was understood.
    """
    cd_target = extract_cd_target(command)
    if cd_target is None:
        base_path = Path(os.getcwd())
    else:
        base_path = Path(cd_target).expanduser()
        if not base_path.is_absolute():
            base_path = Path(os.getcwd()) / base_path

    try:
        global_dir = git_global_target_dir(command)
        if global_dir is None:
            return str(base_path)
        global_path = Path(global_dir).expanduser()
        if not global_path.is_absolute():
            global_path = base_path / global_path
        return str(global_path)
    except (OSError, RuntimeError, ValueError):
        # Path() rejects NUL bytes and expanduser() fails with no resolvable
        # home; either way, fall back to the pre-existing cd/cwd result.
        return str(base_path)


def _carries_chdir_option(token: str) -> bool:
    """True iff *token* is a directory-change option (`--chdir[=...]` / `-C`)."""
    return token == "--chdir" or token.startswith("--chdir=") or token == "-C"


def _find_dir_change_ops(tokens: list[str]) -> list[dict]:
    """Return one record per directory-change op in *tokens*.

    A record is ``{"kind": str, "path": str | None, "leading": bool,
    "index": int}``. The kinds are the plain builtins (`cd`/`pushd`/`popd`/
    `chdir`) and ``"wrapper-chdir"`` for an env/command wrapper carrying
    `--chdir`/`-C`. ``index`` is the op's token position, which
    resolve_branch_check_target uses to ignore a dir-change that lands AFTER the
    last gated git op (TRK-139 Fix C). Only HEAD-position tokens are considered
    (reusing _git_token_is_head's boundary logic), so a directory name that
    merely appears as an argument is not mistaken for a `cd`.
    """
    ops: list[dict] = []
    total = len(tokens)
    for index, token in enumerate(tokens):
        prev = tokens[index - 1] if index > 0 else None
        if not _git_token_is_head(prev) and not _follows_condition_keyword(tokens, index):
            continue
        if token in _DIR_CHANGE_COMMANDS:
            path = None
            if index + 1 < total:
                nxt = tokens[index + 1]
                if nxt not in _SHELL_SEPARATORS and not (nxt and nxt[-1] in ";&|"):
                    path = nxt
            ops.append({"kind": token, "path": path, "leading": index == 0,
                        "index": index})
        elif token in _CHDIR_WRAPPERS:
            # Scan the wrapper's own tokens (assignments/options) up to its wrapped
            # command or the next separator; a --chdir/-C among them is a chdir op.
            scan = index + 1
            while scan < total:
                inner = tokens[scan]
                if inner in _SHELL_SEPARATORS or (inner and inner[-1] in ";&|"):
                    break
                if _carries_chdir_option(inner):
                    ops.append({"kind": "wrapper-chdir", "path": None,
                                "leading": index == 0, "index": index})
                    break
                if not inner.startswith("-") and not _ASSIGN_RE.match(inner):
                    break  # reached the wrapped command word
                scan += 1
    return ops


def _is_clean_absolute(path: str) -> bool:
    """True iff *path* is absolute and free of a NUL byte (safe to shell out)."""
    if "\x00" in path:
        return False
    return Path(path).is_absolute()


def _apply_relative_global(base: str, global_dir: str | None) -> str:
    """Apply a RELATIVE global target to *base*, or return *base* if there is none.

    An absolute global_dir is returned as-is (defensive; rule 1 handles absolute
    globals before this is reached).
    """
    if global_dir is None:
        return base
    global_path = Path(global_dir)
    if global_path.is_absolute():
        return str(global_path)
    return str(Path(base) / global_path)


def _resolve_or_candidate(directory: str) -> str:
    """Canonicalise *directory* and resolve it to its git repo root, else return it.

    ``Path.resolve()`` runs BEFORE resolve_repo_root shells out, so an embedded
    NUL (ValueError) or a symlink loop (RuntimeError/OSError) is raised here and
    caught by resolve_branch_check_target's except clause rather than reaching
    subprocess, which does not catch a NUL in argv. A directory that is not inside
    a git repo is a concrete, unambiguous target — returned unchanged so the
    branch check runs against it directly.
    """
    canonical = str(Path(directory).resolve())
    root = resolve_repo_root(canonical)
    return root if root is not None else canonical


# Shell grouping / substitution characters. Their presence OUTSIDE quotes means
# the commit/push/merge can run in a subshell or a substitution whose cwd the
# safety guard can never confirm, so the branch gate must fail-safe block.
# `$(` is covered by `(`; `${...}` by `{`.
_GROUPING_SUBSTITUTION_CHARS = frozenset("(){}`")


def _has_unquoted_grouping_or_substitution(command: str) -> bool:
    """True iff *command* has a shell grouping/substitution char OUTSIDE quotes.

    Flags `(`, `)`, `{`, `}` and a backtick (so subshells `( ... )`, brace groups
    `{ ...; }`, command substitutions `$( ... )` / backticks, and `${...}`
    expansions all trip). This is the fail-safe trigger for resolve_branch_check_
    target: any such construct means the commit's cwd/repo is unknowable.

    QUOTE-AWARE by design, via a char-by-char state machine that tracks single-
    and double-quote spans and backslash escapes. This is the whole point: a
    conventional-commit message such as -m "fix(parser): tidy (again)" has
    literal parens INSIDE quotes and must NOT be flagged. A naive substring scan
    (`"(" in command`) would false-block every scoped conventional-commit
    message.

    Never raises: returns False on any unexpected input. A pathological input
    that somehow escapes this scan still reaches resolve_branch_check_target's
    own try/except, which fails safe to (None, True).
    """
    try:
        if not isinstance(command, str):
            return False
        in_single = False
        in_double = False
        index = 0
        length = len(command)
        while index < length:
            char = command[index]
            if in_single:
                if char == "'":
                    in_single = False
                index += 1
                continue
            if in_double:
                if char == "\\" and index + 1 < length:
                    index += 2
                    continue
                if char == '"':
                    in_double = False
                index += 1
                continue
            # Unquoted (normal) state.
            if char == "\\" and index + 1 < length:
                index += 2
                continue
            if char == "'":
                in_single = True
            elif char == '"':
                in_double = True
            elif char in _GROUPING_SUBSTITUTION_CHARS:
                return True
            index += 1
        return False
    except Exception:  # noqa: BLE001 — fail-safe: a scan bug degrades to "no grouping detected"; the downstream resolver rules are themselves fail-safe on ambiguity.
        return False


def resolve_branch_check_target(command: str) -> tuple[str | None, bool]:
    """Return (repo_root_or_candidate, ambiguous) for the branch gate. NEVER raises.

    ``ambiguous=True`` (paired with a None target) tells the caller to fail-safe
    block: the safety guard cannot confirm which repo/branch a commit, merge,
    rebase, pull or push in *command* targets. A grouping/substitution construct
    outside quotes is ambiguous, and so is a `-C` / `--git-dir` / `--work-tree`
    value the shell produces at run time (`-C "$(pwd)"`), quoted or not. Clean resolution is a WHITELIST of three shapes, checked
    in order; every other shape is ambiguous.

    1. An ABSOLUTE git global target (`git -C /abs`, `--git-dir=/abs/.git`, ...)
       is cwd-independent and dominates any cd/pushd — target = that path.
    2. NO directory-change op present — base = the hook process cwd; a relative
       global target applies to it.
    3. EXACTLY ONE directory-change op, a LEADING `cd` with an ABSOLUTE path —
       base = that path; a relative global target applies to it. (Multiple git
       invocations in the chain do NOT make the cwd ambiguous.)

    Ambiguous otherwise: >1 dir-change op; a non-leading `cd`; any
    pushd/popd/chdir; an env/command wrapper carrying --chdir/-C; a single
    relative `cd`.

    Fail direction is ambiguous → block: the whole body is wrapped so any
    OSError/ValueError/RuntimeError (Path() raises ValueError on an embedded NUL,
    RuntimeError on a symlink-loop resolve()) returns (None, True) rather than
    propagating to git-safety-guard's block-closed top-level handler.
    """
    try:
        # Fix A (TRK-137 class): an UNQUOTED shell grouping/substitution
        # construct — a subshell `( ... )`, a brace group `{ ...; }`, a command
        # substitution `$( ... )` / backticks, or a `${...}` expansion — means the
        # commit can run in a subshell whose cwd shlex cannot expose to
        # _find_dir_change_ops. Fail-safe block BEFORE the clean-resolution rules;
        # quote-aware so a scoped conventional-commit message keeps resolving.
        if _has_unquoted_grouping_or_substitution(command):
            return (None, True)

        # A `-C` / `--git-dir` / `--work-tree` value the shell produces at run
        # time (`-C "$(pwd)"`, `-C "$PWD"`) names a repository the guard cannot
        # read. Resolved as a literal path it is a directory that does not
        # exist, which reads as "not on main" and lets the command through.
        if _global_target_is_live(command):
            return (None, True)

        tokens = _tokenize(command)
        ops = _find_dir_change_ops(tokens)
        global_dir = git_global_target_dir(command)

        # Fix C (TRK-139 own regression): a dir-change op positioned AFTER the
        # last gated git op (BRANCH_GATED_SUBCOMMANDS) cannot affect that op's cwd, so it
        # does not contribute to ambiguity. `git commit && cd /tmp` resolves the
        # cwd cleanly; `cd /A && cd /B && git commit` (both cds precede the
        # commit) stays ambiguous.
        records = _parse_invocations(tokens)
        gated_indices = [
            record["head_index"] for record in records
            if record.get("subcommand") in BRANCH_GATED_SUBCOMMANDS
        ]
        if gated_indices:
            last_gated_index = max(gated_indices)
            ops = [op for op in ops if op["index"] < last_gated_index]

        # Rule 1: an absolute global target dominates any cd/pushd.
        if global_dir is not None and _is_clean_absolute(global_dir):
            return (_resolve_or_candidate(global_dir), False)

        if not ops:
            # Rule 2: base = process cwd; a relative global target applies to it.
            candidate = _apply_relative_global(os.getcwd(), global_dir)
            return (_resolve_or_candidate(candidate), False)

        # At least one directory-change op is present.
        if len(ops) != 1:
            return (None, True)  # >1 chdir op — cannot confirm the landing dir
        op = ops[0]
        if op["kind"] != "cd" or not op["leading"]:
            return (None, True)  # pushd/popd/chdir/wrapper-chdir, or a non-leading cd
        cd_path = op["path"]
        if cd_path is None or not _is_clean_absolute(cd_path):
            return (None, True)  # a relative (or missing) cd target is ambiguous
        # Rule 3: single leading absolute cd; a relative global target applies to it.
        candidate = _apply_relative_global(cd_path, global_dir)
        return (_resolve_or_candidate(candidate), False)
    except (OSError, ValueError, RuntimeError):
        return (None, True)


def extract_git_command(command: str) -> str | None:
    """Extract the FIRST git subcommand from a bash command string.

    Returns the subcommand (commit, push, add, etc.) or None if the command
    invokes no git subcommand. Global options are skipped, so
    `git -C /abs commit` yields `commit` rather than `/abs`.
    """
    invocations = git_invocations(command)
    return invocations[0][0] if invocations else None


def is_protected_branch(branch: str | None = None, cwd: str | None = None) -> bool:
    """Check if the branch is main or master.

    If branch is None, detect the current branch via git, running in `cwd` if
    given (so callers can check the repo the command targets, not the hook
    process cwd).
    """
    if branch is None:
        try:
            cmd = ["git", "branch", "--show-current"]
            if cwd is not None:
                cmd = ["git", "-C", cwd, "branch", "--show-current"]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
            branch = result.stdout.strip()
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return False
    return branch in ("main", "master")


def extract_file_paths(command: str) -> list[str]:
    """Return the file paths named by every `git add`/`git stage` in *command*.

    Flags are left out; after a `--` every token is a path. Only the args of a
    staging invocation are read, so the args of a later command in the chain
    (`git add f && git commit -m x`) are not mistaken for staged paths.

    Never raises — returns [] when there is no readable staging command.
    """
    paths: list[str] = []
    for args in _invocation_args(command, _STAGING_SUBCOMMANDS):
        paths.extend(_split_flags_and_paths(args)[1])
    return paths


def is_broad_add(command: str) -> bool:
    """True iff some `git add`/`git stage` in *command* stages files nobody named.

    `-A`/`--all`, `-u`/`--update`, `--no-ignore-removal`, any abbreviation of
    those long options (`--al`, `--upd`; see _abbreviates), a short-flag
    cluster containing `A` or `u` (`-Av`), or a whole-tree pathspec (`.`, `./`,
    `*`, `:/`, `./.`, `..`). EVERY token of the invocation is checked,
    including those after `--`: a broad-looking token in a path position is
    rare enough that refusing it costs less than reading it wrong.

    Never raises — returns False when there is no readable staging command.
    """
    for args in _invocation_args(command, _STAGING_SUBCOMMANDS):
        for arg in args:
            if _names_whole_tree(arg):
                return True
            if arg.startswith("--"):
                name = arg.partition("=")[0]
                if any(_abbreviates(name, option) for option in _ADD_EVERYTHING_LONG_OPTS):
                    return True
            elif arg.startswith("-") and ("A" in arg or "u" in arg):
                return True
    return False


# --- what a staging command stages -----------------------------------------
#
# These helpers read EVERY git invocation in the command through
# git_invocations, so an `add` after `&&`, on a second line, or inside
# `( ... )` is judged exactly like a leading one.

# `git stage` is a built-in synonym for `git add`.
_STAGING_SUBCOMMANDS = frozenset({"add", "stage"})

# A closing grouper the tokenizer split off (`(git add f)` -> [..., 'f', ')']).
# It is shell syntax, not an argument of the git command before it.
_CLOSING_GROUP_TOKENS = frozenset({")", "}"})

# Pathspecs that name the whole tree (or everything under the current dir).
_BROAD_PATHSPECS = frozenset({".", "./", "*", ":/"})

# `git add` long options that stage files nobody named. `--no-ignore-removal`
# is another name for `--all`.
_ADD_EVERYTHING_LONG_OPTS = ("--all", "--update", "--no-ignore-removal")

# Options that hand git a file list the guard never sees.
_PATHSPEC_FILE_FLAGS = frozenset({"--pathspec-from-file", "--pathspec-file-nul"})

# Characters that make a staging path a pattern: the shell expands `*`, `?` and
# `{a,b}` when they are unquoted, and git expands `*` and `?` itself when they
# are quoted (a pathspec is a glob). `[` is left out: it is an ordinary
# character in the names of route files such as `app/[id]/page.tsx`.
_PATH_PATTERN_CHARS = frozenset("*?{")


def _abbreviates(name: str, option: str) -> bool:
    """True iff the long option *name* (no `=value`) may be git's spelling of *option*.

    git takes any unambiguous prefix of a long option (`--al` for `--all`,
    `--pathspec-from` for `--pathspec-from-file`). A prefix that fits several
    options counts as well: git refuses that one, so nothing is lost by
    refusing it here, and the guard needs no list of each subcommand's options
    to tell the two cases apart.
    """
    return len(name) > 2 and option.startswith(name)


def _is_file_list_option(name: str) -> bool:
    """True iff the long option *name* (no `=value`) hands git a file list."""
    return any(_abbreviates(name, flag) for flag in _PATHSPEC_FILE_FLAGS)


def _names_whole_tree(pathspec: str) -> bool:
    """True iff *pathspec* names the whole tree, or everything under a directory
    the guard did not see named: `.`, `./`, `*`, `:/`, and any path made only
    of dots and slashes (`./.`, `..`, `../`)."""
    return pathspec in _BROAD_PATHSPECS or (bool(pathspec) and not pathspec.strip("./"))


def _add_path_is_unreadable(marked_path: str) -> bool:
    """True iff one staging path does not name the file it stages: it is
    produced at run time (a live `$` or backtick), is a glob or a brace list,
    or is pathspec magic (`:(glob)...`, `:!x`, `:^x`, `:/x`).

    The exact whole-tree pathspecs (`*`, `:/`) are left to is_broad_add, whose
    message names them.
    """
    if _LIVE_DOLLAR in marked_path or _LIVE_BACKTICK in marked_path:
        return True
    if marked_path in _BROAD_PATHSPECS:
        return False
    return marked_path.startswith(":") or any(char in marked_path for char in _PATH_PATTERN_CHARS)


# `git commit` long options whose value is the NEXT token.
_COMMIT_LONG_OPTS_WITH_VALUE = frozenset({
    "--message", "--file", "--reuse-message", "--reedit-message", "--template",
    "--author", "--date", "--fixup", "--squash", "--cleanup", "--trailer",
})

# `git commit` short options that take a value: attached (`-mfoo`) or, when the
# letter ends the cluster, the next token (`-m foo`).
_COMMIT_SHORT_OPTS_WITH_VALUE = frozenset("mFCct")

# `git commit` short options whose value is OPTIONAL and only ever attached
# (`-S<keyid>`, `-u<mode>`): the rest of the cluster is that value, never more
# flags, and the next token is never consumed.
_COMMIT_SHORT_OPTS_WITH_ATTACHED_VALUE = frozenset("Su")


def _invocation_args(command: str, subcommands: frozenset[str]) -> list[list[str]]:
    """Return the args of every invocation of one of *subcommands* in *command*.

    Standalone closing groupers are dropped. Never raises (git_invocations
    returns [] for anything it cannot read).
    """
    return [
        [arg for arg in args if arg not in _CLOSING_GROUP_TOKENS]
        for subcommand, args in git_invocations(command)
        if subcommand in subcommands
    ]


def _split_flags_and_paths(args: list[str]) -> tuple[list[str], list[str]]:
    """Split a staging command's args into (flags, paths).

    Before a `--` a dash-led token is a flag and anything else is a path;
    after it every token is a path, dash-led or not.
    """
    flags: list[str] = []
    paths: list[str] = []
    after_double_dash = False
    for arg in args:
        if after_double_dash:
            paths.append(arg)
        elif arg == "--":
            after_double_dash = True
        elif arg.startswith("-"):
            flags.append(arg)
        else:
            paths.append(arg)
    return flags, paths


def add_paths_unreadable(command: str) -> bool:
    """True iff some `git add`/`git stage` in *command* stages files the guard cannot read.

    That is: the file list comes from elsewhere (`--pathspec-from-file`,
    `--pathspec-file-nul`, or an abbreviation of either such as
    `--pathspec-from`; see _abbreviates), a path is produced by the shell at
    run time (it holds a LIVE `$` or backtick), a path is a glob or a brace
    list (`*.py`, `a?.py`, `{a,b}.py`), or a path is pathspec magic
    (`:(glob)...`, `:!x`, `:^x`, `:/x`).

    A `$` or backtick is live when the shell will expand it: outside quotes or
    inside double quotes, and not backslash-escaped. Inside single quotes or
    after a backslash it is an ordinary character of the file name
    (`'posts.$id.tsx'`), and the name is as literal as any other.

    A glob is refused quoted or not: unquoted the shell expands it, quoted git
    does (`git add '*.py'`). A brace is refused quoted or not as well, because
    the tokens no longer say which it was; a file whose name really holds a
    `*`, `?` or `{` has to be staged some other way. `[` is not refused
    (`app/[id]/page.tsx`).

    Never raises — returns False when there is no readable staging command.
    """
    for args in _marked_staging_args(command):
        flags, paths = _split_flags_and_paths(args)
        if any(_is_file_list_option(flag.partition("=")[0]) for flag in flags):
            return True
        if any(_add_path_is_unreadable(path) for path in paths):
            return True
    return False


def _marked_staging_args(command: str) -> list[list[str]]:
    """The args of every `git add`/`git stage`, with live `$`/backticks still marked.

    The same invocations _invocation_args returns, read from the marked tokens
    of the same scan, so a caller can tell a live `$` from a literal one.
    Never raises.
    """
    records, _parsed = _marked_records(command)
    return [
        [arg for arg in record["args"] if arg not in _CLOSING_GROUP_TOKENS]
        for record in records
        if record["subcommand"] in _STAGING_SUBCOMMANDS
    ]


class _CommitArgs(NamedTuple):
    """One `git commit` invocation's args as the commit grammar reads them."""

    short_flags: frozenset[str]  # every short option letter given, value-takers included
    long_options: tuple[str, ...]  # every long option's name, without its `=value`
    pathspecs: tuple[str, ...]  # the positionals, and everything after `--`


def _parse_commit_args(args: list[str]) -> _CommitArgs:
    """Walk the tokens after `commit` once. Every commit rule reads this
    result, so an option's VALUE is never taken for a flag or a pathspec by one
    rule and not by another (`-m -a`: the `-a` is the message).
    """
    short_flags: set[str] = set()
    long_options: list[str] = []
    pathspecs: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            pathspecs.extend(args[index:])  # everything after `--` is a pathspec
            break
        if arg.startswith("--"):
            name, has_value, _value = arg.partition("=")
            long_options.append(name)
            if not has_value and name in _COMMIT_LONG_OPTS_WITH_VALUE:
                index += 1  # the next token is this option's value
        elif arg.startswith("-") and len(arg) > 1:
            for position, letter in enumerate(arg[1:], start=1):
                short_flags.add(letter)
                if letter in _COMMIT_SHORT_OPTS_WITH_VALUE:
                    if position == len(arg) - 1:
                        index += 1  # value is the next token
                    break
                if letter in _COMMIT_SHORT_OPTS_WITH_ATTACHED_VALUE:
                    break
        else:
            pathspecs.append(arg)
    return _CommitArgs(frozenset(short_flags), tuple(long_options), tuple(pathspecs))


def _commit_args_stage_broadly(args: list[str]) -> bool:
    """True iff one `git commit` invocation's *args* stage more than named files."""
    parsed = _parse_commit_args(args)
    return (
        "a" in parsed.short_flags
        or any(
            _abbreviates(name, "--all") or _is_file_list_option(name)
            for name in parsed.long_options
        )
        or any(_is_broad_pathspec(pathspec) for pathspec in parsed.pathspecs)
    )


def _is_broad_pathspec(pathspec: str) -> bool:
    """True iff *pathspec* names the whole tree or is pathspec magic (`:(...)`)."""
    return _names_whole_tree(pathspec) or pathspec.startswith(":(")


def commit_stages_broadly(command: str) -> bool:
    """True iff some `git commit` in *command* stages files nobody named.

    `-a` / `--all` (also inside a short cluster such as `-am`), a broad
    pathspec (`.`, `./`, `*`, `:/`, `:(...)`), or `--pathspec-from-file`.
    A commit of what is already staged, or of explicitly named files
    (`git commit -m x path/to/file.py`), is not broad. Option VALUES are
    skipped, so `-m "fix: handle -a"` and `-m .` are not mistaken for flags
    or pathspecs.

    Never raises — returns False when there is no readable commit.
    """
    return any(
        _commit_args_stage_broadly(args)
        for args in _invocation_args(command, frozenset({"commit"}))
    )


# `git commit` options that put content into the commit from the working tree:
# `-a`/`--all`, `-i`/`--include`, `-o`/`--only`, `-p`/`--patch`, `--interactive`.
_COMMIT_FROM_WORKTREE_SHORT_FLAGS = frozenset("aiop")
_COMMIT_FROM_WORKTREE_LONG_OPTS = ("--all", "--include", "--only", "--patch", "--interactive")


def commit_takes_only_the_index(command: str) -> bool:
    """True iff *command* commits exactly what the index holds BEFORE it runs.

    A caller that judges a commit by reading the index first (the docs-only and
    pointer-only exemptions of the commit gate) may only trust that reading
    when this is True. It is True when:
      - the command has exactly one `git commit`, and no other git invocation
        except `push` (an `add`, `rm`, `reset`, `stash` or second commit in the
        same command changes the index after the guard has read it);
      - that commit names no pathspec (`git commit -m x file.py` commits the
        file from the working tree);
      - and it carries none of `-a`/`--all`, `-i`/`--include`, `-o`/`--only`,
        `-p`/`--patch`, `--interactive`, `--pathspec-from-file`,
        `--pathspec-file-nul`, in any abbreviation (see _abbreviates).
    An option VALUE is not a pathspec (`-m a.py`). A token the guard cannot
    place (`$OPTS`, the value of an abbreviated `--mess`) reads as a pathspec,
    and a command that could not be tokenized is never trusted: both fail
    toward False, which costs the caller an exemption and nothing else.

    Not seen: a non-git command that changes the index (a script, `sh -c`),
    and `GIT_INDEX_FILE`/`GIT_DIR` assignments.

    Never raises — returns False when there is no readable commit.
    """
    records, parsed = _marked_records(command)
    if not parsed:
        return False
    commits = [record for record in records if record["subcommand"] == "commit"]
    if len(commits) != 1:
        return False
    if any(record["subcommand"] not in ("commit", "push") for record in records):
        return False
    commit_args = _parse_commit_args(_record_args(commits[0]))
    if commit_args.pathspecs or commit_args.short_flags & _COMMIT_FROM_WORKTREE_SHORT_FLAGS:
        return False
    return not any(
        _is_file_list_option(name)
        or any(_abbreviates(name, option) for option in _COMMIT_FROM_WORKTREE_LONG_OPTS)
        for name in commit_args.long_options
    )


# --- protected branches: what the branch gate judges ------------------------
#
# The branch gate reads the current branch once, before the command runs. These
# helpers cover what that one reading cannot see: a checkout to main earlier in
# the same command, and a push whose DESTINATION is main whatever the current
# branch is.

_PROTECTED_BRANCHES = frozenset({"main", "master"})

# Subcommands the branch gate judges. A directory the guard cannot read is
# ambiguous for each of them (see resolve_branch_check_target).
BRANCH_GATED_SUBCOMMANDS = frozenset({"commit", "merge", "rebase", "pull", "push"})

# Global options whose value names the repository a git command works on.
_REPO_TARGET_GLOBAL_OPTS = frozenset({"-C", "--git-dir", "--work-tree"})


def _has_live_expansion(marked_token: str) -> bool:
    """True iff *marked_token* holds a `$` or backtick the shell will expand."""
    return _LIVE_DOLLAR in marked_token or _LIVE_BACKTICK in marked_token


def _marked_records(command: str) -> tuple[list[dict], bool]:
    """Every git invocation in *command*, with live `$`/backticks still marked.

    Returns ``(records, parsed)``: the records _parse_invocations builds from
    the marked tokens of the shared scan, and whether shlex could tokenize the
    command at all. A non-string command gives ``([], True)``. Never raises.
    """
    if not isinstance(command, str):
        return [], True
    try:
        scanned = _scan_command(command)
        return _parse_invocations(list(scanned.marked_tokens)), scanned.parsed
    except Exception:  # noqa: BLE001 — same fail-safe contract as git_invocations: no records reads as "no git command".
        return [], True


def _global_target_is_live(command: str) -> bool:
    """True iff some `-C` / `--git-dir` / `--work-tree` value in *command* is
    produced by the shell at run time (`-C "$(pwd)"`, `--git-dir="$PWD/.git"`).

    The guard cannot know which repository such a value names. Never raises.
    """
    records, _parsed = _marked_records(command)
    return any(
        option in _REPO_TARGET_GLOBAL_OPTS and value and _has_live_expansion(value)
        for record in records
        for option, value in record["globals"]
    )


# `git pull` flags that keep it from being a plain fast-forward.
_PULL_NOT_FF_FLAGS = frozenset({"--ff", "--no-ff"})


def _pull_args_are_ff_only(args: list[str]) -> bool:
    """True iff one `git pull` invocation's *args* allow nothing but a fast-forward.

    `--ff-only` must be present and not overridden by a later `--ff` / `--no-ff`,
    and no rebase may be asked for (`-r`, `--rebase`, `--rebase=<mode>`, also
    abbreviated). A merge strategy or strategy option (`-s ours`,
    `--strategy=ours`, `-X theirs`, `--strategy-option=...`, also abbreviated)
    is refused as well: `-s ours` with `--ff-only` still records a merge.
    A short cluster containing `r`, `s` or `X` counts as one of those
    requests: refusing an odd cluster costs less than reading `-vr` wrong.
    """
    ff_only = False
    for arg in args:
        name = arg.partition("=")[0]
        if arg == "--ff-only":
            ff_only = True
        elif arg in _PULL_NOT_FF_FLAGS:
            ff_only = False
        elif len(name) >= 4 and "--rebase".startswith(name):
            if arg not in ("--rebase=false", "--rebase=no"):
                return False
        elif name.startswith("--str") and "--strategy-option".startswith(name):
            return False  # `--strategy` and `--strategy-option`; `--stat` is not one
        elif arg.startswith("-") and not arg.startswith("--") and any(
            letter in arg for letter in "rsX"
        ):
            return False
    return ff_only


_SWITCH_SUBCOMMANDS = frozenset({"checkout", "switch"})

# `git checkout` / `git switch` options that name the branch they create (or
# reset) and switch to: the long ones as `--orphan <name>` or `--orphan=<name>`,
# the short ones as `-b <name>` or glued on (`-bname`, also inside a cluster).
_BRANCH_CREATE_LONG_OPTS = frozenset({"--orphan", "--create", "--force-create"})
_BRANCH_CREATE_SHORT_OPTS = frozenset("bBcC")

# Other options of theirs that take a separate value token.
_SWITCH_OPTS_WITH_VALUE = frozenset({"--conflict", "--pathspec-from-file"})


def _branch_is_protected_or_unreadable(marked_name: str) -> bool:
    """True iff a checkout target is main/master, or may be: `-` (the previous
    branch), `@{...}`, or a name the shell produces at run time."""
    return (
        marked_name in _PROTECTED_BRANCHES
        or marked_name == "-"
        or marked_name.startswith("@{")
        or _has_live_expansion(marked_name)
    )


def _switch_args_target_protected(args: list[str]) -> bool:
    """True iff one `git checkout` / `git switch` invocation's *args* (live
    `$`/backticks still marked) switch to main/master or to an unreadable target."""
    if "--" in args:
        if args.index("--") < len(args) - 1:
            return False  # paths follow the `--`: a file restore, not a switch
        args = args[:-1]  # `git checkout main --` is still a switch to main

    created: str | None = None
    detached = False
    tracks_remote_branch = False
    positionals: list[str] = []
    index = 0

    def take_created(attached: str) -> None:
        """Record the branch a create option names: *attached*, else the next token."""
        nonlocal created, index
        named = attached
        if not named:
            named = args[index] if index < len(args) else ""
            index += 1
        if created is None and named:
            created = named

    while index < len(args):
        arg = args[index]
        index += 1
        name, _has_value, value = arg.partition("=")
        if arg == "-" or not arg.startswith("-"):
            positionals.append(arg)
        elif arg == "--detach":
            detached = True
        elif arg == "--no-detach":
            detached = False  # the later flag wins: this is a switch again
        elif name in _BRANCH_CREATE_LONG_OPTS:
            take_created(value)
        elif arg in _SWITCH_OPTS_WITH_VALUE:
            index += 1
        elif name == "--track":
            tracks_remote_branch = True
        elif not arg.startswith("--"):
            # A short cluster (`-qB`, `-Bmain`, `-qd`). `b`/`B`/`c`/`C` take
            # the branch name: the rest of the cluster, else the next token.
            for position, letter in enumerate(arg[1:], start=1):
                if letter in _BRANCH_CREATE_SHORT_OPTS:
                    take_created(arg[position + 1:])
                    break
                if letter == "d":
                    detached = True
                elif letter == "t":
                    tracks_remote_branch = True

    if detached:
        return False
    if created is not None:
        # `git checkout -b feature2 main`: the target is feature2; main is only
        # where the new branch starts.
        return _branch_is_protected_or_unreadable(created)
    if tracks_remote_branch:
        # `git checkout --track origin/main` creates a local `main` and switches to it.
        positionals = positionals + [name.rsplit("/", 1)[-1] for name in positionals]
    # Every positional is judged, not only the first: an option value the
    # grammar above does not know would otherwise stand in front of the branch.
    return any(_branch_is_protected_or_unreadable(name) for name in positionals)


def switches_to_protected_branch(command: str) -> bool:
    """True iff some `git checkout` / `git switch` in *command* switches to
    main/master, or to a target the guard cannot read.

    The branch gate reads the current branch before the command runs, so
    without this `git checkout main && git merge feature` is judged on the old
    branch. Unreadable targets count because they may be main: `-`, a token
    starting `@{`, one holding a live `$` or backtick, and any checkout in a
    command that could not be tokenized.

    Not a switch to a branch: `--detach` / `-d`, and a file restore (`git
    checkout main -- README.md`). With `-b` / `-B` / `-c` / `-C` / `--orphan`
    the target is the branch being created, not its start point.

    Known limit: `git checkout main file.py` without `--` is read as a switch
    to main (fails toward block).

    Never raises — returns False when there is no checkout or switch.
    """
    records, parsed = _marked_records(command)
    for record in records:
        if record["subcommand"] not in _SWITCH_SUBCOMMANDS:
            continue
        if not parsed:
            return True
        args = [arg for arg in record["args"] if arg not in _CLOSING_GROUP_TOKENS]
        if _switch_args_target_protected(args):
            return True
    return False


class PushVerdict(NamedTuple):
    """What classify_push decided about the pushes in one command."""

    action: str  # "allow" | "block_protected" | "block_unreadable"
    detail: str  # the refspec, option or config value that decided it; "" for allow


_PUSH_ALLOWED = PushVerdict("allow", "")
_PUSH_VERDICT_RANK = {"allow": 0, "block_unreadable": 1, "block_protected": 2}

# Every long option of `git push` (builtin/push.c). git accepts any unambiguous
# prefix of one (`--del`, `--mirr`), so a name is resolved against this list
# before it is judged.
_PUSH_LONG_OPTS = (
    "--verbose", "--quiet", "--repo", "--all", "--branches", "--mirror",
    "--delete", "--tags", "--dry-run", "--porcelain", "--force",
    "--force-with-lease", "--force-if-includes", "--recurse-submodules",
    "--thin", "--receive-pack", "--exec", "--set-upstream", "--progress",
    "--prune", "--verify", "--follow-tags", "--signed", "--atomic",
    "--push-option", "--ipv4", "--ipv6",
)

# Long options that push every branch, main included.
_PUSH_EVERY_BRANCH_OPTS = frozenset({"--all", "--branches", "--mirror"})

# Options whose value is the NEXT token. (`--repo` takes one too, but is
# refused outright: it replaces the remote the guard reads.)
_PUSH_OPTS_WITH_SEPARATE_VALUE = frozenset({
    "--receive-pack", "--exec", "--push-option", "--recurse-submodules",
})

# Long options that may carry an attached `=value`. On any other long option an
# `=value` is something git rejects, so the guard does not guess at it.
_PUSH_OPTS_WITH_ATTACHED_VALUE = frozenset({
    "--force-with-lease", "--recurse-submodules", "--signed", "--push-option",
    "--receive-pack", "--exec",
})


def _worse_push_verdict(current: PushVerdict, candidate: PushVerdict) -> PushVerdict:
    """The more severe of two verdicts; *current* wins a tie."""
    if _PUSH_VERDICT_RANK[candidate.action] > _PUSH_VERDICT_RANK[current.action]:
        return candidate
    return current


def _canonical_push_option(name: str) -> str | None:
    """Resolve a long option *name* (no `=value`) the way git does.

    Returns the full option for an exact name or an unambiguous prefix, *name*
    itself for something git push does not know (a `--no-...` negation
    included), and None for a prefix that fits several options.
    """
    if name in _PUSH_LONG_OPTS or name.startswith("--no-"):
        return name
    candidates = [option for option in _PUSH_LONG_OPTS if option.startswith(name)]
    if len(candidates) == 1:
        return candidates[0]
    return None if candidates else name


# Characters the shell may expand in a remote or refspec: globs (`*`, `?`,
# `[...]`) and brace lists (`:ma{in,ster}` becomes `:main :master`). A `}` is
# listed because the scan can split the closing brace off the word.
_REF_PATTERN_CHARS = frozenset("*?[{}")


def _word_is_unreadable(marked_word: str) -> bool:
    """True iff a remote or refspec is empty, a glob, a brace list, or produced
    at run time. Quoted or not: the tokens no longer say which it was."""
    return (
        not marked_word
        or any(char in marked_word for char in _REF_PATTERN_CHARS)
        or _has_live_expansion(marked_word)
    )


def _refspec_verdict(marked_refspec: str, delete_mode: bool) -> PushVerdict:
    """Judge one refspec `[+]<src>[:<dst>]` by the branch it writes to."""
    shown = marked_refspec.translate(_UNMARK_LIVE) or "(empty refspec)"
    if _word_is_unreadable(marked_refspec):
        return PushVerdict("block_unreadable", shown)
    refspec = marked_refspec.removeprefix("+")
    _source, has_colon, after_colon = refspec.partition(":")
    if delete_mode and has_colon:
        return PushVerdict("block_unreadable", shown)  # git rejects `--delete a:b`
    destination = after_colon if has_colon else refspec
    if not destination:
        return PushVerdict("block_unreadable", shown)  # `feature:` and a bare `:`
    if destination.startswith("refs/heads/"):
        destination = destination.removeprefix("refs/heads/")
    elif destination.startswith("heads/"):
        destination = destination.removeprefix("heads/")  # `HEAD:heads/main` updates main
    elif destination.startswith("refs/"):
        if destination.startswith("refs/tags/"):
            return _PUSH_ALLOWED
        return PushVerdict("block_unreadable", shown)  # `refs/for/main` and the like
    if destination in _PROTECTED_BRANCHES:
        return PushVerdict("block_protected", shown)
    return _PUSH_ALLOWED


def _explicit_push_verdict(args: list[str]) -> tuple[PushVerdict, bool]:
    """Judge one `git push` invocation by what its *args* say.

    *args* are the tokens after `push`, live `$`/backticks still marked.
    Returns ``(verdict, names_a_refspec)``; with no refspec the destination
    comes from the repository's configuration, which the caller looks up.
    """
    parsed = _parse_push_args(args)
    verdict = parsed.option_verdict
    delete_mode = parsed.delete_mode
    positionals = parsed.positionals

    if positionals and _word_is_unreadable(positionals[0]):
        shown_remote = positionals[0].translate(_UNMARK_LIVE) or "(empty remote)"
        verdict = _worse_push_verdict(verdict, PushVerdict("block_unreadable", shown_remote))
    refspecs = positionals[1:]
    for refspec in refspecs:
        if refspec == "HEAD" and not delete_mode:
            # Pushes the current branch to its own name; the current-branch
            # check covers the case where that is main.
            continue
        verdict = _worse_push_verdict(verdict, _refspec_verdict(refspec, delete_mode))
    return verdict, bool(refspecs)


_PROTECTED_HEAD_REFS = frozenset(f"refs/heads/{branch}" for branch in _PROTECTED_BRANCHES)

# For the current branch: the remote a push goes to, the remote its upstream
# lives on (`.` for a local branch), and the upstream's ref ON that remote.
_BRANCH_REMOTES_FORMAT = (
    "--format=%(push:remotename)%09%(upstream:remotename)%09%(upstream:remoteref)"
)


def _implicit_push_verdict(cwd: str | None, timeout: float) -> PushVerdict:
    """Where a `git push` with no refspec goes, read from the repository in *cwd*.

    Each step is one `git` subprocess bounded by *timeout*:
      1. `push.default` is `matching`, or
      2. any `remote.<name>.push` refspec is configured: unreadable (either can
         push main alongside the current branch);
      3. `@{push}` resolves: protected iff the ref it writes is main/master;
      4. otherwise the upstream: the same test (a branch tracking origin/main
         pushes there as soon as `push.default` is `upstream`);
      5. a timeout or an OS error in any step: unreadable.
    No upstream at all is allowed: git refuses that push, or pushes the
    current branch to its own name. So is a detached HEAD.

    The destination is compared as a full ref (`refs/heads/main`), never as a
    short name: `origin/main` is also a legal name for a LOCAL branch, and an
    upstream can be a local branch (`branch.<name>.remote = .`), where the
    push writes this repository's own main.
    """
    base = ["git", "-C", cwd] if cwd else ["git"]

    def ask(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([*base, *args], capture_output=True, text=True, timeout=timeout)

    try:
        push_default = ask("config", "--get", "push.default").stdout.strip().lower()
        if push_default == "matching":
            return PushVerdict("block_unreadable", "push.default=matching")
        remote_push_keys = ask("config", "--get-regexp", r"^remote\..*\.push$").stdout.split()
        if remote_push_keys:
            return PushVerdict("block_unreadable", remote_push_keys[0])
        if push_default == "current":
            # The branch goes to its own name, whatever it tracks. That is main
            # only when the current branch is main, which the branch gate blocks.
            return _PUSH_ALLOWED
        head = ask("symbolic-ref", "-q", "HEAD")
        current_ref = head.stdout.strip()
        if head.returncode != 0 or not current_ref:
            return _PUSH_ALLOWED  # a detached HEAD, or no repository: git refuses the push
        described = ask("for-each-ref", _BRANCH_REMOTES_FORMAT, current_ref)
        if described.returncode != 0:
            return PushVerdict("block_unreadable", "git could not read the branch's upstream")
        fields = described.stdout.rstrip("\n").split("\t")
        if len(fields) != 3:
            if not described.stdout.strip():
                return _PUSH_ALLOWED  # a branch with no commit yet: nothing to push
            return PushVerdict("block_unreadable", "git could not read the branch's upstream")
        push_remote, upstream_remote, upstream_ref = fields

        pushed = ask("rev-parse", "--symbolic-full-name", "@{push}")
        push_ref = pushed.stdout.strip()
        if pushed.returncode == 0 and push_ref:
            if push_ref.startswith("refs/heads/"):
                # The push goes to this repository itself (the remote is `.`).
                remote, destination = ".", push_ref
            else:
                tracking_prefix = f"refs/remotes/{push_remote}/"
                if not push_remote or not push_ref.startswith(tracking_prefix):
                    return PushVerdict("block_unreadable", push_ref)
                remote = push_remote
                destination = "refs/heads/" + push_ref.removeprefix(tracking_prefix)
        else:
            remote, destination = upstream_remote, upstream_ref
        if destination in _PROTECTED_HEAD_REFS:
            branch = destination.removeprefix("refs/heads/")
            return PushVerdict("block_protected", f"{remote}/{branch}")
        return _PUSH_ALLOWED
    except subprocess.TimeoutExpired:
        return PushVerdict("block_unreadable", "git did not answer in time")
    except (subprocess.SubprocessError, OSError, ValueError):
        return PushVerdict("block_unreadable", "git could not be run")


def classify_push(command: str, cwd: str | None, *, timeout: float = 3.0) -> PushVerdict:
    """Decide whether the `git push` invocations in *command* may write to main/master.

    ``block_protected``: a destination is main/master (`HEAD:main`,
    `x:refs/heads/main`, `+main`, `:main`, `--delete main`), every branch is
    pushed (`--all`, `--branches`, `--mirror`), or a push with no refspec goes
    to main by the repository's configuration.
    ``block_unreadable``: the guard cannot confirm the destination is not main:
    `--repo`, an `=value` on an option that takes none, a remote or refspec
    that is empty, a glob or produced at run time, an empty destination, a
    destination under `refs/` other than `refs/heads/` and `refs/tags/`, a
    command that could not be tokenized, `push.default=matching`, a configured
    `remote.<name>.push`, or git not answering within *timeout* seconds.
    ``allow``: everything else, a command with no push included.

    Several refspecs or several pushes: the worst verdict wins, protected over
    unreadable. *cwd* is only used for a push with no refspec; None means the
    process's own working directory.

    Never raises.
    """
    if not isinstance(command, str):
        return _PUSH_ALLOWED
    try:
        # Read directly, not through _marked_records: a parse bug must end in
        # the except below (block), not in "no push found" (allow).
        scanned = _scan_command(command)
        records = _parse_invocations(list(scanned.marked_tokens))
        pushes = [record for record in records if record["subcommand"] == "push"]
        if not pushes:
            return _PUSH_ALLOWED
        if not scanned.parsed:
            return PushVerdict("block_unreadable", "unbalanced quote")
        verdict = _PUSH_ALLOWED
        destination_from_config = False
        for record in pushes:
            explicit, names_a_refspec = _explicit_push_verdict(_record_args(record))
            verdict = _worse_push_verdict(verdict, explicit)
            if names_a_refspec:
                continue
            destination_from_config = True
            config_source = _push_config_from_same_command(
                record, records, scanned.outer_token_count
            )
            if config_source:
                verdict = _worse_push_verdict(
                    verdict, PushVerdict("block_unreadable", config_source)
                )
        if destination_from_config and verdict.action != "block_protected":
            lookup_dir = cwd if isinstance(cwd, str) and cwd else None
            verdict = _worse_push_verdict(verdict, _implicit_push_verdict(lookup_dir, timeout))
        return verdict
    except Exception:  # noqa: BLE001 — fail-safe toward block: the caller only asks about a command that has a push, and an unjudged push must not pass.
        return PushVerdict("block_unreadable", "the push could not be parsed")


# Config sections that decide where a push with no refspec goes: `push.default`,
# `remote.<name>.push` / `remote.pushDefault`, `branch.<name>.merge|remote|
# pushRemote`, `url.<base>.pushInsteadOf`, and `include` / `includeIf`, which
# pull in a file that may set any of them. Section names are case-insensitive.
_PUSH_DESTINATION_KEY_PREFIXES = ("push.", "remote.", "branch.", "include.", "includeif.", "url.")

# `git config` options that only read.
_CONFIG_READ_ONLY_FLAGS = frozenset({
    "--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color",
    "--get-colorbool", "--list", "-l",
})

# `git config` options after which the guard cannot name the key being written:
# another file, an editor session, a whole section.
_CONFIG_UNREADABLE_FLAGS = frozenset({
    "--file", "-f", "--blob", "--edit", "-e", "--rename-section", "--remove-section",
})

# `git config` options whose NEXT token is their value, not the key.
_CONFIG_OPTS_WITH_VALUE = frozenset({"--type", "-t", "--default", "--comment", "--value"})

# `git config <verb> ...` (the subcommand spelling): verbs that only read, and
# verbs followed by the key they write.
_CONFIG_READ_ONLY_VERBS = frozenset({"get", "list"})
_CONFIG_KEYED_WRITE_VERBS = frozenset({"set", "unset"})

# `git remote <verb>` forms that only read.
_REMOTE_READ_ONLY_VERBS = frozenset({"get-url", "show"})


def _config_key_affects_push(marked_key: str) -> bool:
    """True iff a config key can change a push destination, or cannot be read
    (empty, or produced by the shell at run time)."""
    if not marked_key or _has_live_expansion(marked_key):
        return True
    return marked_key.lower().startswith(_PUSH_DESTINATION_KEY_PREFIXES)


def _config_args_may_change_push(args: list[str]) -> bool:
    """True iff one `git config` invocation may change where a push goes.

    A read (`--get`, `--list`, `git config get ...`) never does. A write does
    when its key is under one of _PUSH_DESTINATION_KEY_PREFIXES, and also when
    the guard cannot find the key at all (`--file`, `--edit`, a key from a
    variable, no key): what cannot be read is not assumed harmless.
    """
    option_names = [arg.partition("=")[0] for arg in args if arg.startswith("-")]
    if any(name in _CONFIG_READ_ONLY_FLAGS for name in option_names):
        return False
    if any(name in _CONFIG_UNREADABLE_FLAGS or _has_live_expansion(name) for name in option_names):
        return True
    positionals: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if not arg.startswith("-"):
            positionals.append(arg)
        elif arg in _CONFIG_OPTS_WITH_VALUE:
            index += 1
    if not positionals:
        return True
    key = positionals[0]
    if "." not in key and not _has_live_expansion(key):
        # No dot: not a key but a verb (`git config set <key> <value>`).
        if key in _CONFIG_READ_ONLY_VERBS:
            return False
        if key not in _CONFIG_KEYED_WRITE_VERBS or len(positionals) < 2:
            return True
        key = positionals[1]
    return _config_key_affects_push(key)


def _remote_args_may_change_push(args: list[str]) -> bool:
    """True iff one `git remote` invocation is anything but a read (`git
    remote`, `git remote -v`, `get-url`, `show`)."""
    positionals = [arg for arg in args if not arg.startswith("-")]
    return bool(positionals) and positionals[0] not in _REMOTE_READ_ONLY_VERBS


def _record_may_change_push_destination(record: dict) -> bool:
    """True iff one git invocation can change where a later no-refspec push goes."""
    subcommand = record["subcommand"]
    args = _record_args(record)
    if subcommand == "config":
        return _config_args_may_change_push(args)
    if subcommand == "remote":
        return _remote_args_may_change_push(args)
    return subcommand == "branch" and _branch_args_change_upstream(args)


def _push_own_config_source(push_record: dict) -> str:
    """Name the `-c` / `--config-env` on a push that can change its destination, or "".

    `-c core.pager=cat` cannot. `-c push.default=matching` can, and so can a
    `-c` whose key the guard cannot read. `--config-env` takes its value from
    the environment, which the guard never sees.
    """
    for option, value in push_record["globals"]:
        marked_value = value or ""
        if option == "--config-env" or (
            option == "-c" and _config_key_affects_push(marked_value.partition("=")[0])
        ):
            return f"{option} {marked_value.translate(_UNMARK_LIVE)}"
    return ""


def _branch_args_change_upstream(args: list[str]) -> bool:
    """True iff one `git branch` invocation sets or unsets an upstream
    (`-u`, `--set-upstream-to`, `--unset-upstream`, also abbreviated)."""
    for arg in args:
        name = arg.partition("=")[0]
        if arg.startswith("--"):
            if len(name) >= 4 and (
                "--set-upstream-to".startswith(name) or "--unset-upstream".startswith(name)
            ):
                return True
        elif arg.startswith("-") and "u" in arg:
            return True
    return False


def _push_config_from_same_command(
    push_record: dict, records: list[dict], ordered_tokens: int
) -> str:
    """Say what in the command itself changes where *push_record* pushes, or "".

    A push with no refspec goes where the configuration says. The guard reads
    that configuration BEFORE the command runs, so its reading is worthless
    when the push carries its own (`git -c push.default=matching push`) or a
    `git config`, `git remote` or `git branch -u` runs ahead of it in the same
    command. *ordered_tokens* is _Scanned.outer_token_count: an invocation at
    or beyond it has no known place in the order and counts as running first.
    """
    own_config = _push_own_config_source(push_record)
    if own_config:
        return own_config
    push_position = push_record["head_index"]
    for record in records:
        if not _record_may_change_push_destination(record):
            continue
        position = record["head_index"]
        order_known = position < ordered_tokens and push_position < ordered_tokens
        if not order_known or position < push_position:
            return f"`git {record['subcommand']}` earlier in the same command"
    return ""


class _PushArgs(NamedTuple):
    """One `git push` invocation's args as the push grammar reads them."""

    option_verdict: PushVerdict  # the worst verdict its options alone give
    delete_mode: bool  # `-d` / `--delete` is in force (a later `--no-delete` cancels it)
    positionals: tuple[str, ...]  # the remote, then the refspecs; live `$`/backticks marked


def _parse_push_args(args: list[str]) -> _PushArgs:
    """Walk the tokens after `push` once. Every push rule reads this result,
    so an option's value is never mistaken for a flag or a refspec by one rule
    and not by another (`-o -d`: the `-d` is the push option's value).
    """
    verdict = _PUSH_ALLOWED
    delete_mode = False
    positionals: list[str] = []
    only_positionals = False
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if only_positionals or arg == "-" or not arg.startswith("-"):
            positionals.append(arg)
            continue
        if arg == "--":
            only_positionals = True
            continue
        unreadable = PushVerdict("block_unreadable", arg.translate(_UNMARK_LIVE))
        if _has_live_expansion(arg):
            verdict = _worse_push_verdict(verdict, unreadable)
            continue
        if not arg.startswith("--"):
            # A short cluster: `-d` deletes; `-o` takes a value, attached
            # (`-oci.skip`) or, when it ends the cluster, the next token.
            for position, letter in enumerate(arg[1:], start=1):
                if letter == "d":
                    delete_mode = True
                elif letter == "o":
                    if position == len(arg) - 1:
                        index += 1
                    break
            continue
        name, has_value, _value = arg.partition("=")
        negated = name.startswith("--no-")
        option = _canonical_push_option("--" + name.removeprefix("--no-") if negated else name)
        if negated:
            if option is None or has_value:
                verdict = _worse_push_verdict(verdict, unreadable)
            elif option == "--delete":
                delete_mode = False  # the later flag wins
        elif option is None or option == "--repo":
            verdict = _worse_push_verdict(verdict, unreadable)
            if option == "--repo" and not has_value:
                index += 1
        elif has_value:
            if option not in _PUSH_OPTS_WITH_ATTACHED_VALUE:
                verdict = _worse_push_verdict(verdict, unreadable)
        elif option in _PUSH_EVERY_BRANCH_OPTS:
            verdict = _worse_push_verdict(
                verdict, PushVerdict("block_protected", arg.translate(_UNMARK_LIVE))
            )
        elif option == "--delete":
            delete_mode = True
        elif option in _PUSH_OPTS_WITH_SEPARATE_VALUE:
            index += 1
    return _PushArgs(verdict, delete_mode, tuple(positionals))


def _record_args(record: dict) -> list[str]:
    """One invocation's args without the closing groupers the scan split off."""
    return [arg for arg in record["args"] if arg not in _CLOSING_GROUP_TOKENS]


def _push_args_delete_only(args: list[str]) -> bool:
    """True iff one push invocation names refspecs and every one is a deletion:
    delete mode is in force, or each refspec is `:<ref>`."""
    parsed = _parse_push_args(args)
    refspecs = parsed.positionals[1:]
    if not refspecs:
        return False
    return parsed.delete_mode or all(refspec.startswith(":") for refspec in refspecs)


def is_delete_only_push(command: str) -> bool:
    """True iff *command* has a push and EVERY push in it only deletes remote refs.

    Read with the same grammar as classify_push, so `git push origin HEAD -o
    -d` (the `-d` is a push option's value) and `--delete --no-delete` are not
    deletions. This only says the push sends no commits; whether the deletion
    is allowed is classify_push's question (`:main` is refused there).

    Never raises — returns False when there is no readable push.
    """
    records, _parsed = _marked_records(command)
    pushes = [record for record in records if record["subcommand"] == "push"]
    return bool(pushes) and all(_push_args_delete_only(_record_args(record)) for record in pushes)


def _record_is_branch_gated(record: dict) -> bool:
    """True iff one git invocation is an operation the branch gate must judge.

    A commit, merge or rebase; a pull that is not a plain `--ff-only`; a push
    that is not delete-only. `git pull --ff-only` only moves a branch forward
    to what the remote already has, and a delete-only push writes no commit.
    """
    subcommand = record["subcommand"]
    if subcommand == "pull":
        return not _pull_args_are_ff_only(_record_args(record))
    if subcommand == "push":
        return not _push_args_delete_only(_record_args(record))
    return subcommand in BRANCH_GATED_SUBCOMMANDS


def branch_gated_operations(command: str) -> set[str]:
    """The subcommands in *command* that the branch gate must judge (see
    _record_is_branch_gated), each judged per invocation: one delete-only
    push does not exempt a second push that sends commits.

    Never raises — returns an empty set when there is no readable git command.
    """
    records, _parsed = _marked_records(command)
    return {record["subcommand"] for record in records if _record_is_branch_gated(record)}


def switches_to_protected_branch_before_gated_operation(command: str) -> bool:
    """True iff *command* switches to main/master (or to an unreadable target)
    and a gated operation comes AFTER that switch.

    `git checkout main && git merge feature` runs the merge on main although
    the branch gate read the old branch. `git commit -m x && git checkout
    main` does not: the commit is made before the switch.

    The order is the order of the tokens on the command line. A command that
    runs inside a substitution or a heredoc fed to a shell has no known place
    in that order, and neither has anything in a command that could not be
    tokenized; such a switch or operation counts as if the order were the
    dangerous one.

    Never raises.
    """
    if not isinstance(command, str):
        return False
    records, parsed = _marked_records(command)
    scanned = _scan_command(command)
    # A bare `&` puts what is in front of it in the background: it may still
    # be running when the commands after it start, so the token order says
    # nothing. (`&&`, `|&` and the `&` of a redirection are other tokens, or
    # none; a quoted "&" argument is read as the operator, toward block.)
    runs_in_background = "&" in scanned.tokens
    ordered_tokens = scanned.outer_token_count if parsed and not runs_in_background else 0
    switch_positions: list[int | None] = []
    gated_positions: list[int | None] = []
    for record in records:
        position = record["head_index"] if record["head_index"] < ordered_tokens else None
        if record["subcommand"] in _SWITCH_SUBCOMMANDS:
            if not parsed or _switch_args_target_protected(_record_args(record)):
                switch_positions.append(position)
        elif _record_is_branch_gated(record):
            gated_positions.append(position)
    return any(
        switch is None or gated is None or switch < gated
        for switch in switch_positions
        for gated in gated_positions
    )
