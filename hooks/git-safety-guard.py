#!/usr/bin/env python3
"""Claude Code Pre+PostToolUse hook: consolidated git safety guard.

Combines secret-guard, branch-guard, and pre-completion-checklist into a single
hook with deterministic execution order:

PreToolUse on Bash:
  1. Staging checks — block a git add/stage, anywhere in the command, that is
     broad, names a secret file, or cannot be read; block git commit -a
  2. Branch and push checks — block commit/merge/rebase/push and a non
     fast-forward pull on main/master, also when the same command switches to
     main first; block a push to main/master from any branch
  3. Verification checklist — block a commit/push unless the most recent
     test run and the most recent lint run of the last 30 minutes were seen
     to pass
  Record each test or lint command as a pending run.

PostToolUse on Bash:
  Mark the run the PreToolUse event recorded as passed. Claude Code sends
  this event only when the command exited 0, or when the call was
  backgrounded or timed out, which the event says; a run whose exit status
  the shell hides (a pipe, `;`, `&`) is never marked. Prints nothing.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(__file__))

import glob
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from _lib import event, git, state, output

# ---------------------------------------------------------------------------
# Secret patterns
# ---------------------------------------------------------------------------
SECRET_NAMES = {".env", ".env.local", ".env.production", ".env.staging", ".env.development"}
SECRET_SUFFIXES = {".key", ".pem", ".secret", ".p12", ".pfx", ".jks", ".keystore"}
SECRET_PREFIXES = {"credentials", "secret", "serviceaccount"}

# ---------------------------------------------------------------------------
# Verification tracking
# ---------------------------------------------------------------------------
STALE_SECONDS = 7200  # 2 hours
RECENCY_WINDOW_SECONDS = 1800  # 30 minutes — the pre-completion checklist's recency bound
MAX_VERIFICATIONS = 500  # safety backstop only; the window prune above is the real bound

COMMIT_PREFIXES = ["feat:", "fix:", "test:", "docs:", "refactor:", "chore:"]

EXTRA_COMMIT_PREFIX_RE_ENV = "GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE"


def _extra_prefix_ok(msg_text: str) -> bool:
    """PROCESS-GLOBAL escape hatch: an operator-set regex of ADDITIONAL allowed
    commit-message prefixes (e.g. codesight-mcp's R10 '^M\\d+\\.\\d+:'). Unset or
    invalid regex -> False (strict conventional prefixes still enforced).

    It is read from the environment, so it applies in EVERY repo this process
    touches -- it is NOT repo-scoped, despite what this docstring claimed
    before. For an allowance limited to one repository use
    REPO_COMMIT_PREFIX_RES below.

    The value is used VERBATIM: never .strip() it. A trailing space in the
    operator's regex is significant (test_env_regex_trailing_space_is_significant)."""
    pat = os.environ.get(EXTRA_COMMIT_PREFIX_RE_ENV, "")
    if not pat:
        return False
    try:
        return bool(re.match(pat, msg_text))
    except re.error:
        return False


# ---------------------------------------------------------------------------
# Repo-scoped commit prefixes
# ---------------------------------------------------------------------------
# Keys are ABSOLUTE repo roots, spelled exactly as `git rev-parse
# --show-toplevel` prints them. Values are regexes matched against the commit
# message with re.match. This is the GENUINELY repo-scoped route: an entry
# unlocks its prefixes only for a plain commit executed INSIDE that repo,
# unlike GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE above, which is process-global.
REPO_COMMIT_PREFIX_RES: dict[str, tuple[str, ...]] = {
    # local-lora-pipeline keys its commits to a stage/milestone plan:
    #   S<stage>[.<item>]:      "S1: ...", "S2.3: ...", "S10.a: ..."
    #   M<milestone>[.<item>]:  "M1: ...", "M2.3: ..."
    "/Users/cevin/src/local-lora-pipeline": (
        r"^S[0-9]+(\.[A-Za-z0-9]+)?:",
        r"^M[0-9]+(\.[A-Za-z0-9]+)?:",
    ),
}


# Any of these in the RAW command means a second command, a subshell, a
# substitution, or a pre-execution expansion can run, so the directory the
# commit executes in is no longer knowably this process's cwd. Bare `$` covers
# the WHOLE dollar class -- `$(...)`, `${...}` and `$VAR` alike: bash's
# `${GIT_DIR:=/other/.git}` assigns-and-exports during expansion, retargeting
# the commit to a different repo (Codex P1, reproduced live).
_SHELL_SEPARATORS = ("\n", "\r", "\0", ";", "&", "|", "`", "$", "<(", ">(")


def _is_plain_local_git_commit(command: str) -> bool:
    """True iff *command* is a bare `git commit ...` run in THIS process's cwd.

    A strict WHITELIST. It replaces an earlier `\\bcd\\b` token blacklist that
    was repeatedly bypassable: `pushd /B && git commit`, `c\\d /B && ...`,
    `'c'd /B && ...` and `env --chdir=/B git commit ...` all change directory
    without ever producing a bare `cd` token. Each new bypass shape needed
    another blacklist entry; a whitelist retires the whole class at once.

    Two conditions, both required:
      1. The raw string contains none of _SHELL_SEPARATORS, so nothing can run
         before or beside the commit.
      2. shlex tokenizes it and the first two tokens are exactly `git`,
         `commit` -- which rejects every wrapper (`env`, `sudo`, `sh -c`,
         `command`, `xargs`), every VAR=value prefix, and `git -C <path>`
         / `git --git-dir=...` (their second token is not `commit`).

    Anything else returns False, which denies route 2 and leaves the strict
    conventional prefixes and the env hatch in force.

    Accepted cost, deliberately chosen by the user: `cd /repo && git commit`
    no longer takes the repo route. `~/.claude/command-hygiene.md` already
    forbids `cd` in agent commands, and a commit message containing `&`, `|`,
    `;`, a backtick, or ANY dollar form (`$VAR`, `${...}`, `$(...)`) likewise
    falls back to strict. Bare `$` is deliberately broader than the `${GIT_DIR
    :=...}` exploit that motivated it: `$VAR` in a double-quoted message is
    the same class of pre-execution mutation. Denying is the safe direction;
    route 1 (conventional prefixes) never inspects the command.
    """
    if not isinstance(command, str) or not command.strip():
        return False
    if any(sep in command for sep in _SHELL_SEPARATORS):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    return len(tokens) >= 2 and tokens[0] == "git" and tokens[1] == "commit"


def _verified_repo_route_root() -> str | None:
    """This process's repo root, ONLY when git actually confirmed it.

    Deliberately NOT resolve_commit_target_root(): that function returns the
    candidate DIRECTORY when git resolution fails (its documented fallback),
    which is correct for deciding whether to REQUIRE verification but wrong for
    an ALLOW decision. Path.resolve(strict=False) normalizes a non-existent
    path without complaint, so an unresolved fallback would compare equal to a
    map key and take the allow route on a machine where the repo does not exist
    at all -- including CI.

    No fallback: git resolution failing returns None, and None denies.
    resolve_commit_target_root is left byte-identical so its call sites in
    main() are unaffected.

    Takes no command: route 2 only ever runs for a command that
    _is_plain_local_git_commit has already accepted, and such a command commits
    in this process's cwd by construction.
    """
    try:
        return git.resolve_repo_root(os.getcwd())
    except (OSError, ValueError, TypeError, RuntimeError):
        return None


def _repo_prefix_ok(
    msg_text: str,
    target_root: str | None,
    repo_map: dict[str, tuple[str, ...]] | None = None,
) -> bool:
    """True iff target_root is a mapped repo AND msg_text matches one of its regexes.

    Callers must pass a VERIFIED root (see _verified_repo_route_root). This
    function is pure path arithmetic and cannot tell a real repo from a
    plausible string.

    Matching is EXACT equality on resolved Paths, never a substring or prefix
    test: '/x/repo-evil' must not inherit '/x/repo' (case study #35; the same
    rule _lib/active_plan.py states for the instruction allowlist). Note what
    this does NOT mean: an ordinary SUBDIRECTORY of the mapped repo does
    inherit, because git normalizes it up to the same root before it ever
    reaches here. Only a genuinely different root -- a nested repo or
    submodule -- stays strict.

    Fails CLOSED on every abnormal input, and never raises: an unknown repo, a
    falsy or unresolvable target, a malformed key, a malformed value, a
    malformed regex, or two keys that resolve to the SAME root all return
    False, leaving the strict conventional prefixes in force. Never raising is
    a hard requirement, not politeness: route 2 runs before route 3, so an
    escaping exception would silently disable the env hatch codesight-mcp
    depends on.

    THE VALIDATION ORDER IS LOAD-BEARING. Every guard below has a mutation in
    Task 3 that flips a named test; do not add a guard without one, and do not
    delete one without checking Task 3 first:
      - EVERY entry is validated and compiled before ANY is selected, and all
        patterns of an entry are compiled before any is matched. Both exist
        because `any(...)` short-circuits: with (good_pattern, "["), the lazy
        form returns True and never raises, so the malformed pattern is
        invisible. Validating only the selected entry is not enough either --
        two keys can resolve to the same root, and the later one would
        otherwise replace (and hide) a malformed earlier one. (M7)
      - Two keys resolving to the same root reject the WHOLE table. A table
        that says two different things about one repo is not trustworthy
        entry-by-entry, and picking either answer is arbitrary. (M8)
      - The value must be a real `tuple`. A dropped trailing comma yields a
        str, whose CHARACTERS then compile ('^' matches everything); a list or
        dict is likewise iterable, so ["^"] or {"^": ...} would allow every
        message. (M3)
      - Every element must be a NON-EMPTY str: re.match("", anything) is
        truthy, and re.compile() accepts an already-compiled Pattern unchanged,
        so a hand-"optimized" (re.compile("^"),) would allow everything. (M12)
      - Every key must resolve ABSOLUTE: Path("") is '.' and Path("rel") is
        relative, either of which resolves against the hook's cwd and can
        match an unintended repo. (M9)
      - repo_map must be a dict: .items() on a str raises AttributeError, which
        is NOT in the except tuple and would escape route 2 entirely. (M10)
      - OverflowError is in the except tuple alongside OSError, ValueError,
        TypeError, RuntimeError and re.error. It is not theoretical:
        re.compile(r"a{999999999999999999999999999999}") raises OverflowError,
        which is NOT an re.error, so without it the exception escapes route 2
        and route 3 never runs. RuntimeError is likewise real -- a symlink loop
        makes Path.resolve() raise it on both CI interpreters. (M6, M6b)

    Guards that were REMOVED because the natural behavior already denies, and
    no input exists that would ALLOW without them: an empty-tuple check
    (any([]) is False), isinstance() on target_root, isinstance() on map keys,
    isinstance() on msg_text. Do not re-add them; a guard nothing can prove is
    a guard nobody is checking.

    Args:
        msg_text:    The extracted commit message.
        target_root: Verified repo root, or None/"" -> deny.
        repo_map:    Table to consult; defaults to REPO_COMMIT_PREFIX_RES.
                     Tests pass their own real table -- no patching required.
    """
    if repo_map is None:
        repo_map = REPO_COMMIT_PREFIX_RES
    try:
        if not target_root:
            return False
        if not isinstance(repo_map, dict):
            return False
        root = Path(target_root).expanduser().resolve()

        # Pass 1: validate and compile EVERY entry. No early exit on a match --
        # a malformed entry anywhere in the table denies the whole table, and a
        # second key resolving to an already-seen root denies it too.
        compiled_by_root: dict[Path, list] = {}
        for mapped_root, patterns in repo_map.items():
            mapped = Path(mapped_root).expanduser()
            if not mapped.is_absolute():
                return False
            if not isinstance(patterns, tuple):
                return False
            compiled = []
            for pattern in patterns:
                if not isinstance(pattern, str) or not pattern:
                    return False
                compiled.append(re.compile(pattern))
            resolved = mapped.resolve()
            if resolved in compiled_by_root:
                return False
            compiled_by_root[resolved] = compiled

        # Pass 2: select, then match. An empty tuple compiles to [] and
        # any([]) is False, so it denies without a guard of its own.
        selected = compiled_by_root.get(root)
        if selected is None:
            return False
        return any(rx.match(msg_text) for rx in selected)
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError, re.error):
        return False


