"""The phase files form one pipeline that runs from the first phase to the last.

Nothing here lists or counts the phase files, so one can be added, split or
removed without editing this test. The structure it reads:

- A phase's entry file is the one whose title is `# Phase N: ...`. Every other
  phase file is a helper that some phase reads.
- A file hands over to the phase file named in its LAST read instruction
  ("Read `phases/x.md` ..."), not counting the `>` note under its title.
  Following hand-overs from the entry of phase N leads, possibly through
  helpers, to the entry of phase N + 1.
- From the last phase, no hand-over leads back into a phase.

Each check is shown red on a small pipeline built in tmp_path.
"""

import importlib.util
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent  # tests/ -> hooks/ -> repo

TITLE_RE = re.compile(r"\A# Phase (\d+):")
ROUTER_SECTION_RE = re.compile(r"^#{2,4} Phase (\d+):", re.MULTILINE)
HEADING_RE = re.compile(r"^#{1,4} ", re.MULTILINE)
READ_RE = re.compile(r"\bread `phases/([\w.-]+\.md)`", re.IGNORECASE)
HEADER_NOTE_RE = re.compile(r"\A# .*\n\s*(?:>.*\n?)+")  # the title and the `>` lines under it


def _load_index_checker():
    """Import check-indexes.py by path (its name is not importable)."""
    script = REPO_ROOT / "scripts" / "check-indexes.py"
    spec = importlib.util.spec_from_file_location("check_indexes", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_indexes = _load_index_checker()


def _phase_texts(root: Path) -> dict[str, str]:
    return {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted((root / "phases").glob("*.md"))
    }


def _entry_files(texts: dict[str, str]) -> dict[int, list[str]]:
    """Phase number -> the files whose title claims it."""
    entries: dict[int, list[str]] = {}
    for name, text in texts.items():
        title = TITLE_RE.match(text)
        if title:
            entries.setdefault(int(title[1]), []).append(name)
    return entries


def numbering_errors(root: Path) -> list[str]:
    """Phases are numbered 1, 2, 3, ... with exactly one entry file each."""
    entries = _entry_files(_phase_texts(root))
    numbers = sorted(entries)
    errors = [
        f"phase {number} has more than one entry file: {names}"
        for number, names in sorted(entries.items())
        if len(names) > 1
    ]
    if len(numbers) < 2 or numbers != list(range(1, len(numbers) + 1)):
        errors.append(f"expected phases numbered from 1 without a gap, found {numbers}")
    return errors


def _follow_hand_overs(texts: dict[str, str], start: str, entry_names: set[str]) -> str:
    """Where the hand-overs from `start` end: an entry file, or a reason they stop."""
    current, seen = start, {start}
    while True:
        reads = READ_RE.findall(HEADER_NOTE_RE.sub("", texts[current]))
        if not reads:
            return f"nowhere ({current} reads no phase file)"
        current = reads[-1]
        if current in entry_names:
            return current
        if current not in texts:
            return f"{current}, which does not exist"
        if current in seen:
            return f"a loop at {current}"
        seen.add(current)


def order_errors(root: Path) -> list[str]:
    """Each phase hands over to the next one, and the last one to none."""
    texts = _phase_texts(root)
    entries = {number: names[0] for number, names in sorted(_entry_files(texts).items())}
    entry_names = set(entries.values())
    errors = []
    for number, name in entries.items():
        end = _follow_hand_overs(texts, name, entry_names)
        following = entries.get(number + 1)
        if following is None:
            if end in entry_names:
                errors.append(f"{name} is the last phase but hands over to {end}")
        elif end != following:
            errors.append(f"phase {number} ({name}) should lead to {following}, leads to {end}")
    return errors


def router_errors(root: Path) -> list[str]:
    """SKILL.md has one section per phase, in order, that reads its entry file."""
    router = (root / "SKILL.md").read_text(encoding="utf-8")
    found = []
    for heading in ROUTER_SECTION_RE.finditer(router):
        next_heading = HEADING_RE.search(router, heading.end())
        section = router[heading.end():next_heading.start() if next_heading else len(router)]
        found.append((int(heading[1]), READ_RE.findall(section)))
    expected = sorted(_entry_files(_phase_texts(root)).items())
    return [] if found == expected else [f"SKILL.md sends phases to {found}, expected {expected}"]


class TestThisRepo:
    def test_every_phase_file_is_reachable(self):
        assert check_indexes.check_phases_reachable(REPO_ROOT) == []

    def test_phases_are_numbered_without_gaps(self):
        assert numbering_errors(REPO_ROOT) == []

    def test_each_phase_hands_over_to_the_next(self):
        assert order_errors(REPO_ROOT) == []

    def test_router_sends_each_phase_to_its_entry_file(self):
        assert router_errors(REPO_ROOT) == []


GOOD_PIPELINE = {
    "SKILL.md": (
        "## Phases\n\n"
        "### Phase 1: Talk\nRead `phases/talk.md`\n\n"
        "### Phase 2: Build\nTasks follow `phases/rules.md`. Read `phases/build.md`\n\n"
        "### Phase 3: Ship\nRead `phases/ship.md`\n\n"
        "## Other\nRead `phases/rules.md`.\n"
    ),
    "phases/talk.md": "# Phase 1: Talk\nRead `phases/rules.md`.\n\nRead `phases/build.md` now.\n",
    "phases/build.md": "# Phase 2: Build\nAt the end, read `phases/build-end.md`.\n",
    "phases/build-end.md": "# Closing the build\nRead `phases/ship.md` now.\n",
    "phases/ship.md": "# Phase 3: Ship\nAfter `phases/build.md`. Read `phases/rules.md`.\n",
    "phases/rules.md": "# Rules\nShared by all phases.\n",
}


@pytest.fixture
def pipeline(tmp_path):
    """Return a callable that writes GOOD_PIPELINE with the given files changed."""
    def _write(changes=None):
        for rel, content in {**GOOD_PIPELINE, **(changes or {})}.items():
            target = tmp_path / rel
            target.parent.mkdir(exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return tmp_path
    return _write


class TestChecksCanFail:
    def test_good_pipeline_has_no_errors(self, pipeline):
        root = pipeline()
        assert check_indexes.check_phases_reachable(root) == []
        assert numbering_errors(root) == []
        assert order_errors(root) == []
        assert router_errors(root) == []

    def test_orphan(self, pipeline):
        root = pipeline({"phases/orphan.md": "# Lost\n"})
        assert len(check_indexes.check_phases_reachable(root)) == 1

    @pytest.mark.parametrize("title", ["# Phase 4: Ship", "# Phase 2: Ship"])
    def test_numbering(self, pipeline, title):
        root = pipeline({"phases/ship.md": f"{title}\n"})
        assert numbering_errors(root)

    def test_last_phase_without_a_number(self, pipeline):
        """The numbers that are left have no gap, so the router check has to see it."""
        root = pipeline({"phases/ship.md": "# Ship\n"})
        assert router_errors(root)

    @pytest.mark.parametrize("changed_file, ending, leads_to", [
        ("phases/talk.md", "Read `phases/ship.md` now.", "leads to ship.md"),
        ("phases/talk.md", "Done.", "leads to nowhere"),
        ("phases/build-end.md", "Wait for the user.", "leads to nowhere"),
        ("phases/build-end.md", "Read `phases/gone.md` now.", "gone.md, which does not exist"),
        ("phases/build-end.md", "Read `phases/build.md` now.", "leads to build.md"),
        ("phases/build-end.md", "Read `phases/build-end.md` now.", "leads to a loop"),
        ("phases/ship.md", "Read `phases/talk.md` now.", "hands over to talk.md"),
    ])
    def test_wrong_hand_over(self, pipeline, changed_file, ending, leads_to):
        title = GOOD_PIPELINE[changed_file].splitlines()[0]
        root = pipeline({changed_file: f"{title}\n{ending}\n"})
        errors = order_errors(root)
        assert len(errors) == 1, errors
        assert leads_to in errors[0]

    def test_header_note_is_not_a_hand_over(self, pipeline):
        """The note says where the file fits in; only the body is a step to follow."""
        root = pipeline({"phases/build-end.md": (
            "# Closing the build\n\n"
            "> Loaded after the last task.\n"
            "> Then go on to Phase 3 (read `phases/ship.md`).\n\n"
            "Wait for the user.\n"
        )})
        errors = order_errors(root)
        assert len(errors) == 1, errors
        assert "leads to nowhere" in errors[0]

    @pytest.mark.parametrize("old, new", [
        ("Read `phases/build.md`", "Read `phases/ship.md`"),
        ("### Phase 2: Build", "### Build"),
        ("### Phase 2: Build", "### Phase 3: Build"),
    ])
    def test_wrong_router(self, pipeline, old, new):
        root = pipeline({"SKILL.md": GOOD_PIPELINE["SKILL.md"].replace(old, new)})
        assert router_errors(root)
