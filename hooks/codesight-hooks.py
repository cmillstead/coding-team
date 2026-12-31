#!/usr/bin/env python3
"""Codesight integration hooks: agent prompt injection + auto-reindex on file writes + usage logging."""

import os
import sys
sys.path.insert(0, os.path.dirname(__file__))

import fcntl
import hashlib
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone

from _lib.event import (
    parse_event,
    get_tool_name,
    get_tool_input,
    get_tool_result,
    is_post_tool_use,
)
from _lib.output import update_input

USAGE_LOG = os.path.expanduser("~/.config/codesight-mcp/usage.log")

CODESIGHT_INSTRUCTION = (
    "\n\nMANDATORY SEARCH RULES: This repo is indexed in codesight-mcp. "
    "DO NOT use Grep, Bash grep, rg, or find to search code. "
    "Use the mcp__codesight__query tool for all code search. "
    "For text search: operation=\"search-text\", params={\"query\": \"...\", \"repo\": \"...\"}. "
    "For symbol search: operation=\"search-symbols\", params={\"query\": \"...\", \"repo\": \"...\"}. "
    "Params are a camelCase object. "
    "Fetch mcp__codesight__query via ToolSearch first."
)

STYLE_INSTRUCTION = (
    "\n\nCODE STANDARDS: Before writing or reviewing code, read "
    "~/.claude/code-style.md for language-specific style rules. "
    "For design decisions and architectural trade-offs, read "
    "~/.claude/golden-principles.md. These files are authoritative — "
    "follow them over your trained defaults."
)

CODE_WORK_SIGNALS = [
    "implement", "write", "create", "fix", "refactor", "test",
    "build", "develop", "code", "function", "class", "module",
    "component", "endpoint", "api", "feature", "bug",
    "design", "architect", "plan",
]


def is_code_work(prompt: str) -> bool:
    """Check if the agent prompt involves code implementation or design."""
    prompt_lower = prompt.lower()
    return any(signal in prompt_lower for signal in CODE_WORK_SIGNALS)

SRC_PREFIX = os.path.expanduser("~/src/")
PROJECT_MARKERS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod")
DEBOUNCE_SECONDS = 30
# Added to a project's debounce-stamp path to name its indexer lock file.
LOCK_SUFFIX = ".lock"
# Longest a single field of a usage-log line may be, in characters.
USAGE_FIELD_MAX_CHARS = 500


def codesight_covers_cwd() -> bool:
    """True iff the current working directory is under ~/src/ (codesight's index root).

    codesight-mcp only indexes repos under SRC_PREFIX and rejects targets elsewhere,
    so the mandatory-codesight directive must only be injected there. Exception-total:
    any OSError -> False (do not inject; the directive is what misleads, so fail off).
    """
    try:
        cwd = os.path.realpath(os.getcwd())
        src_root = os.path.realpath(SRC_PREFIX.rstrip("/"))
        return cwd == src_root or cwd.startswith(src_root + os.sep)
    except OSError:
        return False


def resolved_src_root() -> str:
    """~/src with every symlink resolved: the one root the indexer may work in."""
    return os.path.realpath(SRC_PREFIX.rstrip("/"))


def find_project_root(file_path: str) -> str | None:
    """The project a written file belongs to, as a resolved path, or None.

    Works on resolved paths only, so neither `..` nor a symlink can lead out of
    ~/src. Walks up from the file's directory and returns the first directory
    that carries a project marker. Every directory it looks at lies strictly
    inside the resolved ~/src: the walk ends before ~/src itself, and a file
    outside ~/src has no project.
    """
    if not os.path.isabs(file_path):
        return None
    inside_src = resolved_src_root() + os.sep
    directory = os.path.realpath(os.path.dirname(file_path))
    while directory.startswith(inside_src):
        for marker in PROJECT_MARKERS:
            if os.path.exists(os.path.join(directory, marker)):
                return directory
        if os.path.isdir(os.path.join(directory, ".git")):
            return directory
        directory = os.path.dirname(directory)
    return None


def reindex_state_path(project_root: str) -> str:
    """Where the debounce stamp of one project lives; its lock file adds LOCK_SUFFIX."""
    root_hash = hashlib.md5(project_root.encode()).hexdigest()
    return os.path.join(tempfile.gettempdir(), f"codesight-reindex-{root_hash}")


