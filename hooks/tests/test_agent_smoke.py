"""Tier 1 — Agent smoke tests: structural validation for all agent .md files.

NO LLM calls. Pure structural/static analysis via real file reads.
"""

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
AGENTS_DIR = REPO_ROOT / "agents"

# Mirrors the Agent tool's own `model` parameter enum — the only authority for
# tier names, since this repo has none. A closed, un-maintained copy of this set
# is what let a stale tier survive unnoticed (TRK-126); extend it whenever a new
# tier ships. Reaching this assertion at all is now rare: agent files carry no
# `model` key, so it only fires on a deliberately re-added tier.
VALID_MODELS = {"opus", "sonnet", "haiku", "fable"}

KNOWN_TOOLS = {"Read", "Edit", "Write", "Bash", "Glob", "Grep", "LSP", "Agent"}

READ_ONLY_AGENTS = {
    "ct-simplify-auditor",
    "ct-harden-auditor",
    "ct-spec-reviewer",
    "ct-spec-doc-reviewer",
    "ct-plan-doc-reviewer",
    "ct-prompt-craft-auditor",
    "ct-qa-reviewer",
}

WRITE_TOOLS = {"Edit", "Write"}

# What a ct-* agent would need to start the pipeline again or send out agents of
# its own. An agent whose `tools:` list leaves out Agent and Skill cannot call
# either (measured in docs/reports/2027-01-01-one-check-live-checks.md). One with
# no `tools:` list inherits every tool. "Task" is the older name of Agent.
DISPATCH_TOOLS = {"Agent", "Task", "Skill"}

# Agents that run the code they judge. Without Bash they could only read it.
REQUIRED_TOOLS = {
    "ct-spec-reviewer": {"Bash"},
    "ct-qa-reviewer": {"Bash"},
}

MAX_LINES = 250

