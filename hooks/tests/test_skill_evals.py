"""Tier 2 — Skill eval tests: structural validation and eval framework for SKILL.md files.

Smoke tests (tiers 1-3) validate frontmatter, structure, and cross-skill consistency.
Eval harness (tier 4) is gated behind @pytest.mark.llm_eval — skipped by default.
"""

import re
import subprocess
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SKILLS_DIR = REPO_ROOT / "skills"
ROOT_SKILL = REPO_ROOT / "SKILL.md"

# The limit SKILL_MD_MAX_LINES in hooks/write-guard.py blocks at
MAX_SKILL_LINES = 500
MAX_DESCRIPTION_CHARS = 500

# Trigger phrase patterns — description should start with one of these
TRIGGER_PATTERNS = re.compile(
    r"^(Use when|Use before|Use after|When |Push |Write |Remove |Restrict |WCAG |Per-feature |\w+ing |\w+ when |\w+ and |\w+ or )",
    re.IGNORECASE,
)


def _collect_skill_files() -> list[Path]:
    """Collect all SKILL.md files (sub-skills + root)."""
    skills = sorted(SKILLS_DIR.glob("*/SKILL.md"))
    if ROOT_SKILL.exists():
        skills.append(ROOT_SKILL)
    return skills


def _parse_frontmatter(path: Path) -> dict:
    """Parse YAML frontmatter from a SKILL.md file."""
    text = path.read_text()
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        return yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}


def _skill_id(path: Path) -> str:
    """Return a human-readable test ID for a skill path."""
    if path == ROOT_SKILL:
        return "coding-team"
    return path.parent.name


SKILL_FILES = _collect_skill_files()
SKILL_IDS = [_skill_id(p) for p in SKILL_FILES]


def over_line_limit(path: Path) -> str | None:
    """Say how long the file is if it is over the limit; None if it is not."""
    line_count = len(path.read_text().splitlines())
    if line_count <= MAX_SKILL_LINES:
        return None
    return f"{line_count} lines exceeds {MAX_SKILL_LINES} limit"


def skills_no_command_opens(root: Path) -> list[str]:
    """SKILL.md files that no file in commands/ sends the reader to."""
    commands = [path.read_text() for path in sorted((root / "commands").glob("*.md"))]
    skills = [root / "SKILL.md", *sorted(root.glob("skills/*/SKILL.md"))]
    paths = [skill.relative_to(root).as_posix() for skill in skills]
    return [
        path for path in paths
        if not any(f"~/.claude/skills/coding-team/{path}" in text for text in commands)
    ]


# ---------------------------------------------------------------------------
# Tier 1: Frontmatter validation
# ---------------------------------------------------------------------------

class TestFrontmatterValidation:
    """Validate YAML frontmatter for every skill."""

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_frontmatter_is_parseable(self, skill_path: Path):
        fm = _parse_frontmatter(skill_path)
        assert fm, f"{skill_path} has no parseable YAML frontmatter"

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_required_fields_present(self, skill_path: Path):
        fm = _parse_frontmatter(skill_path)
        assert "name" in fm, f"{skill_path} missing required field: name"
        assert "description" in fm, f"{skill_path} missing required field: description"

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_description_starts_with_trigger_phrase(self, skill_path: Path):
        fm = _parse_frontmatter(skill_path)
        desc = fm.get("description", "")
        assert TRIGGER_PATTERNS.match(desc), (
            f"{_skill_id(skill_path)}: description does not start with a trigger phrase. "
            f"Got: {desc[:80]!r}"
        )

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_name_matches_directory(self, skill_path: Path):
        fm = _parse_frontmatter(skill_path)
        expected_name = _skill_id(skill_path)
        assert fm.get("name") == expected_name, (
            f"Frontmatter name {fm.get('name')!r} does not match directory {expected_name!r}"
        )


# ---------------------------------------------------------------------------
# Tier 2: Structural validation
# ---------------------------------------------------------------------------