def commit_prefix_allowed(
    msg_text: str,
    command: str,
    repo_map: dict[str, tuple[str, ...]] | None = None,
) -> bool:
    """True iff the commit message carries an allowed prefix.

    Three independent routes, ORed. The order below is documentation, not
    precedence -- any one of them allows:
      1. COMMIT_PREFIXES          -- conventional prefixes, every repo, always.
      2. REPO_COMMIT_PREFIX_RES   -- repo-scoped; requires a PLAIN local commit
                                     and a git-VERIFIED cwd repo root.
      3. GIT_SAFETY_EXTRA_COMMIT_PREFIX_RE -- process-global operator override.

    Route 3 is retained unchanged because callers depend on it (codesight-mcp,
    RISK_REGISTER R10). Route 2 exists because route 3 cannot be limited to a
    single repository. Route 2 must never raise, or route 3 stops running.

    Takes the raw `command` only to decide whether route 2 is eligible at all:
    the repo root comes from this process's cwd, which is trustworthy ONLY for
    a command that runs no `cd`, no wrapper and no second statement. Route 2's
    `git rev-parse` subprocess runs only for a message that already failed
    route 1 and a command that passed the whitelist.

    repo_map is a real-object injection point for tests (no patching); leave it
    None everywhere in production.
    """
    if any(msg_text.startswith(prefix) for prefix in COMMIT_PREFIXES):
        return True
    if _is_plain_local_git_commit(command) and _repo_prefix_ok(
        msg_text, _verified_repo_route_root(), repo_map=repo_map
    ):
        return True
    return _extra_prefix_ok(msg_text)


PROJECT_MARKERS = [
    "package.json", "tsconfig.json", "deno.json",
    "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
    "Pipfile", "tox.ini",
    "Cargo.toml",
    "go.mod",
    "pom.xml", "build.gradle", "build.gradle.kts", "build.sbt",
    "Directory.Build.props",
    "Gemfile", "Rakefile",
    "composer.json",
    "Package.swift",
    "pubspec.yaml",
    "mix.exs",
    "stack.yaml", "cabal.project",
    "CMakeLists.txt", "meson.build", "configure.ac",
    "build.zig",
    "deps.edn", "project.clj",
    "Project.toml",
    "Makefile", "Justfile",
]

GLOB_MARKERS = ["*.csproj", "*.sln", "*.xcodeproj", "*.nimble"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def is_secret_file(filepath: str) -> str | None:
    """Check if a filepath matches secret patterns. Returns reason or None."""
    path = Path(filepath)
    if path.name in SECRET_NAMES:
        return f"secret filename '{path.name}'"
    if path.suffix in SECRET_SUFFIXES:
        return f"secret extension '{path.suffix}'"
    if path.stem.lower() in SECRET_PREFIXES:
        return f"secret prefix '{path.stem}'"
    if path.stem.lower() == "credentials":
        return f"credentials file '{path.name}'"
    return None


# ---------------------------------------------------------------------------
# Verification classifier: which test / lint runner a command runs
# ---------------------------------------------------------------------------
_TEST_KIND = "test"
_LINT_KIND = "lint"

_NEGATION = "!"
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_]\w*=")
_PYTHON_RE = re.compile(r"^python[0-9.]*$")
_TIMEOUT_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
_MAKE_JOBS_RE = re.compile(r"^-j\d+$")

# wrapper basename -> (word that must follow it or None, flags skipped, flags
# skipped together with their value). Any other flag after the wrapper leaves
# the segment unclassified.
_VERIFICATION_WRAPPERS: dict[str, tuple[str | None, frozenset[str], frozenset[str]]] = {
    "rtk": (None, frozenset(), frozenset()),
    "time": (None, frozenset({"-p"}), frozenset()),
    "env": (None, frozenset({"-i", "--"}), frozenset({"-u"})),
    "timeout": (
        None,
        frozenset({"--preserve-status", "--foreground", "-v"}),
        frozenset({"-k", "--kill-after", "-s", "--signal"}),
    ),
    "uv": (
        "run",
        frozenset({"--frozen", "--locked", "--no-sync", "--isolated", "--all-extras",
                   "--dev", "--no-dev", "-q", "--"}),
        frozenset({"--with", "--python", "-p", "--project", "--directory", "--group",
                   "--extra"}),
    ),
    "poetry": ("run", frozenset(), frozenset()),
    "pipenv": ("run", frozenset(), frozenset()),
    "pnpm": ("exec", frozenset(), frozenset()),
    "npx": (
        None,
        frozenset({"-y", "--yes", "--no-install", "--"}),
        frozenset({"-p", "--package"}),
    ),
}

_TEST_HEADS = frozenset({"pytest", "py.test", "jest", "vitest"})
_LINT_HEADS = frozenset({
    "eslint", "tsc", "mypy", "pyright", "pylint", "flake8", "shellcheck", "golangci-lint",
})
# head basename -> {the word after it: kind}
_SUBCOMMAND_HEADS: dict[str, dict[str, str]] = {
    "ruff": {"check": _LINT_KIND},
    "bun": {"test": _TEST_KIND},
    "cargo": {"test": _TEST_KIND, "clippy": _LINT_KIND},
    "go": {"test": _TEST_KIND, "vet": _LINT_KIND},
    "bash": {"-n": _LINT_KIND},  # a syntax check: lint, never a test run
}
_BOTH_KINDS = frozenset({_TEST_KIND, _LINT_KIND})
# prefix of a package script name or exact `make` target -> kinds
_SCRIPT_PREFIX_KINDS: tuple[tuple[str, frozenset[str]], ...] = (
    ("test", frozenset({_TEST_KIND})),
    ("lint", frozenset({_LINT_KIND})),
    ("typecheck", frozenset({_LINT_KIND})),
    ("type-check", frozenset({_LINT_KIND})),
    ("check", _BOTH_KINDS),
)
_MAKE_TARGET_KINDS: dict[str, frozenset[str]] = {
    "test": frozenset({_TEST_KIND}),
    "lint": frozenset({_LINT_KIND}),
    "check": _BOTH_KINDS,
}
_MAKE_VALUE_FLAGS = frozenset({"-C", "-f"})
_MAKE_FLAGS = frozenset({"-s", "-k", "-j"})
# script runners: the words after which a script name is read (None: directly)
_SCRIPT_RUNNERS: dict[str, tuple[str | None, ...]] = {
    "npm": ("run",),
    "pnpm": ("run", None),
    "yarn": ("run", None),
    "bun": ("run",),
}
_NPM_TEST_RUNNERS = frozenset({"npm", "pnpm", "yarn"})

# Flags that make a runner exit 0 without verifying anything.
_NON_VERIFYING_FLAGS = frozenset({
    "--collect-only", "--co", "--setup-plan", "--setup-only", "--fixtures", "--markers",
    "--exit-zero", "--show-files", "--show-settings", "--no-run", "--if-present",
    "--passWithNoTests", "--listTests", "--list", "--dry-run", "--help", "-h",
    "--version", "-V",
    "--collectonly", "--fixtures-per-test", "--funcargs", "--print-config", "--env-info",
    "--init", "--showConfig", "--listFilesOnly", "--install-types", "--just-print",
    "--recon", "--question",
})
# The same, for flags that only mean it to ONE runner (`pytest -q`, `pytest -c
# FILE` and `pytest -n 4` are ordinary runs). head basename -> flags, matched
# anywhere behind the head, bare or as `flag=value`.
_HEAD_NON_VERIFYING_FLAGS: dict[str, frozenset[str]] = {
    "make": frozenset({"-n", "-q", "-i"}),
    "go": frozenset({"-list", "-c"}),
    "ruff": frozenset({"-e"}),
    "bash": frozenset({"-c"}),
}
_PYTEST_HEADS = frozenset({"pytest", "py.test"})
# Options handed to pytest from outside its visible command line: what they
# hold is not judged, so a run that takes them is not counted.
_PYTEST_ADDOPTS_ASSIGNMENT = "PYTEST_ADDOPTS="
_PYTEST_ADDOPTS_OVERRIDES = ("addopts=", "-oaddopts=", "--override-ini=addopts=")