def acquire_reindex_lock(project_root: str) -> int | None:
    """Take the project's indexer lock without waiting.

    Returns the open descriptor that holds the lock, or None when another
    indexer of this project is still running or the lock file cannot be used.
    The lock belongs to the open file, so it lasts until the last process that
    holds this descriptor closes it or exits. The caller must close it.
    """
    try:
        lock_fd = os.open(reindex_state_path(project_root) + LOCK_SUFFIX, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:  # BlockingIOError (held elsewhere) is one of these
        os.close(lock_fd)
        return None
    return lock_fd


def should_debounce(project_root: str) -> bool:
    """Return True if reindex should be skipped (debounced)."""
    debounce_file = reindex_state_path(project_root)
    now = int(time.time())
    try:
        with open(debounce_file) as f:
            last_run = int(f.read().strip())
        if now - last_run < DEBOUNCE_SECONDS:
            return True
    except (FileNotFoundError, ValueError):
        pass
    with open(debounce_file, "w") as f:
        f.write(str(now))
    return False


def find_codesight_binary() -> str | None:
    """Find the codesight-mcp binary on PATH, or None to gracefully degrade."""
    return shutil.which("codesight-mcp")


def handle_pre_agent(event: dict) -> None:
    """Inject codesight search instructions and code standards into Agent prompts."""
    tool_input = get_tool_input(event)
    prompt = tool_input.get("prompt", "")
    if not isinstance(prompt, str) or not prompt:
        return

    injected = prompt
    if codesight_covers_cwd():
        injected += CODESIGHT_INSTRUCTION

    if is_code_work(prompt):
        injected += STYLE_INSTRUCTION

    update_input(event, {"prompt": injected})


def handle_post_write(event: dict) -> None:
    """Auto-reindex codesight when source files under ~/src/ are written."""
    tool_input = get_tool_input(event)
    file_path = tool_input.get("file_path", "")
    if not file_path or not isinstance(file_path, str):
        return

    try:
        project_root = find_project_root(file_path)
    except (OSError, ValueError):  # a path that cannot be resolved has no project
        return
    if not project_root:
        return

    # One indexer per project: the lock is held from here until the indexer
    # this call starts has exited, or until this call returns without one.
    lock_fd = acquire_reindex_lock(project_root)
    if lock_fd is None:
        return
    try:
        start_reindex(project_root, lock_fd)
    finally:
        os.close(lock_fd)  # the indexer, if one was started, keeps its own copy


def start_reindex(project_root: str, lock_fd: int) -> None:
    """Start the background indexer for one project unless it ran too recently.

    The indexer inherits `lock_fd`, which keeps the project's lock for as long
    as it runs. It gets a session of its own and no stdin, so an interrupt sent
    to the Claude Code session's process group does not stop it mid-run.
    """
    if should_debounce(project_root):
        return

    binary = find_codesight_binary()
    if not binary:
        return

    log_dir = os.path.join(tempfile.gettempdir(), "claude")
    try:
        os.makedirs(log_dir, exist_ok=True)
        log_file = open(os.path.join(log_dir, "codesight-reindex.log"), "a")
    except OSError:
        return  # nowhere to send the indexer's output: skip this reindex

    env = os.environ.copy()
    # The variable codesight-mcp reads; without it `index` allows its own target.
    env["CODESIGHT_ALLOWED_ROOTS"] = resolved_src_root()

    with log_file:
        subprocess.Popen(
            [binary, "index", project_root, "--no-ai"],
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            env=env,
            start_new_session=True,
            pass_fds=(lock_fd,),
        )


def _derive_status(event: dict) -> str:
    """Derive ok/error from PostToolUse event result. Never raises."""
    try:
        # Check raw result dicts across known keys for is_error flag
        for key in ("tool_response", "tool_result", "tool_output"):
            raw = event.get(key)
            if isinstance(raw, dict) and raw.get("is_error"):
                return "error"
        # Fall back to inspecting normalized text content
        result_text = get_tool_result(event)
        if result_text:
            lower = result_text.lower()[:500]
            if "is_error" in lower or ("error" in lower and "traceback" in lower):
                return "error"
    except Exception:
        pass
    return "ok"


def usage_field(value: object) -> str:
    """One field of a usage-log line: a single line with no tab, at most
    USAGE_FIELD_MAX_CHARS characters, with `…` added when it was cut.

    The values come from the tool input, which a caller controls. A tab or a
    line break left in one would add a column or a whole forged line.
    """
    text = str(value)
    was_cut = len(text) > USAGE_FIELD_MAX_CHARS
    text = text[:USAGE_FIELD_MAX_CHARS]
    for separator in ("\t", "\r", "\n"):
        text = text.replace(separator, " ")
    return text + "…" if was_cut else text


def handle_post_query(event: dict) -> None:
    """Append one TSV line to USAGE_LOG for each codesight query call."""
    try:
        tool_input = get_tool_input(event)
        operation = tool_input.get("operation", "")
        params = tool_input.get("params") or {}
        repo = params.get("repo") or params.get("url") or params.get("path") or ""
        query = params.get("query") or params.get("symbol_id") or ""
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        status = _derive_status(event)
        fields = (timestamp, operation, repo, query, status)
        line = "\t".join(usage_field(field) for field in fields) + "\n"
        os.makedirs(os.path.dirname(USAGE_LOG), exist_ok=True)
        try:
            with open(USAGE_LOG, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass
    except Exception:
        pass


def main() -> None:
    event = parse_event()
    if not event:
        return

    tool_name = get_tool_name(event)
    is_post = is_post_tool_use(event)

    if not is_post and tool_name == "Agent":
        handle_pre_agent(event)
    elif is_post and tool_name in ("Write", "Edit"):
        handle_post_write(event)
    elif is_post and tool_name == "mcp__codesight__query":
        handle_post_query(event)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 — advisory hook: fail open, never break the session
        print(f"codesight-hooks.py: crashed with {exc!r} — advisory hook, continuing", file=sys.stderr)
    sys.exit(0)