class TestStructuralValidation:
    """Validate structure and content quality for every skill."""

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_under_line_limit(self, skill_path: Path):
        assert over_line_limit(skill_path) is None

    @pytest.mark.smoke
    def test_line_limit_is_500(self, tmp_path):
        """The check above, on two files: 500 lines pass, 501 do not."""
        skill = tmp_path / "SKILL.md"
        skill.write_text("line\n" * 500)
        assert over_line_limit(skill) is None
        skill.write_text("line\n" * 501)
        assert over_line_limit(skill) == "501 lines exceeds 500 limit"

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_no_todo_or_fixme(self, skill_path: Path):
        text = skill_path.read_text()
        for marker in ("TODO", "FIXME"):
            # Word boundary match — "TODOs" (plural noun) is not a TODO marker
            if re.search(rf"\b{marker}\b(?!s\b)", text):
                pytest.fail(f"{_skill_id(skill_path)}: contains {marker} marker")

    @pytest.mark.smoke
    @pytest.mark.parametrize("skill_path", SKILL_FILES, ids=SKILL_IDS)
    def test_description_under_char_limit(self, skill_path: Path):
        fm = _parse_frontmatter(skill_path)
        desc = fm.get("description", "")
        assert len(desc) <= MAX_DESCRIPTION_CHARS, (
            f"{_skill_id(skill_path)}: description is {len(desc)} chars, "
            f"exceeds {MAX_DESCRIPTION_CHARS} limit"
        )


# ---------------------------------------------------------------------------
# Tier 3: Cross-skill consistency
# ---------------------------------------------------------------------------

