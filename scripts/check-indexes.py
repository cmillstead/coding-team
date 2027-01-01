#!/usr/bin/env python3
"""Verify coding-team's cross-file indexes stay consistent.

Checks (stdlib only, no third-party deps):
  1. Every agents/*.md (except agents/reference/*) is referenced at least
     once in phases/*.md or SKILL.md.
  2. Every path cited in phases/reference-files.md's tables exists on disk.
  3. No instruction file names a dead artifact: a file or tool from the
     pre-remediation harness, or a slash command that is no longer installed
     (see DEAD_REFERENCE_PATTERNS).
  4. Every skills/*/SKILL.md directory appears in phases/reference-files.md's
     skills table.
  5. Every phases/*.md can be reached from SKILL.md by following the phase
     paths that SKILL.md and the phase files name. A row in
     phases/reference-files.md does not count: that file is an index of every
     phase, so counting it would let any orphan pass.
  6. Every phases/, agents/ or reference/ path that an instruction file names
     exists.

Instruction files are the *.md files in INSTRUCTION_DIRS plus
INSTRUCTION_FILES. memory/ and docs/ are left out: they hold dated records,
which name what existed when they were written.

Usage:
  python3 scripts/check-indexes.py [root]

`root` defaults to this script's own repository. It is supplied so the test
suite can run this script against synthetic repositories.

Exit code 0 = all checks pass. Exit code 1 = at least one legitimate failure.

Deliberate exceptions are allowlisted below (see ALLOWLIST) — do not add to
this list without a comment explaining why the hit is not a regression.
"""

import argparse
import re
import sys
from pathlib import Path

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# ALLOWLIST — deliberate, documented exceptions to check 3.
#
# Each entry is a (file, pattern-substring) pair. A hit is only suppressed
# if BOTH the file path and the matched dead-reference text match an entry.
# ---------------------------------------------------------------------------
ALLOWLIST = {
    # Historical artifact describing the old cookbook fork's context
    # inheritance model — kept for archaeology, not a live reference.
    ("cookbook/context-inheritance-matrix.md", "cookbook/phases/"),
    ("cookbook/context-inheritance-matrix.md", "cookbook/references/"),
    # The Credits section links gstack as prior art, on purpose.
    ("README.md", "gstack"),
}

DEAD_REFERENCE_PATTERNS = [
    r"cookbook/phases/",
    r"cookbook/references/",
    r"\bprompts/[A-Za-z0-9_.-]+\.md\b",
    r"\bct-builder\.md\b",
    r"\bct-reviewer\.md\b",
    r"\bct-qa\.md\b",  # word-boundary: must NOT match ct-qa-reviewer.md
    r"\bct-harden-reviewer\.md\b",
    r"\bct-plan-reviewer\.md\b",
    r"\bct-prompt-reviewer\.md\b",
    r"Teammate\(",
    r"/brainstorming\b",
    r"skill-taxonomy\.yml",
    r"/harness-retro\b",
    r"TaskOutput\(",
    r"context-keep|ContextKeep",
    r"\bgstack\b",
    # Slash commands that are not installed. The two guards keep out paths
    # (docs/retro/notes) and longer names (/retrospective, /freeze-frame).
    r"(?<![\w.~}>*/-])/(?:document-release|retro|freeze|unfreeze|design-review)(?![\w/-])",
]
DEAD_REFERENCE_RE = re.compile("|".join(DEAD_REFERENCE_PATTERNS))

INSTRUCTION_DIRS = ["phases", "agents", "commands", "skills", "reference", "rules", "config"]
INSTRUCTION_FILES = ["SKILL.md", "README.md"]

INDEX_FILE = "phases/reference-files.md"

# A *.md path as written in prose. It includes the characters of patterns and
# placeholders, so `agents/ct-*.md` is read whole and can be recognised as one.
MD_PATH_RE = re.compile(r"[\w.~$/{}<>*-]+\.md\b")
PLACEHOLDER_RE = re.compile(r"[*<>{}$]")

# What may stand in front of a path of this repo. deploy.sh links agents/ and
# reference/ into ~/.claude, so that form names a file of this repo as well.
REPO_PREFIX_RE = re.compile(
    r"^(?:\./|(?:~|\$HOME|\$\{HOME\}|/(?:Users|home)/[\w.-]+)/\.claude/(?:skills/coding-team/)?)"
)
NAMED_PATH_DIRS = ("phases/", "agents/", "reference/")


def _read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def _line_no(text, position):
    return text.count("\n", 0, position) + 1


def iter_instruction_files(root):
    for directory in INSTRUCTION_DIRS:
        yield from sorted((root / directory).rglob("*.md"))
    for name in INSTRUCTION_FILES:
        path = root / name
        if path.is_file():
            yield path


def iter_named_paths(text):
    """Yield (repo-relative path, position) for each phase, agent or reference path named.

    Patterns, placeholders and paths that belong to another place are skipped.
    """
    for match in MD_PATH_RE.finditer(text):
        path = REPO_PREFIX_RE.sub("", match.group(0))
        if path.startswith(NAMED_PATH_DIRS) and not PLACEHOLDER_RE.search(path):
            yield path, match.start()