# Matches standalone TODO/FIXME markers: comment-style (# TODO, // TODO) or
# colon-style (TODO:, FIXME:) but not the word embedded in prose like
# "check for TODOs" or table cells mentioning "TODOs, placeholders".
_TODO_PATTERN = re.compile(r"(?:#|//)\s*(?:TODO|FIXME)\b|(?:TODO|FIXME):")


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split an agent file into YAML frontmatter dict and body text.

    Returns (frontmatter_dict, body_text). Raises ValueError if no frontmatter found.
    """
    if not text.startswith("---"):
        raise ValueError("File does not start with YAML frontmatter delimiter")
    end_idx = text.index("---", 3)
    raw_yaml = text[3:end_idx].strip()
    frontmatter = yaml.safe_load(raw_yaml)
    body = text[end_idx + 3:].strip()
    return frontmatter, body


def _agent_stem(path: Path) -> str:
    """Return the stem of an agent file (e.g. 'ct-implementer')."""
    return path.stem


def _collect_agent_files() -> list[Path]:
    """Collect all agent .md files that have YAML frontmatter."""
    agents = []
    for p in sorted(AGENTS_DIR.glob("*.md")):
        content = p.read_text()
        if content.startswith("---"):
            agents.append(p)
    return agents


AGENT_FILES = _collect_agent_files()
AGENT_IDS = [_agent_stem(p) for p in AGENT_FILES]


def _listed_tools(agent_path: Path) -> set[str]:
    """Tool names from an agent's `tools:` list; empty when it has no such list.

    `Agent(some-type)` counts as Agent. A comma-separated string is read like a list.
    """
    text = agent_path.read_text()
    frontmatter = _parse_frontmatter(text)[0] if text.startswith("---") else None
    tools = (frontmatter or {}).get("tools") or []
    if isinstance(tools, str):
        tools = tools.split(",")
    return {str(tool).split("(")[0].strip() for tool in tools}


def isolation_errors(agents_dir: Path) -> list[str]:
    """ct-* agents that could start the pipeline again or send out other agents."""
    errors = []
    for path in sorted(agents_dir.glob("ct-*.md")):
        tools = _listed_tools(path)
        if not tools or "*" in tools:
            errors.append(f"{path.stem} has no list of named tools, so it gets every tool")
        elif tools & DISPATCH_TOOLS:
            errors.append(f"{path.stem} lists {sorted(tools & DISPATCH_TOOLS)}")
    return errors


def missing_tool_errors(agents_dir: Path) -> list[str]:
    """Agents in REQUIRED_TOOLS that are gone or lack a tool they cannot work without."""
    errors = []
    for stem, required in sorted(REQUIRED_TOOLS.items()):
        path = agents_dir / f"{stem}.md"
        if not path.is_file():
            errors.append(f"{stem}.md does not exist")
        elif required - _listed_tools(path):
            errors.append(f"{stem} does not list {sorted(required - _listed_tools(path))}")
    return errors


@pytest.fixture
def agent_files() -> list[Path]:
    """Return all agent .md paths with frontmatter."""
    return AGENT_FILES


# ---------------------------------------------------------------------------
# Frontmatter validation
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.parametrize("agent_path", AGENT_FILES, ids=AGENT_IDS)
class TestFrontmatter:
    """Validate YAML frontmatter for every agent file."""

    def test_frontmatter_parseable(self, agent_path: Path):
        text = agent_path.read_text()
        fm, _ = _parse_frontmatter(text)
        assert isinstance(fm, dict), "Frontmatter must be a YAML mapping"

    def test_required_fields_present(self, agent_path: Path):
        fm, _ = _parse_frontmatter(agent_path.read_text())
        for field in ("name", "description"):
            assert field in fm, f"Missing required field: {field}"

    def test_model_is_valid_tier(self, agent_path: Path):
        """Validate the tier only when one is present.

        Agent files normally carry no `model` key — a dispatch inherits the
        operator's session model (TRK-126). scripts/check-model-tiers.py owns
        whether a tier may exist at all; this test owns whether a tier that
        does exist names something real.
        """
        fm, _ = _parse_frontmatter(agent_path.read_text())
        if "model" not in fm:
            pytest.skip("no model tier — the agent inherits the session model")
        assert fm["model"] in VALID_MODELS, (
            f"Invalid model '{fm['model']}' — must be one of {VALID_MODELS}"
        )

    def test_tools_list_exists(self, agent_path: Path):
        fm, _ = _parse_frontmatter(agent_path.read_text())
        assert "tools" in fm, "Missing 'tools' list"
        assert isinstance(fm["tools"], list), "'tools' must be a list"
        assert len(fm["tools"]) > 0, "'tools' list must not be empty"

    def test_tools_are_known(self, agent_path: Path):
        fm, _ = _parse_frontmatter(agent_path.read_text())
        for tool in fm.get("tools", []):
            is_known = tool in KNOWN_TOOLS or tool.startswith("mcp__")
            assert is_known, f"Unknown tool '{tool}' — must be a known tool or start with 'mcp__'"

    def test_description_length(self, agent_path: Path):
        fm, _ = _parse_frontmatter(agent_path.read_text())
        desc = fm.get("description", "")
        assert len(desc) > 0, "Description must not be empty"
        assert len(desc) <= 300, f"Description is {len(desc)} chars — max 300"


# ---------------------------------------------------------------------------
# Structural validation
# ---------------------------------------------------------------------------


@pytest.mark.smoke
@pytest.mark.parametrize("agent_path", AGENT_FILES, ids=AGENT_IDS)
class TestStructure:
    """Validate body structure for every agent file."""

    def test_has_identity_block(self, agent_path: Path):
        _, body = _parse_frontmatter(agent_path.read_text())
        first_30_lines = "\n".join(body.splitlines()[:30])
        assert "You are" in first_30_lines, (
            "Agent must have an identity block ('You are') in first 30 lines of body"
        )

    def test_read_only_auditors_no_write_tools(self, agent_path: Path):
        stem = _agent_stem(agent_path)
        if stem not in READ_ONLY_AGENTS:
            pytest.skip("Not a read-only auditor")
        fm, _ = _parse_frontmatter(agent_path.read_text())
        tools = set(fm.get("tools", []))
        forbidden = tools & WRITE_TOOLS
        assert not forbidden, (
            f"Read-only auditor '{stem}' must not have write tools: {forbidden}"
        )

    def test_under_line_limit(self, agent_path: Path):
        lines = agent_path.read_text().splitlines()
        assert len(lines) <= MAX_LINES, (
            f"Agent file is {len(lines)} lines — max {MAX_LINES}"
        )

    def test_no_todo_or_fixme(self, agent_path: Path):
        text = agent_path.read_text()
        matches = _TODO_PATTERN.findall(text)
        assert not matches, (
            f"Found TODO/FIXME marker(s) in {agent_path.name}: {matches}"
        )


# ---------------------------------------------------------------------------
# Tool lists
# ---------------------------------------------------------------------------


@pytest.mark.smoke
class TestToolLists:
    """What the ct-* agents can and cannot call."""

    def test_no_ct_agent_can_start_other_agents(self):
        assert isolation_errors(AGENTS_DIR) == []

    def test_reviewer_and_qa_have_bash(self):
        assert missing_tool_errors(AGENTS_DIR) == []


@pytest.fixture
def write_agents(tmp_path):
    """Return a callable that writes `{stem: frontmatter lines}` as agent files."""
    def _write(agents: dict[str, str]) -> Path:
        for stem, frontmatter in agents.items():
            text = f"---\nname: {stem}\n{frontmatter}---\nYou are a worker.\n"
            (tmp_path / f"{stem}.md").write_text(text)
        return tmp_path
    return _write


@pytest.mark.smoke
class TestToolListChecksCanFail:
    """The checks above, on agent files written for the purpose."""

    @pytest.mark.parametrize("frontmatter", [
        "tools:\n  - Read\n  - Bash\n",
        "tools: Read, Bash\n",
    ])
    def test_named_tools_are_fine(self, write_agents, frontmatter):
        agents_dir = write_agents({"ct-spec-reviewer": frontmatter, "ct-qa-reviewer": frontmatter})
        assert isolation_errors(agents_dir) == []
        assert missing_tool_errors(agents_dir) == []

    @pytest.mark.parametrize("frontmatter", [
        "tools:\n  - Read\n  - Skill\n",
        "tools:\n  - Agent\n",
        "tools:\n  - Agent(Explore)\n",
        "tools:\n  - Task\n",
        "tools: Read, Skill\n",
        "tools: '*'\n",
        "tools:\n",
        "",
    ])
    def test_agent_that_could_start_others(self, write_agents, frontmatter):
        agents_dir = write_agents({"ct-worker": frontmatter})
        assert len(isolation_errors(agents_dir)) == 1

    def test_agent_without_frontmatter(self, tmp_path):
        (tmp_path / "ct-worker.md").write_text("You are a worker.\n")
        assert len(isolation_errors(tmp_path)) == 1

    @pytest.mark.parametrize("stem", sorted(REQUIRED_TOOLS))
    def test_reviewer_without_bash(self, write_agents, stem):
        with_bash = dict.fromkeys(REQUIRED_TOOLS, "tools:\n  - Bash\n")
        agents_dir = write_agents({**with_bash, stem: "tools:\n  - Read\n"})
        assert missing_tool_errors(agents_dir) == [f"{stem} does not list ['Bash']"]

    def test_missing_reviewer(self, write_agents):
        agents_dir = write_agents({"ct-qa-reviewer": "tools:\n  - Bash\n"})
        assert missing_tool_errors(agents_dir) == ["ct-spec-reviewer.md does not exist"]


# ---------------------------------------------------------------------------
# Cross-agent consistency
# ---------------------------------------------------------------------------


@pytest.mark.smoke
class TestCrossAgent:
    """Validate consistency across all agent files."""

    def test_no_duplicate_names(self, agent_files: list[Path]):
        names: dict[str, Path] = {}
        for path in agent_files:
            fm, _ = _parse_frontmatter(path.read_text())
            name = fm["name"]
            assert name not in names, (
                f"Duplicate name '{name}' in {path.name} and {names[name].name}"
            )
            names[name] = path

    def test_ct_agents_reference_coding_team(self, agent_files: list[Path]):
        for path in agent_files:
            stem = _agent_stem(path)
            if not stem.startswith("ct-"):
                continue
            text = path.read_text()
            assert "coding-team" in text.lower() or "coding team" in text.lower(), (
                f"ct-* agent '{stem}' must reference the coding-team pipeline"
            )

    def test_bt_agents_reference_business_team(self, agent_files: list[Path]):
        for path in agent_files:
            stem = _agent_stem(path)
            if not stem.startswith("bt-"):
                continue
            text = path.read_text()
            has_ref = (
                "business-team" in text.lower()
                or "business team" in text.lower()
                or "standalone" in text.lower()
            )
            assert has_ref, (
                f"bt-* agent '{stem}' must reference business-team pipeline or be standalone"
            )