class TestCrossSkillConsistency:
    """Validate consistency across all skills."""

    @pytest.mark.smoke
    def test_no_duplicate_names(self):
        names: dict[str, Path] = {}
        for skill_path in SKILL_FILES:
            fm = _parse_frontmatter(skill_path)
            name = fm.get("name", "")
            if name in names:
                pytest.fail(
                    f"Duplicate skill name {name!r}: "
                    f"{names[name]} and {skill_path}"
                )
            names[name] = skill_path

    @pytest.mark.smoke
    def test_every_skill_is_opened_by_a_command(self):
        assert skills_no_command_opens(REPO_ROOT) == []

    @pytest.mark.smoke
    def test_skill_without_a_command_is_noticed(self, tmp_path):
        """The check above, on a small repo: green, then red for each skill in turn."""
        for skill in ("SKILL.md", "skills/demo/SKILL.md"):
            (tmp_path / skill).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / skill).write_text("A skill.\n")
        (tmp_path / "commands").mkdir()
        start = tmp_path / "commands" / "start.md"
        demo = tmp_path / "commands" / "demo.md"
        start.write_text("Read `~/.claude/skills/coding-team/SKILL.md`.\n")
        demo.write_text("Read `~/.claude/skills/coding-team/skills/demo/SKILL.md`.\n")
        assert skills_no_command_opens(tmp_path) == []

        demo.write_text("Read `~/.claude/skills/coding-team/skills/other/SKILL.md`.\n")
        assert skills_no_command_opens(tmp_path) == ["skills/demo/SKILL.md"]
        start.unlink()
        assert skills_no_command_opens(tmp_path) == ["SKILL.md", "skills/demo/SKILL.md"]

    @pytest.mark.smoke
    def test_cross_references_resolve(self):
        """Skills that reference other skills via /name should point to existing dirs.

        Only checks explicit skill invocation patterns in frontmatter descriptions:
        'use /skill-name', '(/skill-name)', or standalone '/skill-name' references.
        Ignores path fragments in code blocks and general prose.
        """
        # Match /name only in description context — preceded by "use ", "(", or start-of-word
        skill_ref_pattern = re.compile(r"(?:use |, use |\()(/[\w-]+)\b")
        known_skills = {p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md")}
        known_skills.add("coding-team")

        # Skills that are installed but are not part of this repo
        external_skills = {
            "/code-review",
            "/scan-code", "/scan-security",
            "/scan-product", "/scan-adversarial",
            # Not installed. skills/a11y/SKILL.md still points at it; TRK-272
            # Task 9 removes that pointer, and this line goes with it.
            "/agency-testing-accessibility-auditor",
        }

        broken_refs: list[str] = []
        for skill_path in SKILL_FILES:
            fm = _parse_frontmatter(skill_path)
            desc = fm.get("description", "")
            skill_name = _skill_id(skill_path)
            refs = skill_ref_pattern.findall(desc)
            for ref in refs:
                bare_name = ref.lstrip("/")
                if bare_name in known_skills:
                    continue
                if ref in external_skills:
                    continue
                broken_refs.append(
                    f"{skill_name} description references {ref} — "
                    f"not found in skills/ or external_skills allowlist"
                )

        if broken_refs:
            pytest.fail(
                "Broken cross-references:\n" + "\n".join(broken_refs)
            )


# ---------------------------------------------------------------------------
# Tier 4: Eval harness (LLM-gated, skipped by default)
# ---------------------------------------------------------------------------

SKILL_EVAL_CASES = {
    "coding-team": [
        {
            "prompt": "I need to add a new authentication feature to the API",
            "expected_skill": "coding-team",
            "not_expected": ["debug", "release", "doc-write"],
            "behavioral_indicators": [],
        },
        {
            "prompt": "Refactor the database layer to use connection pooling",
            "expected_skill": "coding-team",
            "not_expected": ["dep-audit", "incident"],
            "behavioral_indicators": [],
        },
    ],
    "release": [
        {
            "prompt": "Ship this branch, create a PR and merge it",
            "expected_skill": "release",
            "not_expected": ["debug", "coding-team"],
            "behavioral_indicators": ["create a pr", "pull request", "merge", "push", "/release"],
        },
    ],
    "debug": [
        {
            "prompt": "The tests are failing with a TypeError on line 42",
            "expected_skill": "debug",
            "not_expected": ["release", "doc-write"],
            "behavioral_indicators": ["investigate", "root cause", "debug", "failing test", "typeerror", "/debug"],
        },
        {
            "prompt": "Something is broken in production, investigate the root cause",
            "expected_skill": "debug",
            "not_expected": ["release", "onboard"],
            "behavioral_indicators": ["investigate", "root cause", "debug", "diagnose", "broken", "/debug"],
        },
    ],
    "prompt-craft": [
        {
            "prompt": "Claude Code keeps ignoring my instructions about testing",
            "expected_skill": "prompt-craft",
            "not_expected": ["debug", "coding-team"],
            "behavioral_indicators": ["instruction", "prompt", "claude.md", "rules", "behavioral", "/prompt-craft", "skill"],
        },
    ],
    "verify": [
        {
            "prompt": "Verify that the tests actually pass before we merge",
            "expected_skill": "verify",
            "not_expected": ["release", "debug"],
            "behavioral_indicators": ["verify", "verification", "run tests", "test suite", "pass", "/verify", "evidence"],
        },
    ],
}


def _flatten_eval_cases() -> list[tuple[str, dict]]:
    """Flatten SKILL_EVAL_CASES into (case_id, case_dict) tuples for parametrize."""
    cases = []
    for skill_name, skill_cases in SKILL_EVAL_CASES.items():
        for idx, case in enumerate(skill_cases):
            case_id = f"{skill_name}-{idx}"
            cases.append((case_id, case))
    return cases


EVAL_CASES = _flatten_eval_cases()
EVAL_IDS = [case_id for case_id, _ in EVAL_CASES]


@pytest.mark.llm_eval
class TestSkillEvalHarness:
    """LLM-based skill routing evaluation.

    Gated behind @pytest.mark.llm_eval — skipped unless explicitly requested:
        pytest -m llm_eval hooks/tests/test_skill_evals.py
    """

    @pytest.mark.parametrize("case_id,case", EVAL_CASES, ids=EVAL_IDS)
    def test_skill_routing(self, case_id: str, case: dict):
        """Invoke claude with --max-turns 0 and verify skill routing."""
        prompt = case["prompt"]
        expected = case["expected_skill"]
        not_expected = case["not_expected"]

        result = subprocess.run(
            ["claude", "-p", prompt, "--max-turns", "0"],
            capture_output=True,
            text=True,
            timeout=30,
        )

        response = result.stdout.lower()

        # Check for skill name OR behavioral indicators
        indicators = case.get("behavioral_indicators", [])
        skill_match = expected.lower() in response
        behavioral_match = any(ind.lower() in response for ind in indicators)

        assert skill_match or behavioral_match, (
            f"Expected skill {expected!r} not found in response for: {prompt!r}\n"
            f"Checked indicators: {indicators}\n"
            f"Response preview: {response[:300]}"
        )

        for blocked in not_expected:
            # Check for explicit skill invocation patterns, not just substring
            skill_pattern = re.compile(rf"/{blocked}\b", re.IGNORECASE)
            assert not skill_pattern.search(response), (
                f"Unexpected skill /{blocked} mentioned in response for: {prompt!r}"
            )
