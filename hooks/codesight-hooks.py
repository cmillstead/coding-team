#!/usr/bin/env python3
"""Codesight integration hooks: agent prompt injection + auto-reindex on file writes + usage logging."""

import os
import sys
sys.path.insert(0, os.path.dirname(__file__))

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


def find_project_root(file_path: str) -> str | None:
    """Walk up from file_path to find the project root under ~/src/."""
    d = file_path
    while d != SRC_PREFIX.rstrip("/") and d != "/":
        d = os.path.dirname(d)
        for marker in PROJECT_MARKERS:
            if os.path.exists(os.path.join(d, marker)):
                return d
        if os.path.isdir(os.path.join(d, ".git")):
            return d
    return None


def should_debounce(project_root: str) -> bool:
    """Return True if reindex should be skipped (debounced)."""
    root_hash = hashlib.md5(project_root.encode()).hexdigest()
    debounce_file = os.path.join(tempfile.gettempdir(), f"codesight-reindex-{root_hash}")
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
    if not file_path or not file_path.startswith(SRC_PREFIX):
        return

    project_root = find_project_root(file_path)
    if not project_root:
        return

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
    env["IRONMUNCH_ALLOWED_ROOTS"] = os.path.expanduser("~/src")

    with log_file:
        subprocess.Popen(
            [binary, "index", project_root, "--no-ai"],
            stdout=log_file,
            stderr=log_file,
            env=env,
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
        line = f"{timestamp}\t{operation}\t{repo}\t{query}\t{status}\n"
        os.makedirs(os.path.dirname(USAGE_LOG), exist_ok=True)
        try:
            with open(USAGE_LOG, "a") as f:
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
