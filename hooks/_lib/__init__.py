"""Shared utilities for Claude Code hooks."""

from _lib.event import (
    parse_event,
    get_tool_name,
    get_tool_input,
    get_tool_result,
    is_post_tool_use,
)
from _lib.state import get_state_file, load_state
from _lib.git import extract_git_command, is_protected_branch, extract_file_paths
from _lib.output import block, allow, context

__all__ = [
    "parse_event",
    "get_tool_name",
    "get_tool_input",
    "get_tool_result",
    "is_post_tool_use",
    "get_state_file",
    "load_state",
    "extract_git_command",
    "is_protected_branch",
    "extract_file_paths",
    "block",
    "allow",
    "context",
]