def _runs_without_verifying(name: str, arguments: list[str]) -> bool:
    """True when the runner *name* gets an argument that makes it exit 0 unverified."""
    flags = _HEAD_NON_VERIFYING_FLAGS.get(name, frozenset())
    if any(argument.split("=", 1)[0] in flags for argument in arguments):
        return True
    if name in _PYTEST_HEADS:
        return any(argument.startswith(_PYTEST_ADDOPTS_OVERRIDES) for argument in arguments)
    if name == "bash" and arguments[:1] == ["-n"]:
        # `bash -n` with no file checks its stdin, which the scan does not see.
        return all(argument.startswith("-") for argument in arguments[1:])
    return False


def _basename(token: str) -> str:
    return token.rsplit("/", 1)[-1]


# More prefixes than this in front of one segment's head: not classified. No
# real command stacks that many, and the bound keeps the work per segment small.
_MAX_PREFIXES = 16

# A command holding one of these words runs (part of) itself inside a loop, a
# conditional, a `[[ ... ]]` test or a function body, where a runner may never
# run or its result is not the command's. Such a command is not classified.
_UNCOUNTED_CONSTRUCT_WORDS = frozenset({
    "do", "then", "else", "elif", "case", "[[", "function",
})


def _wrapper_end(name: str, tokens: list[str], start: int) -> int | None:
    """Index of the first token behind the wrapper *name* at ``tokens[start]``.

    None when it is no wrapper. A flag that is not in the wrapper's row is
    where the result points, so that flag becomes the head and the segment
    classifies as nothing. Reads *tokens* in place: no copies.
    """
    wrapper = _VERIFICATION_WRAPPERS.get(name)
    if wrapper is None:
        return None
    subcommand, flags, value_flags = wrapper
    count = len(tokens)
    index = start + 1
    if subcommand is not None:
        if index >= count or tokens[index] != subcommand:
            return None
        index += 1
    while index < count:
        token = tokens[index]
        if token in flags or (name == "env" and _ASSIGNMENT_RE.match(token)):
            index += 1
        elif token in value_flags:
            index += 2
        else:
            break
    if name == "timeout":
        if index >= count or not _TIMEOUT_DURATION_RE.match(tokens[index]):
            return count
        index += 1
    return min(index, count)


def _head_position(segment: list[str]) -> tuple[int, bool] | None:
    """Where the head of *segment* starts, behind `!`, `NAME=value` and wrappers.

    Returns ``(index of the head, the head is a module run by `python -m`)``,
    or None when more than _MAX_PREFIXES prefixes lead the segment. `python
    -m` ends the stripping: the module must follow it directly.

    One pass with an index: the time is linear in the segment, whatever it holds.
    """
    count = len(segment)
    index = 0
    for _ in range(_MAX_PREFIXES + 1):
        if index >= count:
            return index, False
        first = segment[index]
        if first == _NEGATION or _ASSIGNMENT_RE.match(first):
            index += 1
            continue
        name = _basename(first)
        if _PYTHON_RE.match(name) and index + 1 < count and segment[index + 1] == "-m":
            return index + 2, True
        after_wrapper = _wrapper_end(name, segment, index)
        if after_wrapper is None:
            return index, False
        index = after_wrapper
    return None


def _has_uncounted_construct(segments: list[list[str]]) -> bool:
    """True when the command holds a loop, conditional, `[[` or function definition."""
    previous = ""
    for segment in segments:
        for token in segment:
            if token in _UNCOUNTED_CONSTRUCT_WORDS:
                return True
            if token == ")" and previous.endswith("("):
                return True  # `name() { ...` / `name () { ...`: a function definition
            previous = token
    return False


def _script_kinds(script: str | None) -> frozenset[str]:
    if script is None:
        return frozenset()
    for prefix, kinds in _SCRIPT_PREFIX_KINDS:
        if script.startswith(prefix):
            return kinds
    return frozenset()


def _make_kinds(arguments: list[str]) -> frozenset[str]:
    """Kinds of the first `make` target, after the flags the grammar skips."""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in _MAKE_VALUE_FLAGS:
            index += 2
        elif token in _MAKE_FLAGS or _MAKE_JOBS_RE.match(token):
            index += 1
        else:
            break
    if index >= len(arguments):
        return frozenset()
    return _MAKE_TARGET_KINDS.get(arguments[index], frozenset())


def _package_script_kinds(name: str, arguments: list[str]) -> frozenset[str]:
    """Kinds of `npm test` / `<runner> run <script>` / `pnpm <script>` and the like."""
    first = arguments[0] if arguments else None
    if name in _NPM_TEST_RUNNERS and first == "test":
        return frozenset({_TEST_KIND})
    for lead in _SCRIPT_RUNNERS[name]:
        if lead is None:
            return _script_kinds(first)
        if first == lead:
            return _script_kinds(arguments[1] if len(arguments) > 1 else None)
    return frozenset()


# script runner -> the flags that name the directory it runs in. Written
# `flag <dir>`; the long ones also `flag=<dir>`.
_RUNNER_DIRECTORY_FLAGS: dict[str, frozenset[str]] = {
    "npm": frozenset({"--prefix"}),
    "pnpm": frozenset({"-C", "--dir"}),
    "yarn": frozenset({"--cwd"}),
    "bun": frozenset({"--cwd"}),
}


def _without_directory_flag(name: str, arguments: list[str]) -> list[str]:
    """*arguments* of the script runner *name* without ONE leading directory flag.

    `npm --prefix /abs test` reads as `npm test`. Only a flag in the first
    position is skipped, with its value; a flag with no value leaves nothing
    behind it, and a second directory flag is left where it is, so neither
    classifies.
    """
    flags = _RUNNER_DIRECTORY_FLAGS.get(name)
    if not flags or not arguments:
        return arguments
    first = arguments[0]
    if first in flags:
        return arguments[2:]
    flag, separator, value = first.partition("=")
    if separator and value and flag in flags and flag.startswith("--"):
        return arguments[1:]
    return arguments


def _head_kinds(tokens: list[str], is_python_module: bool) -> frozenset[str]:
    """Kinds of the runner at the front of *tokens* (prefixes already stripped)."""
    if not tokens:
        return frozenset()
    name = _basename(tokens[0])
    arguments = tokens[1:]
    if _runs_without_verifying(name, arguments):
        return frozenset()
    arguments = _without_directory_flag(name, arguments)
    if name == "unittest":
        return frozenset({_TEST_KIND}) if is_python_module else frozenset()
    if name in _TEST_HEADS:
        return frozenset({_TEST_KIND})
    if name in _LINT_HEADS:
        return frozenset({_LINT_KIND})
    if name == "cargo" and arguments and arguments[0].startswith("+"):
        arguments = arguments[1:]
    if name in _SUBCOMMAND_HEADS and arguments:
        kind = _SUBCOMMAND_HEADS[name].get(arguments[0])
        if kind is not None:
            return frozenset({kind})
    if name in _SCRIPT_RUNNERS:
        return _package_script_kinds(name, arguments)
    if name == "make":
        return _make_kinds(arguments)
    return frozenset()


def _segment_kinds(segment: list[str]) -> frozenset[str]:
    if any(token in _NON_VERIFYING_FLAGS for token in segment):
        return frozenset()
    position = _head_position(segment)
    if position is None:
        return frozenset()
    head_index, is_python_module = position
    if any(token.startswith(_PYTEST_ADDOPTS_ASSIGNMENT) for token in segment[:head_index]):
        return frozenset()
    return _head_kinds(segment[head_index:], is_python_module)


def classify(command: str) -> set[str]:
    """Which kinds of verification *command* runs: a subset of {"test", "lint"}.

    The command line is cut into segments by `git.and_segments`, at each `&&`
    OPERATOR. A quoted or escaped `&&` (`echo '&&' pytest`) is an argument and
    cuts nothing. A command that cannot be parsed classifies as nothing.

    Each segment is read from its head:

    1. Prefixes are stripped: `!`, `NAME=value`, and the wrappers in
       `_VERIFICATION_WRAPPERS` (`rtk`, `time`, `env`, `timeout DURATION`,
       `uv run`, `poetry run`, `pipenv run`, `pnpm exec`, `npx`, and
       `python[N] -m`, recognised by basename) with only the flags listed
       there. Any other flag after a wrapper: not classified. More than
       `_MAX_PREFIXES` prefixes in front of one head: not classified.
    2. The head is the basename of the first token left, plus the next token
       where the tables say so (`ruff check`, `cargo test`, `go vet`,
       `bash -n`, `npm run <script>`, `make <target>`). Whole tokens only.
    3. A segment holding one of `_NON_VERIFYING_FLAGS` (`--collect-only`,
       `--exit-zero`, `--help`, ...) does not count. Nor does a runner given
       one of its own such flags (`_HEAD_NON_VERIFYING_FLAGS`: `make -n`,
       `go test -c`, `ruff check -e`, `bash -n -c`), `bash -n` with no file,
       or a pytest run that takes options from outside its command line
       (a `PYTEST_ADDOPTS=` assignment in front, `-o addopts=...`).

    The result is the union over the segments.

    What is NOT counted, because the runner is not the head of a segment:
      * a runner behind `;`, `|`, `||`, `&` or a newline (`echo hi; pytest`);
      * a runner directly behind an opening `(` or `{` (`(pytest)`,
        `{ pytest; }`). One behind an `&&` inside such a group IS counted
        (`(cd sub && pytest)` is a real run in a subshell);
      * anything inside `$( ... )` or backticks, or in a heredoc fed to a
        shell: those are commands of their own and are in no segment, also
        when they hold an `&&` (`echo $(true && pytest)`).

    And a command classifies as nothing AS A WHOLE when any token of it is one
    of `_UNCOUNTED_CONSTRUCT_WORDS` (`do`, `then`, `else`, `elif`, `case`,
    `[[`, `function`) or it defines a function (`name() { ... }`): inside a
    loop, a conditional, a `[[ ... ]]` test or a function body a runner may
    never run. The rule is by token, so it is deliberately blunt: a runner
    elsewhere in such a command (`pytest -q && if ...; then ...; fi`) and a
    command with one of those words as a plain argument (`grep then f &&
    pytest`) are not counted either.

    Never raises.
    """
    segments, parsed = git.and_segments(command)
    if not parsed or _has_uncounted_construct(segments):
        return set()
    kinds: set[str] = set()
    for segment in segments:
        kinds |= _segment_kinds(segment)
    return kinds


def is_verification(command: str) -> bool:
    return bool(classify(command))


def is_commit_or_push(command: str) -> bool:
    return git.has_git_subcommand(command, "commit", "push")


