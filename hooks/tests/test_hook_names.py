"""No hook file may carry the name of a standard-library module.

A hook runs as a script, so its own directory is first on `sys.path`: a file
named `operator.py` in `hooks/` (or in `hooks/_lib/`, for code run from there)
would be imported in place of the stdlib `operator` by every hook that runs
from that directory. This check fails before merge, which is the only point
at which the warning is still useful: once the file is in `hooks/` it is live.
"""

import sys
from pathlib import Path

HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
CHECKED_DIRS = (HOOKS_DIR, HOOKS_DIR / "_lib")


def stdlib_name_collisions(directory: Path) -> list[str]:
    """Names of the `*.py` files directly in `directory` whose stem is a stdlib module."""
    return sorted(
        path.name for path in directory.glob("*.py") if path.stem in sys.stdlib_module_names
    )


def test_no_hook_shadows_a_stdlib_module():
    for directory in CHECKED_DIRS:
        # Guard against a vacuous pass: a moved or empty dir would report nothing.
        assert any(directory.glob("*.py")), f"no *.py files found in {directory}"
        assert stdlib_name_collisions(directory) == [], (
            f"{directory} holds a file named after a standard-library module; rename it"
        )


def test_collision_is_detected(tmp_path):
    """Control: the helper reports a colliding name, and only that one."""
    (tmp_path / "operator.py").write_text("")
    (tmp_path / "json.py").write_text("")
    (tmp_path / "write-guard.py").write_text("")
    (tmp_path / "operator.txt").write_text("")

    assert stdlib_name_collisions(tmp_path) == ["json.py", "operator.py"]
