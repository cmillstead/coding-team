"""Registry of graduated Codex-learning checks.

Provides a dispatch mechanism that runs ALL registered checks and aggregates
results — not first-hit. This design ensures that when multiple checks apply
to the same edit, the author sees every advisory or block reason in one pass.

Adding a new graduation:
1. Write a callable matching signature ``(tool_name: str, tool_input: dict) -> CheckResult | None``
2. Append it to GRADUATED_CHECKS.
"""

import re
from dataclasses import dataclass
from typing import Callable, Literal

from _lib.c5_detect import _c5_detect


@dataclass
class CheckResult:
    """Result from a graduated check.

    Attributes:
        reason: Human-readable explanation to surface to the author.
        mode:   "advisory" is delivered to the model as PreToolUse context and
                makes no permission decision; "block" emits block+reason.
    """
    reason: str
    mode: Literal["advisory", "block"]


# C1 (single-gate path trust) had a check here from 2026-06-21 to 2026-12-30.
# It matched any content naming a path, file, dir or root in any file type, so
# delivering it would have put a reminder on most edits. It was removed and C1
# went back to the live Codex-review set (codex-learnings.d/c01-...md).

# ---------------------------------------------------------------------------
# C5 — test-hermeticity Python ADVISORY (2026-06-22)
# ---------------------------------------------------------------------------

# Python test-file idiom: test_*.py / *_test.py / under a tests/ dir.
_PY_TEST_PATH_RE = re.compile(r"(?:^|/)tests?/|(?:^|/)test_[^/]*\.py$|_test\.py$")

_C5_REASON = (
    "C5 (test-hermeticity) ADVISORY — this test appears to open a real external "
    "resource (persistent DB path, real URL, model download, on-disk index, or fixed "
    "host:port) without an opt-in gate. Make it opt-in — Rust: #[ignore] / "
    "#[cfg(feature=...)] / env gate; Python: @pytest.mark.integration / "
    "pytest.importorskip / env gate — or use a temp/in-memory fixture; otherwise it "
    "runs the slow/nondeterministic real path in the default suite. Advisory only — "
    "an author-time reminder, not a block; it does NOT guarantee hermeticity. "
    "See c05-test-hermeticity.md."
)


# Responsibility: C5 (Python + Rust) — author-time advisory; extension-gated FIRST
# (precision-first: test files only, never an all-content match).
def check_c5_test_hermeticity(tool_name: str, tool_input: dict) -> CheckResult | None:
    """C5 (test-hermeticity) ADVISORY — Python and Rust, knowingly non-blocking.

    Reminder, not a gate. Surfaces a nudge at author-time; the thesis stays owned
    by Codex review. C5 remains LIVE (not graduated). See c05-test-hermeticity.md.

    Language routing:
    - .py → test-file-path gate FIRST (GATE 1), then _c5_detect(content, "python")
    - .rs → extension gate only; _c5_detect(content, "rust") enforces test-unit scope
              internally (#[test]/#[cfg(test)] required) so a plain .rs extension gate
              is sufficient — non-test .rs files will not fire the detector.
    - other → None (no advisory)
    """
    try:
        if tool_name not in ("Write", "Edit"):
            return None

        file_path = tool_input.get("file_path", "")
        if not file_path:
            return None

        if file_path.endswith(".py"):
            # GATE 1 (Codex F3): test-file path FIRST — never fire on docs/non-test source.
            if not _PY_TEST_PATH_RE.search(file_path):
                return None
            lang = "python"
        elif file_path.endswith(".rs"):
            lang = "rust"
        else:
            return None

        if tool_name == "Write":
            content = tool_input.get("content", "")
        else:  # Edit
            content = tool_input.get("new_string", "")
        if not content:
            return None

        if _c5_detect(content, lang) is None:
            return None
        return CheckResult(reason=_C5_REASON, mode="advisory")
    except Exception:  # noqa: BLE001 — GUARANTEED fail-open (Codex F2): an advisory must NEVER crash the Edit|Write hook. A specific tuple omits ValueError and any unforeseen type; except Exception (named, not bare) ensures a detector/input failure degrades to a silent no-op, never an exception that breaks the author's edit.
        return None


# ---------------------------------------------------------------------------
# Registry — ordered list of check callables
# ---------------------------------------------------------------------------

CheckCallable = Callable[[str, dict], "CheckResult | None"]

GRADUATED_CHECKS: list[CheckCallable] = [
    check_c5_test_hermeticity,   # APPEND — dispatch() is already all-hit
]


def dispatch(tool_name: str, tool_input: dict) -> list[CheckResult]:
    """Run every registered check and return ALL non-None results in registry order.

    Design: all-hit, not first-hit. A first-hit API would silently drop the
    2nd+ graduated advisory once more entries are added to GRADUATED_CHECKS.
    Empty list means no check fired.
    """
    results: list[CheckResult] = []
    for check in GRADUATED_CHECKS:
        result = check(tool_name, tool_input)
        if result is not None:
            results.append(result)
    return results