def branch_gated_operations(command: str) -> set[str]:
    """Return the git operations in *command* that the branch gate must judge.

    A commit, merge or rebase anywhere in the command; a pull that is not
    `--ff-only`; a push, unless every push in the command only deletes remote
    branches. Scans every git invocation in the chain rather than only the
    first, so `git add f && git commit -m x` is seen as a commit.

    Left out on purpose: `git pull --ff-only` only moves a branch forward to
    what the remote already has, and a delete-only push writes no commit
    anywhere (whether it may delete THAT branch is classify_push's question).
    """
    return git.branch_gated_operations(command)


def is_checked_commit_or_push(command: str) -> bool:
    """True iff *command* has a commit, or a push that is not delete-only.

    These are the operations the digest-sync gate and the verification
    checklist apply to. A delete-only push chained with a commit is still
    checked for the commit.
    """
    subcommands = git.git_subcommands(command)
    if "commit" in subcommands:
        return True
    return "push" in subcommands and not is_delete_only_push(command)


def is_delete_only_push(command: str) -> bool:
    """Return True iff EVERY push in command deletes remote branches and nothing else.

    Two supported forms:
    - Flag form:   git push [opts] --delete|-d <remote> <branch>...
    - Colon form:  git push [opts] <remote> :<ref>... (every refspec starts with ':')

    Mixed pushes (some refspecs are deletions, some are normal) return False so
    the safety guards still apply, and so does a command with a second push
    that is not a deletion. On any parsing uncertainty, returns False
    (fail-safe: guards stay ON).

    This only says the push sends no commits. It does not say the deletion is
    allowed: git.classify_push refuses `:main` and `--delete main`.
    """
    return git.is_delete_only_push(command)


def extract_commit_message(command: str) -> str | None:
    """Extract commit message from git commit command.

    Handles -m "msg", -m 'msg', -F file, --file=file, and HEREDOC patterns.
    Returns None if the message cannot be extracted.
    """
    # Check for HEREDOC pattern: -m "$(cat <<'EOF'\n...\nEOF\n)"
    heredoc_match = re.search(
        r"-m\s+\"\$\(cat\s+<<'?(\w+)'?\s*\n(.*?)\n\1\s*\)\"",
        command, re.DOTALL
    )
    if heredoc_match:
        return heredoc_match.group(2).strip()

    # Check -F / --file= (read the file contents)
    file_patterns = [
        re.compile(r'-F\s+"([^"]*)"'),
        re.compile(r"-F\s+'([^']*)'"),
        re.compile(r'-F\s+(\S+)'),
        re.compile(r'--file="([^"]*)"'),
        re.compile(r"--file='([^']*)'"),
        re.compile(r'--file=(\S+)'),
    ]
    for pattern in file_patterns:
        match = pattern.search(command)
        if match:
            filepath = match.group(1)
            try:
                with open(filepath) as f:
                    return f.read().strip()
            except (OSError, IOError):
                return None  # Can't read file = can't validate

    # Existing -m patterns
    patterns = [
        re.compile(r'-m\s+"([^"]*)"'),
        re.compile(r"-m\s+'([^']*)'"),
        re.compile(r'-m\s+(\S+)'),
    ]
    for pattern in patterns:
        match = pattern.search(command)
        if match:
            return match.group(1)
    return None


def _package_json_has_verification_script(path: str) -> bool:
    """Return True iff a package.json declares a runnable test/lint/typecheck script.

    Fail-safe: returns True (assume verification IS required) on any read/parse
    error — better to over-require verification than to silently exempt a repo
    that may have test infrastructure we cannot inspect.
    """
    import json as _json

    VERIFY_SCRIPT_KEYS = (
        "test", "lint", "typecheck", "type-check", "check",
        "tsc", "eslint", "vitest", "jest",
    )
    try:
        with open(path) as fh:
            data = _json.load(fh)
        scripts = data.get("scripts", {})
        if not isinstance(scripts, dict):
            return False
        keys = [k.lower() for k in scripts.keys()]
        return any(any(vk in k for vk in VERIFY_SCRIPT_KEYS) for k in keys)
    except (OSError, ValueError):
        return True  # fail-safe: cannot read → assume verification required


def has_project_infrastructure(root: str | None = None) -> bool:
    """Check if a repo root has build/test infrastructure (not docs-only).

    A script-less package.json (one with no test/lint/typecheck keys in
    ``scripts``) is explicitly excluded: it provides no runnable verification
    command and would make the checklist permanently un-satisfiable.  All
    other PROJECT_MARKERS are accepted unconditionally.

    Args:
        root: Directory to inspect for project markers. Defaults to
            os.getcwd() to preserve legacy call sites.
    """
    if root is None:
        root = os.getcwd()
    for m in PROJECT_MARKERS:
        marker_path = os.path.join(root, m)
        if not os.path.exists(marker_path):
            continue
        if m == "package.json" and not _package_json_has_verification_script(marker_path):
            continue  # script-less package.json provides no runnable verification
        return True
    return any(glob.glob(os.path.join(root, g)) for g in GLOB_MARKERS)


def resolve_commit_target_root(command: str) -> str:
    """Resolve the repo root the commit actually targets.

    Parses a leading `cd <path>` from the command (the harness runs commits as
    `cd /abs/path && git commit ...`, and that `cd` does NOT affect the hook
    process cwd), then resolves that directory to its git repo root. Falls back
    to the candidate directory itself when it is not inside a git repo, which
    keeps the docs-only check fail-safe: an unresolvable code dir with markers
    still requires verification.
    """
    target_dir = git.resolve_command_target_dir(command)
    repo_root = git.resolve_repo_root(target_dir)
    return repo_root if repo_root is not None else target_dir


# Documentation file extensions that are safe to commit without test/lint checks.
_DOCS_EXTENSIONS = {".md", ".markdown", ".txt", ".rst", ".adoc"}