# ---------------------------------------------------------------------------
# Check 1: every agents/*.md (except agents/reference/*) is referenced
# somewhere in phases/*.md or SKILL.md.
# ---------------------------------------------------------------------------
def check_agents_referenced(root):
    agents_dir = root / "agents"
    if not agents_dir.is_dir():
        return ["[check1] agents/ directory does not exist"]

    referencing_files = sorted((root / "phases").glob("*.md"))
    skill_md = root / "SKILL.md"
    if skill_md.is_file():
        referencing_files.append(skill_md)
    referencing_text = "".join(_read(path) for path in referencing_files)

    # glob (not rglob) excludes agents/reference/* automatically
    return [
        f"[check1] agents/{agent.name} is not referenced in any phases/*.md or SKILL.md"
        for agent in sorted(agents_dir.glob("*.md"))
        if agent.is_file() and agent.name not in referencing_text
    ]


# ---------------------------------------------------------------------------
# Check 2: every path cited in phases/reference-files.md's tables exists.
# *.md files in NAMED_PATH_DIRS are left to check 6, which reads this file too
# and gives the line.
# ---------------------------------------------------------------------------
def check_index_paths_exist(root):
    index = root / INDEX_FILE
    if not index.is_file():
        return [f"[check2] {INDEX_FILE} does not exist"]

    # Every `path/like/this.ext` in backticks. A path from "/" is not relative
    # to the repo, so it cannot be checked here.
    text = _read(index)
    left_to_check_6 = {path for path, _ in iter_named_paths(text)}
    cited = re.findall(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`", text)
    return [
        f"[check2] {INDEX_FILE} cites `{path}` but it does not exist"
        for path in dict.fromkeys(cited)
        if path not in left_to_check_6
        and not path.startswith("/")
        and not (root / path).exists()
    ]


# ---------------------------------------------------------------------------
# Check 3: no instruction file names a dead artifact.
# ---------------------------------------------------------------------------
def check_no_dead_references(root):
    failures = []
    for path in iter_instruction_files(root):
        rel = path.relative_to(root).as_posix()
        text = _read(path)
        for match in DEAD_REFERENCE_RE.finditer(text):
            matched_text = match.group(0)
            if _is_allowlisted(rel, matched_text):
                continue
            failures.append(
                f"[check3] {rel}:{_line_no(text, match.start())} "
                f"references dead artifact `{matched_text}`"
            )
    return failures


def _is_allowlisted(rel_path, matched_text):
    return any(
        rel_path == allow_file and allow_pattern in matched_text
        for allow_file, allow_pattern in ALLOWLIST
    )


# ---------------------------------------------------------------------------
# Check 4: every skills/*/SKILL.md dir appears in reference-files.md's
# skills table.
# ---------------------------------------------------------------------------
def check_all_skills_indexed(root):
    index = root / INDEX_FILE
    if not index.is_file():
        return [f"[check4] {INDEX_FILE} does not exist (needed for check 4)"]
    if not (root / "skills").is_dir():
        return ["[check4] skills/ directory does not exist"]

    index_text = _read(index)
    skill_paths = [
        path.relative_to(root).as_posix() for path in sorted(root.glob("skills/*/SKILL.md"))
    ]
    return [
        f"[check4] {path} exists but is not listed in {INDEX_FILE}'s skills table"
        for path in skill_paths
        if path not in index_text
    ]


# ---------------------------------------------------------------------------
# Check 5: every phase file is reachable from SKILL.md.
# ---------------------------------------------------------------------------
def check_phases_reachable(root):
    if not (root / "SKILL.md").is_file():
        return ["[check5] SKILL.md does not exist, so no phase can be reached"]
    phases = {path.relative_to(root).as_posix() for path in (root / "phases").glob("*.md")}
    if not phases:
        return ["[check5] phases/ holds no *.md files"]

    reached = set()
    to_read = ["SKILL.md"]
    while to_read:
        source = to_read.pop()
        if source == INDEX_FILE:
            continue
        for path, _ in iter_named_paths(_read(root / source)):
            if path in phases and path not in reached:
                reached.add(path)
                to_read.append(path)

    return [
        f"[check5] {path} cannot be reached from SKILL.md: no phase that is in use "
        f"names it. Name it where it should be read, or remove the file"
        for path in sorted(phases - reached)
    ]


# ---------------------------------------------------------------------------
# Check 6: every phase, agent or reference path named in an instruction file
# exists.
# ---------------------------------------------------------------------------
def check_named_paths_exist(root):
    failures = []
    for source in iter_instruction_files(root):
        rel = source.relative_to(root).as_posix()
        text = _read(source)
        failures.extend(
            f"[check6] {rel}:{_line_no(text, position)} names `{path}` but it does not exist"
            for path, position in iter_named_paths(text)
            if not (root / path).is_file()
        )
    return failures


CHECKS = [
    check_agents_referenced,
    check_index_paths_exist,
    check_no_dead_references,
    check_all_skills_indexed,
    check_phases_reachable,
    check_named_paths_exist,
]


def main():
    parser = argparse.ArgumentParser(
        description="Verify coding-team's cross-file indexes stay consistent."
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=str(DEFAULT_REPO_ROOT),
        help="repository root to check (default: this script's own repository)",
    )
    root = Path(parser.parse_args().root).resolve()

    failures = [failure for check in CHECKS for failure in check(root)]

    if failures:
        print(f"check-indexes.py: {len(failures)} failure(s)\n")
        for failure in failures:
            print(f"  - {failure}")
        print()
        sys.exit(1)

    print("check-indexes.py: all checks passed")
    sys.exit(0)


if __name__ == "__main__":
    main()