def is_pointer_only_commit(command: str, target_root: str) -> bool:
    """Return True iff command is a git commit and every staged entry is a submodule pointer.

    A submodule pointer (gitlink) has mode 160000 in the destination-mode field of
    ``git diff --cached --raw`` output. The raw format per entry is::

        :<old-mode> <new-mode> <old-sha> <new-sha> <status>\\t<path>

    The destination mode (new-mode) is the second space-separated field on the
    colon-prefixed metadata line. An entry is a gitlink when that field equals
    ``160000``.

    Fail-safe: returns False on any subprocess error, timeout, empty staged list,
    non-commit command, or mixed staged content. Never raises.

    Args:
        command:     The full bash command string (e.g. "cd /repo && git commit -m ...").
        target_root: The repo root to inspect for staged entries.
    """
    # Only exempt git commit — pushes are out of scope.
    if not git.has_git_subcommand(command, "commit"):
        return False

    try:
        result = subprocess.run(
            ["git", "-C", target_root, "diff", "--cached", "--raw"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False

        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    except (subprocess.SubprocessError, OSError, ValueError):
        return False

    # Fail-safe: nothing staged → cannot confirm pointer-only → apply checklist.
    if not lines:
        return False

    for line in lines:
        # Each raw-format metadata line starts with ':'.
        if not line.startswith(":"):
            return False
        # Format: :<old-mode> <new-mode> <old-sha> <new-sha> <status>\t<path>
        # The destination mode is the 2nd whitespace-separated field.
        try:
            parts = line[1:].split()  # strip leading ':'
            dest_mode = parts[1]
        except (IndexError, ValueError):
            return False
        if dest_mode != "160000":
            return False

    return True


def is_docs_only_commit(command: str, target_root: str) -> bool:
    """Return True iff command is a git commit and every staged file is documentation.

    Fail-safe: returns False on any subprocess error, timeout, empty staged list,
    non-commit command, or mixed code+docs staging. Never raises.

    Args:
        command:     The full bash command string (e.g. "cd /repo && git commit -m ...").
        target_root: The repo root to inspect for staged files.
    """
    # Only exempt git commit — pushes are out of scope.
    if not git.has_git_subcommand(command, "commit"):
        return False

    try:
        result = subprocess.run(
            ["git", "-C", target_root, "diff", "--cached", "--name-only"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False

        staged_files = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    except (subprocess.SubprocessError, OSError, ValueError):
        return False

    # Fail-safe: nothing staged → cannot confirm docs-only → apply checklist.
    if not staged_files:
        return False

    return all(
        Path(f).suffix.lower() in _DOCS_EXTENSIONS
        for f in staged_files
    )


# Repo-relative paths/prefixes whose staging makes a codex digest stale-able.
# TWO digest faces share the same entries/generator: design (author-facing
# "what to do") and review (reviewer-facing "what to check"). Either face can
# drift independently, so both are gate-relevant paths.
_CODEX_ENTRIES_PREFIX = "skills/second-opinion/codex-learnings.d/"
_CODEX_DIGEST_PATH = "skills/second-opinion/codex-learnings-digest.md"
_CODEX_REVIEW_DIGEST_PATH = "skills/second-opinion/codex-learnings-review-digest.md"
_CODEX_DIGEST_SCRIPT = "skills/second-opinion/scripts/build-digest.py"


def _staged_touches_codex_digest_inputs(staged_files: list[str]) -> bool:
    """Return True iff any staged path is a codex digest INPUT (either face).

    A digest input is any of:
      * a codex entry ``.md`` under ``skills/second-opinion/codex-learnings.d/``,
      * the design digest ``skills/second-opinion/codex-learnings-digest.md``,
      * the review digest ``skills/second-opinion/codex-learnings-review-digest.md``,
      * the GENERATOR script ``skills/second-opinion/scripts/build-digest.py``
        (its sort / extraction / format logic changes the rendering, so a
        staged edit to it can silently leave a committed digest stale).

    Match is tolerant of an optional leading path segment (e.g. a submodule
    prefix) via the same segment-aligned style used by the other helpers.
    """
    for f in staged_files:
        norm = f.strip()
        if not norm:
            continue
        if norm == _CODEX_DIGEST_PATH or norm.endswith("/" + _CODEX_DIGEST_PATH):
            return True
        if norm == _CODEX_REVIEW_DIGEST_PATH or norm.endswith("/" + _CODEX_REVIEW_DIGEST_PATH):
            return True
        if norm == _CODEX_DIGEST_SCRIPT or norm.endswith("/" + _CODEX_DIGEST_SCRIPT):
            return True
        idx = norm.find(_CODEX_ENTRIES_PREFIX)
        if (idx == 0 or (idx > 0 and norm[idx - 1] == "/")) and norm.endswith(".md"):
            return True
    return False


# The four codex digest-input paths, repo-relative. Enumerated for ls-files
# scoping when materializing the tracked working tree.
_CODEX_TRACKED_PATHS = [
    _CODEX_ENTRIES_PREFIX.rstrip("/"),
    _CODEX_DIGEST_PATH,
    _CODEX_REVIEW_DIGEST_PATH,
    _CODEX_DIGEST_SCRIPT,
]


def _materialize_codex_tree(target_root: str) -> str | None:
    """Materialize the TRACKED WORKING-TREE content of the codex paths into a temp dir.

    Mode-INDEPENDENT: this always copies the WORKING-TREE content of the tracked
    codex files, regardless of whether the commit is plain or ``-a``. There is no
    index branching and no command-string parsing — enumeration is via
    ``git ls-files`` (tracked paths only, so untracked drafts are EXCLUDED), and
    each tracked file is copied straight from the working tree.

    A tracked file missing from the working tree (deleted) is skipped (correctly
    absent). Untracked draft entries under the codex dir are never copied because
    ``ls-files`` does not list them.

    OWNERSHIP / CLEANUP: this function creates the temp dir and is responsible for
    removing it on EVERY error path before returning None (no leak). On SUCCESS it
    returns the temp dir path and the CALLER owns cleanup.

    Returns the temp dir path on success, or None on ANY error (fail OPEN).
    """
    try:
        listed = subprocess.run(
            ["git", "-C", target_root, "ls-files", "--", *_CODEX_TRACKED_PATHS],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    if listed.returncode != 0:
        return None

    paths = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    if not paths:
        return None  # nothing tracked under codex paths → cannot materialize

    # mkdtemp can raise OSError (e.g. $TMPDIR unwritable/full). Wrap it so an
    # infra failure fails OPEN rather than propagating to the hook's top-level
    # block-on-exception handler.
    try:
        temp_dir = tempfile.mkdtemp(prefix="codex-digest-gate-")
    except OSError:
        return None

    # From here on the temp dir EXISTS; every error path must remove it before
    # returning None so no temp dir leaks.
    try:
        for rel in paths:
            src = Path(target_root) / rel
            if not src.is_file():
                continue  # tracked-deleted → correctly absent
            dst = Path(temp_dir) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
    except (OSError, ValueError):
        shutil.rmtree(temp_dir, ignore_errors=True)
        return None
    return temp_dir


def _run_digest_check(target_root: str, face: str = "design"):
    """Run build-digest.py --face <face> --check against the tracked WORKING-TREE content.

    Returns the completed subprocess (caller inspects returncode / stderr), or
    None on ANY failure (infra hiccup or materialization error → fail OPEN).

    Materializes a temp tree mirroring the tracked codex working tree (untracked
    files excluded) and runs the check against it. ``face`` selects which
    digest (``design`` or ``review``) is checked; the caller is responsible for
    calling this once per face — see ``check_codex_digest_sync``.

    DELIBERATE DESIGN CHOICE (Codex #2 declined): the ON-DISK generator
    (``<root>/skills/second-opinion/scripts/build-digest.py``) is the TRUSTED
    renderer. We do NOT execute a materialized/staged copy of the generator, even
    though doing so would catch the marginal edge case of a generator change
    combined with a further edit. Running unreviewed code inside a
    commit-BLOCKING security hook is a trust-surface expansion the
    harness-engineer review explicitly flagged; security outweighs that marginal
    accuracy gain. The temp dir is always cleaned up.
    """
    temp_dir = _materialize_codex_tree(target_root)
    if temp_dir is None:
        return None
    try:
        # Always use the ON-DISK generator (trusted renderer), never the
        # materialized copy — see docstring (Codex #2 declined: do not execute
        # materialized code in a blocking security hook; security > marginal
        # accuracy).
        script = Path(target_root) / _CODEX_DIGEST_SCRIPT
        entries_dir = Path(temp_dir) / _CODEX_ENTRIES_PREFIX.rstrip("/")
        digest_rel = _CODEX_REVIEW_DIGEST_PATH if face == "review" else _CODEX_DIGEST_PATH
        digest_path = Path(temp_dir) / digest_rel
        try:
            return subprocess.run(
                ["python3", str(script), "--face", face, "--check",
                 "--entries-dir", str(entries_dir),
                 "--digest-path", str(digest_path)],
                cwd=target_root,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (subprocess.SubprocessError, OSError, ValueError):
            return None
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def check_codex_digest_sync(command: str, target_root: str) -> str | None:
    """Return a block message iff a committed codex digest is known-stale.

    Runs ``build-digest.py --check`` INLINE, ONCE PER FACE (design AND
    review), so a commit that touches a codex learnings entry (or either
    digest) cannot land with a stale digest. Because entries and the digests
    are all ``.md`` files, this gate MUST run before the docs-only early
    return in the verification checklist (which would otherwise skip the
    check entirely for an entries-only commit).

    BOTH FACES, INDEPENDENTLY, NO EARLY RETURN: the design and review digests
    are checked separately and the results combined — an in-sync design face
    does NOT short-circuit the review-face check (19b2: an early return here
    would shadow the second gate). The commit is blocked if EITHER face is
    stale; the block message names which face(s) drifted.

    GRAMMAR-FREE BY DESIGN — checks the TRACKED WORKING TREE, not the index.
    The gate does NOT parse the ``git commit`` command string to detect ``-a`` /
    ``--all`` or any other flag, and it does NOT materialize the index. It always
    evaluates the WORKING-TREE content of the TRACKED codex files (untracked
    files excluded via ``git ls-files``). This is a DELIBERATE design choice:
    detecting commit modes by parsing the command string is the C10
    command-grammar-completeness anti-pattern (``git -c k=v commit``,
    ``-S<keyid>``, clustered short flags, …) — an unwinnable arms race that
    cross-model review kept finding edge cases in. A grammar-free, mode-
    independent working-tree check is simpler and robust.

    TRADEOFF — conservative FALSE-BLOCK on partial staging. Because the check is
    against the tracked working tree rather than the staged index, one unusual
    case false-blocks: you stage an in-sync entry/digest SNAPSHOT but leave a
    tracked entry modified-unstaged in the working tree. A plain ``git commit``
    would commit only the in-sync staged snapshot, yet the gate sees the dirty
    working tree and BLOCKS. This is annoying but recoverable (regenerate the
    digest + restage, or commit ``-a``) and is the CORRECT failure direction for
    a safety gate (false-block is safe; false-allow ships a stale digest). Do NOT
    "fix" this by re-introducing git-command-grammar parsing — the simplicity and
    robustness of a grammar-free check is the deliberate design choice, and the
    parsing it would require is exactly the C10 anti-pattern this rewrite removed.

    NOTE — main() calls this function only for a command that
    ``is_checked_commit_or_push`` accepts. That check reads git's global
    options, so ``git -c k=v commit`` and ``git -C <dir> commit`` reach this
    gate like a plain ``git commit``.

    Trigger / check:
      - The to-be-committed candidate set is the UNION of staged
        (``git diff --cached --name-only``) and tracked-unstaged-modified
        (``git diff --name-only``) files. This covers both plain commits (staged)
        and ``git commit -a`` (tracked-modified) WITHOUT parsing ``-a``.
      - The check runs only if that set includes a codex entry ``.md``, the
        digest, or the generator script.

    Behavior:
      - Returns None (do not block) unless the command is a ``git commit``
        (pushes/merges are out of scope) AND a codex digest input is in the
        candidate set.
      - Returns None (fail OPEN) if the generator script is absent — this repo
        is not the codex repo.
      - Fail-CLOSED (returns a block message) ONLY when ``--check`` exits with
        the DEDICATED digest-problem code 3 (the script ran cleanly and
        reported drift / a missing digest / entry errors).
      - On ANY OTHER outcome — returncode 0 (in sync), returncode 1 (a Python
        crash / syntax error: the generator itself is broken), an unexpected
        returncode, a subprocess error / timeout / OSError, OR any
        materialization failure (mkdtemp / ls-files / copy) — returns None (fail
        OPEN). A broken generator or infra hiccup must never block a commit; only
        a cleanly-determined stale digest does.

    Args:
        command:     The full bash command string (e.g. "cd /repo && git commit -m ...").
        target_root: The repo root to inspect for changed files and to run from.
    """
    # Only the commit case is in scope; pushes/merges are a no-op here.
    if not git.has_git_subcommand(command, "commit"):
        return None

    # Candidate set: union of staged AND tracked-unstaged-modified files. This
    # covers plain commits (staged) and `git commit -a` (tracked-modified)
    # without parsing the command string for `-a`.
    try:
        staged = subprocess.run(
            ["git", "-C", target_root, "diff", "--cached", "--name-only"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if staged.returncode != 0:
            return None  # cannot read staged set → fail open

        tracked_mod = subprocess.run(
            ["git", "-C", target_root, "diff", "--name-only"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if tracked_mod.returncode != 0:
            return None  # cannot read tracked-modified set → fail open

        candidate_files = [
            line.strip()
            for line in (staged.stdout + tracked_mod.stdout).splitlines()
            if line.strip()
        ]
    except (subprocess.SubprocessError, OSError, ValueError):
        return None  # fail open

    if not candidate_files or not _staged_touches_codex_digest_inputs(candidate_files):
        return None  # gate does not apply

    script_path = Path(target_root) / _CODEX_DIGEST_SCRIPT
    if not script_path.exists():
        return None  # not the codex repo / script absent → fail open

    # Check BOTH faces INDEPENDENTLY. Deliberately NO early return after the
    # design check passes — see docstring (19b2: an early return here would
    # shadow the review-face gate).
    check_design = _run_digest_check(target_root, face="design")
    check_review = _run_digest_check(target_root, face="review")

    # Block ONLY on the dedicated digest-problem code 3 (a clean run that
    # determined the digest is stale / missing / has entry errors). Fail OPEN
    # on 0 (in sync), 1 (the generator crashed / syntax error), None (infra /
    # materialization failure), and all other returncodes — a broken
    # generator or infra hiccup must never block a commit.
    design_stale = check_design is not None and check_design.returncode == 3
    review_stale = check_review is not None and check_review.returncode == 3

    if not design_stale and not review_stale:
        return None

    def _fmt_diff(completed) -> str:
        diff = (completed.stderr or "").strip()
        if len(diff) > 2000:
            diff = diff[:2000] + "\n... (diff truncated)"
        return diff

    msg = (
        "CODEX DIGEST STALE\n\n"
        "A committed codex digest is stale relative to the codex-learnings.d "
        "entry files being committed.\n\n"
        "Fix: run build-digest.py to regenerate the digest, then re-commit "
        "(add --face review for the review digest).\n\n"
        "Known rationalization: 'the entry change is trivial' — a stale "
        "digest silently feeds agents the OLD design/review defaults.\n"
    )
    if design_stale:
        msg += "\n[design face] skills/second-opinion/codex-learnings-digest.md is stale.\n"
        diff = _fmt_diff(check_design)
        if diff:
            msg += f"--check reported:\n{diff}\n"
    if review_stale:
        msg += "\n[review face] skills/second-opinion/codex-learnings-review-digest.md is stale.\n"
        diff = _fmt_diff(check_review)
        if diff:
            msg += f"--check reported:\n{diff}\n"
    return msg



# ---------------------------------------------------------------------------
# Node / nvm hygiene
# ---------------------------------------------------------------------------

_NVM_SOURCE_RE = re.compile(
    r'(?:^|[;&|])\s*(?:source|\.)\s+[^\s;&|]*nvm\.sh', re.IGNORECASE)
_NVM_CMD_RE = re.compile(r'(?:^|[;&|])\s*nvm(?:\s|$)', re.IGNORECASE)


def _is_nvm_bootstrap(command: str) -> bool:
    """True iff the command sources nvm or invokes `nvm` (e.g. `nvm use`).

    Agents do this reflexively to "set up node", but node (v20.19.6) is already on
    PATH in every session, and `source` evaluates arbitrary shell code so it can
    never be auto-approved -- it dead-ends / prompts the user every time. Blocking it
    (with a redirect to run node directly) is the structural fix for that recurring
    prompt. Self-guards; never raises (a raise here would hit the block-closed
    top-level handler).
    """
    try:
        return bool(_NVM_SOURCE_RE.search(command) or _NVM_CMD_RE.search(command))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _prune_verifications(verifications: list) -> list:
    """Bound the verification log by RECENCY WINDOW first, then a high safety cap.

    Drops entries older than RECENCY_WINDOW_SECONDS (the window the checklist
    reads), then applies MAX_VERIFICATIONS as a pure safety backstop against
    unbounded growth. Under realistic churn every in-window entry is retained --
    this fixes the false 'tests not run' block where the old blunt [-20:] cap
    evicted a still-valid in-window pytest pass once >20 verification commands ran
    inside the window. A PATHOLOGICAL rate of more than MAX_VERIFICATIONS commands
    inside a single window trims the OLDEST in-window entries; that fails toward
    OVER-blocking (a genuine pass could be dropped and a commit wrongly blocked),
    never toward under-blocking, so it is the safe direction."""
    now = time.time()
    in_window = [
        v for v in verifications
        if isinstance(v, dict) and _is_finite_number(v.get("time"))
        and now - v["time"] < RECENCY_WINDOW_SECONDS
    ]
    return in_window[-MAX_VERIFICATIONS:]


# ---------------------------------------------------------------------------
# Verification state: which test and lint runs were seen to pass
# ---------------------------------------------------------------------------
# One entry per run: {"command", "time", "tool_use_id", "kinds", "status"}.
# The PreToolUse event of the call appends it as pending. The PostToolUse event
# of the same call turns it into passed: Claude Code sends that event only when
# the command exited 0, or when the call was backgrounded or hit the Bash
# timeout, and then the event says so (payloads:
# docs/reports/2026-12-30-hook-contract-probe.md). So a run that failed, was
# interrupted, or was never seen to finish simply stays pending.
_VERIFICATION_STATE_PREFIX = "claude-verification"
_STATUS_PENDING = "pending"
_STATUS_PASSED = "passed"
_STATUSES = frozenset({_STATUS_PENDING, _STATUS_PASSED})
_WRITE_FAILED_SUFFIX = ".write-failed"
_WRITE_FAILED_TAIL_BYTES = 4096

# A `tool_response` key with one of these in its lower-cased name means the
# call did not finish in the foreground (`backgroundTaskId`,
# `backgroundOutputPath`, `timedOutAfterMs`). Matched by part of the name so a
# later key of the same family also fails toward "not passed".
_UNFINISHED_KEY_PARTS = ("background", "timedout", "timeout")
# None of these is in today's success payload. They are refused so that a
# later payload that reports a failure through PostToolUse cannot unlock a
# commit. Matched by lower-cased key name, so another spelling of a key
# (`IsError`, `exitStatus`) is refused too. A truthy value of one of the first
# set is a failure; a key of the second set must hold the int 0; `success`
# must not be exactly False.
_FAILURE_WHEN_TRUTHY_KEYS = frozenset({
    "is_error", "iserror", "error", "killed", "signal", "timed_out", "timedout",
})
_EXIT_STATUS_KEYS = frozenset({
    "exit_code", "exitcode", "returncode", "exit_status", "exitstatus",
})
_SUCCESS_KEY = "success"
# The characters the shell operators `;`, `|`, `||`, `&`, `|&` are made of.
_OPERATOR_CHARS = frozenset(";|&")

_RUNS_THAT_COUNT = (
    "Runs that count — tests: pytest, python -m pytest/unittest, jest, vitest, bun test, "
    "cargo test, go test, npm/pnpm/yarn test, `npm run test*`, `make test`, `make check`. "
    "Lint: ruff check, eslint, tsc, mypy, pyright, pylint, flake8, shellcheck, cargo clippy, "
    "go vet, golangci-lint, `npm run lint*`/`typecheck*`/`type-check*`, `make lint`, `make check`, `bash -n`. "
    "Wrappers understood: rtk, env, time, timeout, uv run, poetry run, pipenv run, pnpm exec, "
    "npx, python -m. The run must be its own command: no pipe, no `;`, not backgrounded, "
    "not timed out."
)
_NOT_CONFIRMED_ADVICE = (
    "It did not finish with exit status 0, or its exit status could not be observed "
    "(piped, `;`-chained, backgrounded, timed out or interrupted).\n"
    "Re-run it on its own as a plain command, with a timeout long enough for it to "
    "finish (the Bash result already contains the output and the exit code), and "
    "commit after it passes.\n\n"
    "The run named above may have been started by another agent in this session; "
    "the record is shared by the whole session.\n"
    "A failure that was already there before your change still blocks. Fix it or "
    'report it to the user; "pre-existing" is not a reason to commit.'
)
_STATE_WRITE_FAILED_MESSAGE = (
    "VERIFICATION STATE WRITE FAILED\n\n"
    "A test or lint result could not be recorded (state file locked or unwritable), "
    "so the recorded results may be out of date.\n"
    "Re-run the tests and the linter, each as its own command, then commit."
)


def _is_finite_number(value) -> bool:
    """True for an int or float that is a real number (not a bool, NaN or infinity)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return float("-inf") < value < float("inf")


def _exit_status_observable(command) -> bool:
    """True when the exit status of *command* is the exit status of the runner in it.

    False when, outside quotes, the command has a pipe (`|`, `|&`, `||`), a
    `;`, a newline, a background `&`, a `$( ... )` or a backtick, or a
    segment that starts with `!`; and when it cannot be parsed. `&&` chains
    and redirections (`> out.txt 2>&1`, `&> out.txt`) leave the status
    observable: `git.and_segments` cuts at the first and drops the second.

    Read from the scan's tokens, which have lost their quotes, so two shapes
    are refused that the shell would run as one plain command: an argument
    that is nothing but operator characters (`-k '|'`) and a quoted `$(` or
    backtick. Both fail toward "not observable".
    """
    if isinstance(command, str):
        # A newline that only ends the command line is not a second command.
        command = command.strip()
    segments, parsed = git.and_segments(command)
    if not parsed:
        return False
    has_token = False
    for segment in segments:
        # A `!` anywhere in front of the head negates it: `time ! pytest -q`
        # exits 0 when the tests fail, as `! pytest -q` does.
        position = _head_position(segment)
        if position is None or _NEGATION in segment[:position[0]]:
            return False
        for token in segment:
            has_token = True
            if "$(" in token or "`" in token:
                return False
            if token and _OPERATOR_CHARS.issuperset(token):
                return False
    return has_token


def _has_failure_marker(holder: dict) -> bool:
    """True when *holder* (the event, or its `tool_response`) reports a failure.

    Keys are compared by their lower-cased name.
    """
    for key, value in holder.items():
        name = str(key).lower()
        if name in _FAILURE_WHEN_TRUTHY_KEYS and value:
            return True
        # A value that is not an int counts as non-zero.
        if name in _EXIT_STATUS_KEYS and (
            isinstance(value, bool) or not isinstance(value, int) or value != 0
        ):
            return True
        if name == _SUCCESS_KEY and value is False:
            return True
    return False


def _post_event_shows_clean_finish(ev: dict) -> bool:
    """True when the PostToolUse event *ev* is that of a call that ran in the
    foreground to its end and reports no failure."""
    tool_input = ev.get("tool_input")
    response = ev.get("tool_response")
    if not isinstance(tool_input, dict) or not isinstance(response, dict):
        return False
    if tool_input.get("run_in_background") or response.get("interrupted"):
        return False
    for key in response:
        lowered = str(key).lower()
        if any(part in lowered for part in _UNFINISHED_KEY_PARTS):
            return False
    # Today these are only ever inside `tool_response`; at the top level they
    # are refused as well, in case a later payload moves them.
    for key, value in ev.items():
        lowered = str(key).lower()
        if "background" in lowered or (lowered == "interrupted" and value):
            return False
    return not (_has_failure_marker(ev) or _has_failure_marker(response))


def _read_verification_state() -> dict:
    """The session's verification state as stored; {} when it is missing,
    unreadable or not a JSON object. Read without the lock: every writer
    replaces the file by rename, so a reader sees one whole version."""
    try:
        loaded = state.load_state(state.get_state_file(_VERIFICATION_STATE_PREFIX), {})
    except (ValueError, RecursionError):  # not UTF-8, or JSON nested too deep to parse
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _state_is_stale(st: dict) -> bool:
    """True when nothing was written to *st* for STALE_SECONDS, or it does not say."""
    last_updated = st.get("last_updated")
    return not _is_finite_number(last_updated) or time.time() - last_updated > STALE_SECONDS


def _update_verifications(change: Callable[[list], None]) -> None:
    """Apply *change* to the session's list of runs, under the state lock.

    The list handed to *change* holds only readable in-window entries, and is
    empty when the stored state is stale or malformed. When the write does not
    happen, `state.update_state` has left a line in `<state>.write-failed`,
    which the commit gate reads: there is nothing else to do here.
    """
    def mutate(st: dict) -> None:
        entries = st.get("verifications")
        if not isinstance(entries, list) or _state_is_stale(st):
            entries = []
        entries = _prune_verifications(entries)
        change(entries)
        st["verifications"] = entries[-MAX_VERIFICATIONS:]
        st["last_updated"] = time.time()

    state.update_state(state.get_state_file(_VERIFICATION_STATE_PREFIX), {}, mutate)


def _record_pending_run(ev: dict, command: str) -> None:
    """PreToolUse: append *command* as a pending run when it is a test or lint run."""
    kinds = sorted(classify(command))
    if not kinds or is_commit_or_push(command):
        return
    tool_use_id = ev.get("tool_use_id")
    entry = {
        "command": command,
        "time": time.time(),
        "tool_use_id": tool_use_id if isinstance(tool_use_id, str) else None,
        "kinds": kinds,
        "status": _STATUS_PENDING,
    }
    _update_verifications(lambda entries: entries.append(entry))


def _record_post_tool_use(ev: dict) -> None:
    """PostToolUse: mark the run this event belongs to as passed, if it passed.

    Which entry, in this order:
      1. The event has a `tool_use_id`. Not a non-empty string: nothing is
         done. An entry with that id: that entry, whatever the event's command
         says (it is the `rtk`-rewritten one and may not classify).
      2. No `tool_use_id` key, or an id no entry has: only when the event's
         own command is a test or lint run, the most recent pending entry with
         that command, or else a new entry.
    The entry becomes passed only when the event shows a clean finish AND the
    exit status of the entry's command is the runner's; otherwise it is left
    as it is. Prints nothing.
    """
    has_id = "tool_use_id" in ev
    tool_use_id = ev.get("tool_use_id")
    if has_id and not (isinstance(tool_use_id, str) and tool_use_id):
        return
    command = event.get_command(ev)
    if not isinstance(command, str):
        command = ""
    kinds = [] if is_commit_or_push(command) else sorted(classify(command))
    if not kinds:
        # Most Bash calls end here, with no lock taken and nothing written.
        recorded = _read_verification_state().get("verifications")
        if not has_id or not isinstance(recorded, list) or not any(
            isinstance(entry, dict) and entry.get("tool_use_id") == tool_use_id
            for entry in recorded
        ):
            return
    finished_clean = _post_event_shows_clean_finish(ev)

    def settle(entries: list) -> None:
        entry = None
        if has_id:
            entry = next(
                (run for run in reversed(entries) if run.get("tool_use_id") == tool_use_id), None,
            )
        if entry is None:
            if not kinds:
                return
            entry = next(
                (run for run in reversed(entries)
                 if run.get("status") == _STATUS_PENDING and run.get("command") == command),
                None,
            )
        if entry is None:
            entry = {
                "command": command,
                "time": time.time(),
                "tool_use_id": tool_use_id,
                "kinds": kinds,
                "status": _STATUS_PENDING,
            }
            entries.append(entry)
        if finished_clean and _exit_status_observable(entry.get("command")):
            entry["status"] = _STATUS_PASSED

    _update_verifications(settle)


def _runs_in_window(st: dict, now: float) -> list[dict]:
    """The entries of *st* the gate may judge: readable, complete, inside the window.

    An entry without `kinds` or `status`, or with a value of the wrong type,
    is left out, so the gate treats it as a run that never happened.
    """
    entries = st.get("verifications")
    if not isinstance(entries, list):
        return []
    runs = []
    for entry in entries:
        if not isinstance(entry, dict) or not _is_finite_number(entry.get("time")):
            continue
        if not now - entry["time"] < RECENCY_WINDOW_SECONDS:
            continue
        status = entry.get("status")
        if (
            isinstance(entry.get("command"), str)
            and isinstance(entry.get("kinds"), list)
            and isinstance(status, str) and status in _STATUSES
        ):
            runs.append(entry)
    return runs


def _newest_write_failure(state_file: Path) -> float | None:
    """The newest time in `<state_file>.write-failed`; None when it holds none.

    Reads the end of the file only (lines are appended in time order) and
    never through a symlink.
    """
    failed = state_file.with_name(state_file.name + _WRITE_FAILED_SUFFIX)
    try:
        failure_fd = os.open(failed, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        start = max(os.fstat(failure_fd).st_size - _WRITE_FAILED_TAIL_BYTES, 0)
        lines = os.pread(failure_fd, _WRITE_FAILED_TAIL_BYTES, start).split(b"\n")
    except OSError:
        return None
    finally:
        os.close(failure_fd)
    if start:
        lines = lines[1:]  # the read began inside this line
    times = []
    for line in lines:
        try:
            value = float(line)
        except ValueError:
            continue
        if _is_finite_number(value):
            times.append(value)
    return max(times, default=None)


def _checklist_failed_message(has_tests: bool, has_lint: bool) -> str | None:
    """The block text for a commit with no test run or no lint run on record."""
    missing = []
    if not has_tests:
        missing.append("tests (npm test, pytest, cargo test, etc.)")
    if not has_lint:
        missing.append("linting/typecheck (npm run lint, tsc --noEmit, mypy, etc.)")
    if not missing:
        return None
    msg = "PRE-COMPLETION CHECKLIST FAILED\n\n"
    msg += "You are about to commit/push but have NOT run:\n"
    for m in missing:
        msg += f"  - {m}\n"
    msg += "\nYou MUST run verification before committing. "
    msg += "Golden Principle #7: Verify Before Claiming Done.\n\n"
    msg += "Known rationalizations: 'I verified by reading the code' -- reading is not running. "
    msg += "'Changes are too small for tests' -- size does not exempt verification.\n\n"
    msg += "Run the missing checks first, then retry the commit.\n"
    msg += "If tests/linting don't apply to this repo, explain why to the user.\n\n"
    return msg + _RUNS_THAT_COUNT


def _verification_block() -> str | None:
    """Why the recorded runs do not allow a commit or push; None when they do.

    In this order: no test run or no lint run inside the window; the most
    recent test run or the most recent lint run was not seen to pass; a
    recording was lost after one of those two runs.
    """
    state_file = state.get_state_file(_VERIFICATION_STATE_PREFIX)
    runs = _runs_in_window(_read_verification_state(), time.time())
    tests = [run for run in runs if _TEST_KIND in run["kinds"]]
    lint = [run for run in runs if _LINT_KIND in run["kinds"]]
    checklist = _checklist_failed_message(bool(tests), bool(lint))
    if checklist is not None:
        return checklist
    latest = [(label, of_kind[-1]) for label, of_kind in (("tests", tests), ("lint", lint)) if of_kind]
    unconfirmed = [(label, run) for label, run in latest if run["status"] != _STATUS_PASSED]
    if unconfirmed:
        named = "".join(f"Most recent {label} run: `{run['command']}`\n" for label, run in unconfirmed)
        return f"VERIFICATION NOT CONFIRMED PASSING\n\n{named}{_NOT_CONFIRMED_ADVICE}"
    newest_failure = _newest_write_failure(state_file)
    if newest_failure is not None and any(newest_failure > run["time"] for _, run in latest):
        return _STATE_WRITE_FAILED_MESSAGE
    return None


AMBIGUOUS_DIRECTORY_MESSAGE = (
    "Ambiguous working directory for a commit, merge, rebase, pull or push — "
    "the safety guard can't confirm which repo/branch it targets. That is the "
    "case when the command changes directory in a way the guard cannot follow, "
    "runs inside ( ... ), { ... } or a substitution, or names the repo with a "
    "value the shell only produces at run time.\n"
    "Run it as a SINGLE command with an absolute repo path:\n"
    "  git -C /abs/repo commit -m \"...\"\n"
    "Known rationalization: 'I know which dir it runs in' — the guard must "
    "confirm the branch itself; use the -C form so it can."
)
ON_PROTECTED_BRANCH_MESSAGE = (
    "Create a feature branch first. Direct commits to "
    "main/master are not allowed. Run: git checkout -b <feature-name>"
)
REBASE_ON_MAIN_MESSAGE = (
    "`git rebase` on main is blocked. Rebase on a feature branch, or update "
    "main with `git fetch origin main:main`."
)
PULL_ON_MAIN_MESSAGE = (
    "`git pull` on main is blocked. Use `git fetch origin main:main`, or "
    "`git pull --ff-only`."
)
CHAINED_CHECKOUT_MESSAGE = (
    "This command switches to main (or to a branch the guard cannot read) and "
    "then runs a commit, merge, rebase, pull or push in the same call. Run the "
    "checkout as its own call."
)
PUSH_TO_MAIN_MESSAGE = (
    "Direct push to main/master is not allowed from any branch. Open a PR."
)
PUSH_UNREADABLE_MESSAGE = (
    "Cannot confirm this push does not target main/master. Name the remote and "
    "branch literally, for example `git push -u origin HEAD`."
)


def _protected_branch_message(operations: set[str]) -> str:
    """The block message for *operations* run while the branch is main/master."""
    if operations & {"commit", "merge", "push"}:
        return ON_PROTECTED_BRANCH_MESSAGE
    if "rebase" in operations:
        return REBASE_ON_MAIN_MESSAGE
    return PULL_ON_MAIN_MESSAGE


def _event_cwd(ev: dict) -> str | None:
    """The working directory the event names, or None when it names none."""
    cwd = ev.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else None


def main():
    ev = event.parse_event()
    if not ev:
        return

    tool_name = event.get_tool_name(ev)
    if tool_name != "Bash":
        return

    # PostToolUse: settle the run the PreToolUse event recorded. Wrapped, and
    # silent: a recorder that fails leaves the run pending, which the commit
    # gate reads as "not seen to pass".
    if event.is_post_tool_use(ev):
        try:
            _record_post_tool_use(ev)
        except Exception:
            pass  # not recorded; never an answer to a PostToolUse event
        return

    command = event.get_command(ev)
    if not command:
        return

    # --- 0. Node/nvm hygiene: node is already on PATH; block nvm bootstrap (no prompt) ---
    # Agents reflexively run `source ~/.nvm/nvm.sh && nvm use` to "set up node"; node is
    # already on PATH and `source` can't be auto-approved, so this would dead-end/prompt.
    # block() denies WITHOUT prompting and hands the agent the reason -> it runs node directly.
    if _is_nvm_bootstrap(command):
        output.block(
            "Do NOT `source ~/.nvm/nvm.sh` or run `nvm use` -- `source` evaluates arbitrary "
            "shell code so it cannot be auto-approved (it dead-ends or prompts every time).\n"
            "Non-login shells (including Claude Code tool calls) do not source nvm automatically, "
            "so `node`/`npm`/`npx`/`codex` may not be on PATH.\n"
            "Use the absolute path instead: /Users/cevin/.nvm/versions/node/v20.19.6/bin/node\n"
            "(or the matching npm/npx/codex in that directory).\n"
            "If the absolute path also fails, report BLOCKED -- do not attempt to source nvm."
        )
        return

    # --- Record a test or lint command as a pending run ---
    # Its PostToolUse event turns it into a passed one. Wrapped: whatever goes
    # wrong here must never deny the command being intercepted; a run that was
    # not recorded is one the commit gate has not seen pass.
    try:
        _record_pending_run(ev, command)
    except Exception:
        pass  # not recorded; never propagate

    # --- 1. Staging checks (git add / git stage, anywhere in the command) ---
    # Order matters: each check trusts less than the one after it. A command
    # that cannot be tokenized is refused before anything reads its tokens, and
    # a file list the guard cannot see is refused before the checks that need
    # to see it.
    if git.git_parse_failed(command) and git.mentions_git_staging(command):
        # Decided on the raw text, not on has_git_subcommand: with an unbalanced
        # quote the tokens are a whitespace split and cannot be relied on to
        # show the add at all.
        output.block(
            "BLOCKED: Cannot parse this `git add` (unbalanced quote). "
            "Re-run it with balanced quotes.\n\n"
            "With a quote left open the guard cannot tell which files the command "
            "stages, so it cannot check them for secrets or for a broad add."
        )
        return

    if git.has_git_subcommand(command, "add", "stage"):
        if git.add_paths_unreadable(command):
            output.block(
                "BLOCKED: Cannot inspect what this `git add` stages. "
                "Name the files literally.\n\n"
                "The file list comes from a variable, a command substitution, a glob "
                "or brace list (`*`, `?`, `{a,b}`), pathspec magic (`:(...)`, `:!x`) "
                "or --pathspec-from-file, so the guard cannot check it for secret files.\n"
                "Use explicit file listing instead: git add file1.py file2.py"
            )
            return

        # Broad add check
        if git.is_broad_add(command):
            output.block(
                "BLOCKED: 'git add -A' / 'git add .' adds ALL files including secrets.\n\n"
                "Use explicit file listing instead: git add file1.py file2.py\n"
                "This prevents accidentally staging .env, *.key, *.pem, and other credential files.\n\n"
                "Known rationalization: 'I checked, there are no secrets' -- "
                "explicit listing is the policy regardless. .gitignore may have gaps."
            )
            return

        # Individual file check
        files = git.extract_file_paths(command)
        blocked = []
        for f in files:
            reason = is_secret_file(f)
            if reason:
                blocked.append((f, reason))

        if blocked:
            msg = "BLOCKED: git add targets secret/credential file(s).\n\n"
            for filepath, reason in blocked:
                msg += f"  - '{filepath}': {reason}\n"
            msg += (
                "\nGolden Principle #9: Ask Before High-Impact Changes.\n"
                "If this file is genuinely safe to commit:\n"
                "  1. Add it to .gitignore if it shouldn't be tracked\n"
                "  2. Or remove the secret content first\n\n"
                "Known rationalization: 'It's just a test file' -- "
                "test credentials are still credentials."
            )
            output.block(msg)
            return

    # --- 1b. Commit that stages for itself (git commit -a / broad pathspec) ---
    # `git commit -a` is `git add -u` plus a commit: it stages every tracked
    # change without any `git add` for the checks above to read.
    if git.commit_stages_broadly(command):
        output.block(
            "BLOCKED: this `git commit` stages every tracked change (`-a` or a broad "
            "pathspec), including edits you did not make. Stage files by name with "
            "`git add <files>`, then commit."
        )
        return

    # --- 2. Branch and push checks (commit/merge/rebase/pull/push) ---
    # ORDERING DEPENDENCY (do not reorder): for a gated operation this section
    # returns early on BOTH an ambiguous working directory AND a protected
    # branch. The later best-effort sites — the codex digest-sync gate and the
    # verification checklist, which still call resolve_commit_target_root /
    # resolve_command_target_dir — therefore only ever run on a commit or push
    # whose target dir resolved cleanly to a NON-protected branch. Weakening
    # this early-return would expose those sites to the ambiguous-cwd cases
    # that resolve_branch_check_target exists to reject.
    #
    # The four checks, in order:
    #   a. the current branch is main/master: every gated operation is refused;
    #   b. a push names main as its destination, or a destination the guard
    #      cannot read, from ANY branch. It runs for a delete-only push too
    #      (`git push origin :main`), which is not a gated operation, and
    #      before (d) because an explicit refspec needs no directory;
    #   c. the command switches to main itself before a gated operation: the
    #      branch read in (a) is the one from before that switch;
    #   d. the directory cannot be confirmed.
    gated_operations = branch_gated_operations(command)
    has_push = git.has_git_subcommand(command, "push")
    if gated_operations or has_push:
        root, ambiguous = git.resolve_branch_check_target(command)
        if gated_operations and not ambiguous and git.is_protected_branch(cwd=root):
            output.block(_protected_branch_message(gated_operations))
            return
        if has_push:
            push_verdict = git.classify_push(command, _event_cwd(ev) if ambiguous else root)
            if push_verdict.action == "block_protected":
                output.block(f"{PUSH_TO_MAIN_MESSAGE}\nDestination: {push_verdict.detail}")
                return
            if push_verdict.action == "block_unreadable":
                output.block(f"{PUSH_UNREADABLE_MESSAGE}\nUnreadable: {push_verdict.detail}")
                return
        if git.switches_to_protected_branch_before_gated_operation(command):
            output.block(CHAINED_CHECKOUT_MESSAGE)
            return
        if gated_operations and ambiguous:
            output.block(AMBIGUOUS_DIRECTORY_MESSAGE)
            return

    # --- 2.5 Codex digest-sync gate (inline --check) ---
    # Runs BEFORE the docs-only exemption: entries/digest are .md and would
    # otherwise be skipped by is_docs_only_commit's early return.
    if is_checked_commit_or_push(command):
        target_root = resolve_commit_target_root(command)
        digest_block = check_codex_digest_sync(command, target_root)
        if digest_block:
            output.block(digest_block)
            return

    # --- 3. Verification checklist (commit/push) ---
    if is_checked_commit_or_push(command):
        # Evaluate the docs-only exemption against the repo the commit actually
        # targets (parsed from `cd <path> && git ...`), NOT the hook process cwd.
        target_root = resolve_commit_target_root(command)
        if not has_project_infrastructure(target_root):
            return  # docs-only repo, no verification needed
        # A docs-only or pointer-only commit has nothing to test or lint. Both
        # checks read the index as it is NOW, before the command runs, so they
        # only count when the commit records that index and nothing else: a
        # `git add` earlier in the same command, a pathspec, or `-i`/`-o` puts
        # files into the commit that this reading never saw.
        nothing_to_verify = git.commit_takes_only_the_index(command) and (
            is_docs_only_commit(command, target_root)
            or is_pointer_only_commit(command, target_root)
        )
        if not nothing_to_verify:
            verification_block = _verification_block()
            if verification_block is not None:
                output.block(verification_block)
                return

        # Commit message format check (only for git commit, not push). An
        # exempt commit is checked as well: the exemption is about test and
        # lint runs, not about the message.
        if git.has_git_subcommand(command, "commit"):
            # Skip if --amend or --no-edit (no new message expected)
            if re.search(r'--amend|--no-edit', command):
                return

            msg_text = extract_commit_message(command)
            if msg_text is None:
                prefixes_str = ", ".join(COMMIT_PREFIXES)
                output.block(
                    "COMMIT MESSAGE UNPARSEABLE\n\n"
                    "Could not extract commit message from command.\n"
                    f"Use: git commit -m \"{COMMIT_PREFIXES[0]} description\"\n"
                    f"Or: write message to a file, then git commit -F /path/to/msg.txt\n"
                    f"Allowed prefixes: {prefixes_str}\n\n"
                    "Known rationalization: 'The hook is parsing incorrectly' -- "
                    "fix the commit message format, not the command structure. "
                    "Working around a safety hook is a policy violation."
                )
                return

            has_prefix = commit_prefix_allowed(msg_text, command)
            if not has_prefix:
                first_word = msg_text.split()[0] if msg_text.strip() else "(empty)"
                prefixes_str = ", ".join(COMMIT_PREFIXES)
                output.block(
                    "COMMIT MESSAGE FORMAT ERROR\n\n"
                    "Message must start with a conventional prefix.\n"
                    f"Allowed: {prefixes_str}\n"
                    f"Got: '{first_word}'\n\n"
                    'Example: git commit -m "feat: add user authentication"\n\n'
                    "Known rationalizations:\n"
                    "- 'It is just a WIP commit' -- WIP commits still need prefixes for git log readability.\n"
                    "- 'The hook is parsing incorrectly' -- fix the commit message, not the command format. "
                    "Circumventing a safety hook is a policy violation."
                )
                return


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        try:
            from _lib import output as _fallback_output
            _fallback_output.block(
                f"HOOK CRASH — git-safety-guard failed with: {exc}\n\n"
                f"Blocking to maintain safety. Report this error to the user.\n"
                f"Traceback:\n{traceback.format_exc()}"
            )
        except Exception:
            import json
            print(json.dumps({
                "decision": "block",
                "reason": f"HOOK CRASH (fallback) — git-safety-guard: {exc}"
            }))
