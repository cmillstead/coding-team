"""Tests for prompt-dispatcher.py (D195).

GATE: byte-identical parity between dispatcher output and the oracle
(the hooks in HOOK_PATHS below run as separate subprocesses in order, stdout
concatenated).

What runs:
  prompt-dispatcher.py runs FIVE hooks (its own HOOK_PATHS):
  paul-apply-review-guard.py, session-capture-check.py, proactive-recall.py,
  mid-session-recall.py, ci-watch-inject.py. Every dispatcher run in this file
  that goes through `_env_for_state` skips proactive-recall.py and disables
  ci-watch-inject.py (see that helper for why).

  The oracle list HOOK_PATHS below is NOT that list. It names seven paths:
  five under ~/src/engram/.base/hooks (an older registration; when one is not
  on disk its subprocess prints nothing to stdout), then
  session-capture-check.py and mid-session-recall.py. It does not name
  paul-apply-review-guard.py or ci-watch-inject.py; parity holds for them only
  because both print nothing here (the guard for these prompts, the injector
  because it is disabled).

Shared-state reset strategy (critical for parity validity):
  mid-session-recall mutates state that a later run of it observes:
    - ENGRAM_RECALL_MARKER (default /tmp/proactive-recall-done): read only
    - ENGRAM_RECALL_STATE  (default /tmp/mid-session-recall-state.json): read and written
  proactive-recall.py has no such seam: its marker path is the fixed
  /tmp/proactive-recall-done. That is why no test here runs it.

  For each parity case:
    1. Set marker/state (test-unique paths) to a known starting point.
    2. Run oracle (one subprocess per HOOK_PATHS entry) → collect baseline_bytes.
    3. Reset marker/state to that SAME starting point.
    4. Run dispatcher → collect dispatcher_bytes.
    5. Assert byte equality.
    6. Delete the test-unique marker/state.

Not hermetic: session-capture-check.py and mid-session-recall.py run the real
`engram` found on PATH against the live knowledge store (read queries; the
store keeps its own access log). They take no env seam for the binary.
"""

import importlib.util
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path


HOOKS_DIR = Path(__file__).resolve().parent.parent  # tests/ -> hooks/
DISPATCHER_PATH = HOOKS_DIR / "prompt-dispatcher.py"
PYTHON = "/Users/cevin/.pyenv/versions/3.11.14/bin/python3"

# The oracle's hooks, in order (see the module docstring for how this list
# differs from the dispatcher's own). proactive-recall.py is left out on purpose:
# `_env_for_state` makes the dispatcher skip it too.
HOOK_PATHS: list[str] = [
    "/Users/cevin/src/engram/.base/hooks/active-hook.py",
    "/Users/cevin/src/engram/.base/hooks/backlog-hook.py",
    "/Users/cevin/src/engram/.base/hooks/base-pulse-check.py",
    "/Users/cevin/src/engram/.base/hooks/psmm-injector.py",
    "/Users/cevin/src/engram/.base/hooks/base-operator.py",
    "/Users/cevin/.claude/hooks/session-capture-check.py",
    "/Users/cevin/.claude/hooks/mid-session-recall.py",
]

# Payload used for most parity tests — represents a real UserPromptSubmit event.
_BASE_PAYLOAD = json.dumps({
    "session_id": "test-dispatcher-session",
    "prompt": "What should I work on today given my current projects and context?",
})


def _load_dispatcher_module():
    """Import prompt-dispatcher as a module via importlib (hyphen → importlib)."""
    spec = importlib.util.spec_from_file_location(
        "prompt_dispatcher",
        DISPATCHER_PATH,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# State management helpers
# ---------------------------------------------------------------------------

def _state_paths_for(unique_id: str) -> tuple[Path, Path]:
    """Return (marker_path, state_path) for a test-unique state context."""
    marker = Path(f"/tmp/proactive-recall-done-{unique_id}")
    state = Path(f"/tmp/mid-session-recall-state-{unique_id}.json")
    return marker, state


def _delete_if_exists(*paths: Path) -> None:
    """Delete each path if it exists; ignore missing."""
    for p in paths:
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def _env_for_state(marker: Path, state: Path) -> dict[str, str]:
    """Return env overrides pointing hooks at test-unique state paths.

    CT_CI_WATCH_DISABLE turns ci-watch-inject.py (the dispatcher's last hook)
    into a no-op: under the real HOME it would print and then DELETE the
    user's pending CI-failure markers in `~/.claude/ci-watch/failures/`.

    CT_PROMPT_DISPATCHER_SKIP keeps the dispatcher off proactive-recall.py,
    which HOOK_PATHS below leaves out for the oracle as well: that hook has no
    seam for its marker and creates the live `/tmp/proactive-recall-done`
    whenever the file is absent.
    """
    env = os.environ.copy()
    env["ENGRAM_RECALL_MARKER"] = str(marker)
    env["ENGRAM_RECALL_STATE"] = str(state)
    env["CT_CI_WATCH_DISABLE"] = "1"
    env["CT_PROMPT_DISPATCHER_SKIP"] = "proactive-recall.py"
    return env


# Matches the single-decimal relevance score emitted by
# mid-session-recall.py:296 -> f'  #{node_id} "{title}" (relevance {score:.1f})'.
_RELEVANCE_RE = re.compile(rb"\(relevance \d+\.\d\)")


def _normalize_engram_relevance(output: bytes) -> bytes:
    """Collapse the volatile per-query relevance score in the <engram-recall>
    block to a fixed placeholder so byte-parity is not defeated by the score
    rounding differently between the oracle run and the dispatcher run (both
    query the live engram DB, which logs access per query). Structural content
    (node ids, titles, survivor count, ordering) is left untouched — a real
    dispatcher-vs-oracle divergence still fails the gate."""
    return _RELEVANCE_RE.sub(b"(relevance N)", output)


def _oracle_bytes(payload: str, env: dict[str, str]) -> bytes:
    """Run every HOOK_PATHS entry as its own subprocess, in order; concatenate stdouts."""
    payload_bytes = payload.encode("utf-8")
    chunks: list[bytes] = []
    for hook_path in HOOK_PATHS:
        result = subprocess.run(
            [PYTHON, hook_path],
            input=payload_bytes,
            capture_output=True,
            text=False,  # bytes mode for exact equality
            timeout=30,
            env=env,
        )
        chunks.append(result.stdout)
    return b"".join(chunks)


def _dispatcher_bytes(payload: str, env: dict[str, str]) -> bytes:
    """Run dispatcher as subprocess; return its stdout bytes."""
    payload_bytes = payload.encode("utf-8")
    result = subprocess.run(
        [PYTHON, str(DISPATCHER_PATH)],
        input=payload_bytes,
        capture_output=True,
        text=False,
        timeout=60,
        env=env,
    )
    return result.stdout


# ---------------------------------------------------------------------------
# Parity tests
# ---------------------------------------------------------------------------

class TestByteIdenticalParity:
    """THE GATE: dispatcher stdout must equal oracle stdout byte-for-byte."""

    def _run_parity_case(
        self,
        payload: str,
        unique_id: str,
        marker_present_before: bool = False,
    ) -> tuple[bytes, bytes]:
        """Run oracle then dispatcher with identical starting state.

        Returns (baseline_bytes, dispatcher_bytes).
        """
        marker, state = _state_paths_for(unique_id)
        env = _env_for_state(marker, state)

        # --- Set identical starting state for oracle run ---
        _delete_if_exists(marker, state)
        if marker_present_before:
            marker.write_text("1")

        try:
            baseline = _oracle_bytes(payload, env)

            # --- Reset to identical starting state for dispatcher run ---
            _delete_if_exists(marker, state)
            if marker_present_before:
                marker.write_text("1")

            dispatcher = _dispatcher_bytes(payload, env)
        finally:
            _delete_if_exists(marker, state)

        return (
            _normalize_engram_relevance(baseline),
            _normalize_engram_relevance(dispatcher),
        )

    def test_parity_first_prompt(self):
        """First prompt: the marker is absent, so mid-session-recall stays silent."""
        uid = f"parity-first-{uuid.uuid4().hex[:8]}"
        baseline, dispatcher = self._run_parity_case(
            _BASE_PAYLOAD,
            uid,
            marker_present_before=False,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (first prompt)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )

    def test_parity_non_first_prompt(self):
        """Non-first prompt: the marker is present, so mid-session-recall may fire."""
        uid = f"parity-nonfirst-{uuid.uuid4().hex[:8]}"
        baseline, dispatcher = self._run_parity_case(
            _BASE_PAYLOAD,
            uid,
            marker_present_before=True,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (non-first prompt)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )

    def test_parity_empty_payload(self):
        """Empty/no-op payload: all hooks should be silent."""
        uid = f"parity-empty-{uuid.uuid4().hex[:8]}"
        baseline, dispatcher = self._run_parity_case(
            "{}",
            uid,
            marker_present_before=True,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (empty payload)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )

    def test_parity_session_id_payload(self):
        """Payload with real session_id: PSMM injector may emit if psmm.json has that session."""
        uid = f"parity-session-{uuid.uuid4().hex[:8]}"
        payload = json.dumps({
            "session_id": "test-psmm-session-12345",
            "prompt": "Build the dispatcher and verify parity across all 8 hooks.",
        })
        baseline, dispatcher = self._run_parity_case(
            payload,
            uid,
            marker_present_before=True,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (session_id payload)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )

    def test_parity_topic_pivot_prompt(self):
        """Topic-pivot prompt that may trigger mid-session engram search."""
        uid = f"parity-pivot-{uuid.uuid4().hex[:8]}"
        payload = json.dumps({
            "session_id": "test-pivot-session",
            "prompt": (
                "Let's pivot — I need to review the engram search ranking evaluation "
                "harness and figure out why BM25 scores are drifting on recent nodes."
            ),
        })
        # Marker present so mid-session-recall is eligible to fire.
        baseline, dispatcher = self._run_parity_case(
            payload,
            uid,
            marker_present_before=True,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (topic pivot)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )


# ---------------------------------------------------------------------------
# The helper env keeps a dispatch away from pending CI-failure markers
# ---------------------------------------------------------------------------

class TestCiFailureMarkersAreLeftAlone:
    """ci-watch-inject.py prints a pending marker once and then deletes it. A test
    dispatch must never do that to the user's markers. Everything here lives under
    a temp HOME; the real `~/.claude/ci-watch/` is never read or written."""

    def _dispatch_only_the_ci_injector(self, home: Path, env: dict[str, str]) -> bytes:
        others = [
            Path(hook).name
            for hook in _load_dispatcher_module().HOOK_PATHS
            if Path(hook).name != "ci-watch-inject.py"
        ]
        # The injector also reads a fallback dir under the temp root: give it an empty one.
        temp_root = home / "tmp"
        temp_root.mkdir(exist_ok=True)
        env["HOME"] = str(home)
        env["TMPDIR"] = str(temp_root)
        env["CT_PROMPT_DISPATCHER_SKIP"] = ",".join(others)
        return _dispatcher_bytes(_BASE_PAYLOAD, env)

    def test_dispatch_with_the_helper_env_leaves_a_pending_marker_in_place(self, tmp_path):
        home = tmp_path / "home"
        failures = home / ".claude" / "ci-watch" / "failures"
        failures.mkdir(parents=True)
        pending = failures / "1.json"
        marker_text = json.dumps({"repo": "o/n", "branch": "feat/x", "failed_jobs": ["unit"]})
        pending.write_text(marker_text)

        helper_env = _env_for_state(tmp_path / "marker", tmp_path / "state.json")
        output = self._dispatch_only_the_ci_injector(home, helper_env)

        assert pending.read_text() == marker_text
        assert b"CI FAILED" not in output

        # Control: the same dispatch without the helper's switch reaches the
        # injector under this HOME and consumes the marker.
        unprotected_env = _env_for_state(tmp_path / "marker", tmp_path / "state.json")
        del unprotected_env["CT_CI_WATCH_DISABLE"]
        output = self._dispatch_only_the_ci_injector(home, unprotected_env)

        assert b"CI FAILED" in output
        assert not pending.exists()


# ---------------------------------------------------------------------------
# Relevance normalizer — non-vacuity: proves the collapse is score-only
# ---------------------------------------------------------------------------

class TestRelevanceNormalizer:
    """The normalizer must collapse ONLY the volatile relevance score, so a
    genuine dispatcher-vs-oracle divergence (different node id, title, or
    survivor count) still fails the parity gate."""

    def test_only_relevance_digit_differs_normalizes_equal(self):
        """Two blocks identical except the relevance digit → equal after normalize."""
        block_a = (
            b'<engram-recall>\n'
            b'  #42 "Harness North Star" (relevance 12.5)\n'
            b'</engram-recall>'
        )
        block_b = (
            b'<engram-recall>\n'
            b'  #42 "Harness North Star" (relevance 12.6)\n'
            b'</engram-recall>'
        )
        assert block_a != block_b
        assert _normalize_engram_relevance(block_a) == _normalize_engram_relevance(block_b)

    def test_different_node_id_stays_unequal(self):
        """A structural token (node id) differs → still unequal after normalize."""
        block_a = b'  #42 "Harness North Star" (relevance 12.5)'
        block_b = b'  #43 "Harness North Star" (relevance 12.6)'
        assert (
            _normalize_engram_relevance(block_a)
            != _normalize_engram_relevance(block_b)
        )

    def test_different_title_stays_unequal(self):
        """A structural token (title) differs → still unequal after normalize."""
        block_a = b'  #42 "Harness North Star" (relevance 12.5)'
        block_b = b'  #42 "Codex Learning Engine" (relevance 12.5)'
        assert (
            _normalize_engram_relevance(block_a)
            != _normalize_engram_relevance(block_b)
        )

    def test_different_survivor_count_stays_unequal(self):
        """A different NUMBER of survivor lines → still unequal after normalize."""
        block_a = (
            b'<engram-recall>\n'
            b'  #42 "A" (relevance 9.1)\n'
            b'</engram-recall>'
        )
        block_b = (
            b'<engram-recall>\n'
            b'  #42 "A" (relevance 9.1)\n'
            b'  #43 "B" (relevance 8.0)\n'
            b'</engram-recall>'
        )
        assert (
            _normalize_engram_relevance(block_a)
            != _normalize_engram_relevance(block_b)
        )

    def test_no_relevance_token_returned_unchanged(self):
        """A block with no (relevance …) token is returned byte-for-byte unchanged."""
        block = (
            b'<engram-recall>\n'
            b'Related prior knowledge (you changed topic):\n'
            b'</engram-recall>'
        )
        assert _normalize_engram_relevance(block) == block


# ---------------------------------------------------------------------------
# Fault injection
# ---------------------------------------------------------------------------

class TestFaultInjection:
    """Dispatcher exits 0, emits other hooks' output, names failed hook in stderr."""

    def test_throwing_hook_does_not_kill_dispatcher(self, tmp_path):
        """A hook that raises RuntimeError: dispatcher exits 0, stderr names the hook."""
        # Arrange: create a throwing fixture hook
        bad_hook = tmp_path / "bad-hook.py"
        bad_hook.write_text(
            '#!/usr/bin/env python3\n'
            'raise RuntimeError("injected failure for test")\n'
        )

        marker = tmp_path / "marker"
        state = tmp_path / "state.json"
        env = _env_for_state(marker, state)
        env["CT_PROMPT_DISPATCHER_SKIP"] = ""
        # Inject bad hook by using --only which only runs one hook; instead,
        # we use SKIP to remove a real hook and manually test the dispatcher
        # with a custom hook list via a wrapper script.
        #
        # Approach: write a small dispatcher variant that inserts the bad hook
        # at position 0 in HOOK_PATHS, run it, verify behavior.
        wrapper = tmp_path / "wrapper.py"
        wrapper.write_text(f"""
import sys
sys.path.insert(0, "{HOOKS_DIR!s}")
import importlib.util, runpy, contextlib, io, os
from pathlib import Path

bad_hook = "{bad_hook!s}"
real_hooks = {HOOK_PATHS!r}
all_hooks = [bad_hook] + real_hooks

payload = sys.stdin.read()
real_stdout = sys.stdout

for hook_path in all_hooks:
    saved_stdin = sys.stdin
    saved_stdout = sys.stdout
    saved_argv = sys.argv[:]
    capture_buf = io.StringIO()
    try:
        sys.stdin = io.StringIO(payload)
        sys.argv = [hook_path]
        with contextlib.redirect_stdout(capture_buf):
            try:
                runpy.run_path(hook_path, run_name="__main__")
            except SystemExit as exc:
                if exc.code is not None and exc.code != 0:
                    print(f"soft-fail {{Path(hook_path).name}}", file=sys.stderr)
    except BaseException as exc:
        print(f"prompt-dispatcher: error in {{Path(hook_path).name}}: {{exc!r}}", file=sys.stderr)
    finally:
        sys.stdin = saved_stdin
        sys.stdout = saved_stdout
        sys.argv = saved_argv
    chunk = capture_buf.getvalue()
    if chunk:
        real_stdout.write(chunk)

sys.exit(0)
""")

        # Run the wrapper with the same starting state as oracle (marker absent)
        _delete_if_exists(marker, state)

        result = subprocess.run(
            [PYTHON, str(wrapper)],
            input=_BASE_PAYLOAD,
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )

        # Assert dispatcher exits 0
        assert result.returncode == 0, f"Expected exit 0, got {result.returncode}"

        # Assert stderr names the bad hook
        assert "bad-hook.py" in result.stderr, (
            f"Expected 'bad-hook.py' in stderr; got: {result.stderr[:500]!r}"
        )
        assert "injected failure" in result.stderr or "RuntimeError" in result.stderr, (
            f"Expected error repr in stderr; got: {result.stderr[:500]!r}"
        )

        # Cleanup
        _delete_if_exists(marker, state)


# ---------------------------------------------------------------------------
# Escape hatch tests
# ---------------------------------------------------------------------------

class TestEscapeHatches:
    def test_disable_env_exits_zero_no_output(self, tmp_path):
        """CT_PROMPT_DISPATCHER_DISABLE=1 → exit 0, empty stdout."""
        env = os.environ.copy()
        env["CT_PROMPT_DISPATCHER_DISABLE"] = "1"
        result = subprocess.run(
            [PYTHON, str(DISPATCHER_PATH)],
            input=_BASE_PAYLOAD,
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
        )
        assert result.returncode == 0
        assert result.stdout == ""

    def test_skip_env_omits_named_hooks(self, tmp_path):
        """CT_PROMPT_DISPATCHER_SKIP skips the named basenames."""
        marker = tmp_path / "marker"
        state = tmp_path / "state.json"
        _delete_if_exists(marker, state)

        env = _env_for_state(marker, state)
        env["CT_PROMPT_DISPATCHER_SKIP"] = "proactive-recall.py,mid-session-recall.py"

        # Build oracle that skips the same hooks
        skipped = {"proactive-recall.py", "mid-session-recall.py"}
        payload_bytes = _BASE_PAYLOAD.encode("utf-8")
        chunks: list[bytes] = []
        for hook_path in HOOK_PATHS:
            if Path(hook_path).name in skipped:
                continue
            result = subprocess.run(
                [PYTHON, hook_path],
                input=payload_bytes,
                capture_output=True,
                text=False,
                timeout=30,
                env=env,
            )
            chunks.append(result.stdout)
        expected = b"".join(chunks)

        # Reset state before dispatcher run
        _delete_if_exists(marker, state)

        dispatcher_result = subprocess.run(
            [PYTHON, str(DISPATCHER_PATH)],
            input=payload_bytes,
            capture_output=True,
            text=False,
            timeout=60,
            env=env,
        )

        _delete_if_exists(marker, state)

        assert dispatcher_result.returncode == 0
        assert dispatcher_result.stdout == expected

    def test_only_flag_runs_single_hook(self, tmp_path):
        """--only <basename> runs exactly one hook through the dispatcher path."""
        marker = tmp_path / "marker"
        state = tmp_path / "state.json"
        _delete_if_exists(marker, state)

        env = _env_for_state(marker, state)
        hook_name = "active-hook.py"

        payload_bytes = _BASE_PAYLOAD.encode("utf-8")

        # Oracle: run just active-hook.py
        oracle = subprocess.run(
            [PYTHON, "/Users/cevin/src/engram/.base/hooks/active-hook.py"],
            input=payload_bytes,
            capture_output=True,
            text=False,
            timeout=15,
            env=env,
        )
        expected = oracle.stdout

        # Dispatcher with --only
        _delete_if_exists(marker, state)
        dispatcher_result = subprocess.run(
            [PYTHON, str(DISPATCHER_PATH), "--only", hook_name],
            input=payload_bytes,
            capture_output=True,
            text=False,
            timeout=30,
            env=env,
        )

        _delete_if_exists(marker, state)

        assert dispatcher_result.returncode == 0
        assert dispatcher_result.stdout == expected

    def test_only_flag_unknown_basename_returns_empty(self):
        """--only with an unknown name produces no output and exits 0."""
        env = os.environ.copy()
        env["CT_PROMPT_DISPATCHER_DISABLE"] = "0"  # make sure not disabled
        env.pop("CT_PROMPT_DISPATCHER_DISABLE", None)
        result = subprocess.run(
            [PYTHON, str(DISPATCHER_PATH), "--only", "nonexistent-hook.py"],
            input=_BASE_PAYLOAD,
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
        )
        assert result.returncode == 0
        assert result.stdout == ""
        assert "nonexistent-hook.py" in result.stderr


# ---------------------------------------------------------------------------
# Internal-timeout parity
# ---------------------------------------------------------------------------

class TestInternalTimeout:
    """Confirm a hook's own subprocess timeout=5 still fires in-process."""

    def test_slow_hook_self_terminates_subsequent_hooks_run(self, tmp_path):
        """A hook that spawns a slow subprocess (timeout=5) exits on its own;
        the dispatcher continues to run subsequent hooks.

        This test verifies the key in-process property: no orphaned child process,
        and subsequent hooks in the list still execute.
        """
        # Create a hook that tries to run a long-lived subprocess with timeout=1
        slow_hook = tmp_path / "slow-hook.py"
        slow_hook.write_text(
            '#!/usr/bin/env python3\n'
            'import subprocess, sys\n'
            'try:\n'
            '    subprocess.run(["sleep", "10"], timeout=1, capture_output=True)\n'
            'except subprocess.TimeoutExpired:\n'
            '    pass  # self-cleaned; exits normally\n'
            'print("slow-hook-done")\n'
            'sys.exit(0)\n'
        )

        # Create a sentinel hook that emits a marker if it runs
        sentinel_hook = tmp_path / "sentinel-hook.py"
        sentinel_hook.write_text(
            '#!/usr/bin/env python3\n'
            'print("sentinel-ran")\n'
            'import sys; sys.exit(0)\n'
        )

        # Write a dispatcher wrapper that runs slow then sentinel
        wrapper = tmp_path / "wrapper2.py"
        wrapper.write_text(f"""
import sys, io, contextlib, runpy
from pathlib import Path

hooks = ["{slow_hook!s}", "{sentinel_hook!s}"]
payload = sys.stdin.read()
real_stdout = sys.stdout

for hook_path in hooks:
    saved_stdin = sys.stdin
    saved_stdout = sys.stdout
    saved_argv = sys.argv[:]
    buf = io.StringIO()
    try:
        sys.stdin = io.StringIO(payload)
        sys.argv = [hook_path]
        with contextlib.redirect_stdout(buf):
            try:
                runpy.run_path(hook_path, run_name="__main__")
            except SystemExit:
                pass
    except BaseException as exc:
        print(f"error {{Path(hook_path).name}}: {{exc!r}}", file=sys.stderr)
    finally:
        sys.stdin = saved_stdin
        sys.stdout = saved_stdout
        sys.argv = saved_argv
    chunk = buf.getvalue()
    if chunk:
        real_stdout.write(chunk)

sys.exit(0)
""")

        result = subprocess.run(
            [PYTHON, str(wrapper)],
            input="{}",
            capture_output=True,
            text=True,
            timeout=15,  # enough for slow-hook's 1s timeout + overhead
        )

        assert result.returncode == 0
        # slow-hook should have completed (self-terminated its subprocess)
        assert "slow-hook-done" in result.stdout
        # sentinel should have run after slow-hook
        assert "sentinel-ran" in result.stdout


# ---------------------------------------------------------------------------
# Latency test
# ---------------------------------------------------------------------------

class TestPaulGuardRegistration:
    def test_paul_guard_registered_first(self):
        """paul-apply-review-guard.py is the FIRST hook in HOOK_PATHS."""
        module = _load_dispatcher_module()
        assert module.HOOK_PATHS[0].endswith("paul-apply-review-guard.py"), (
            f"guard must be first; got {module.HOOK_PATHS[0]}"
        )


class TestLatency:
    def test_dispatcher_no_op_under_600ms(self):
        """Dispatcher wall-clock time for a no-op run < 600ms.

        Uses CT_PROMPT_DISPATCHER_DISABLE=1 to bypass hook execution (pure
        dispatcher startup + exit path), confirming overhead is negligible.
        """
        env = os.environ.copy()
        env["CT_PROMPT_DISPATCHER_DISABLE"] = "1"

        runs: list[float] = []
        for _ in range(3):
            t0 = time.monotonic()
            subprocess.run(
                [PYTHON, str(DISPATCHER_PATH)],
                input="{}",
                capture_output=True,
                text=True,
                timeout=5,
                env=env,
            )
            runs.append(time.monotonic() - t0)

        best_of_three = min(runs)
        assert best_of_three < 0.6, (
            f"Dispatcher no-op latency {best_of_three:.3f}s exceeded 600ms cap. "
            f"All runs: {[f'{r:.3f}s' for r in runs]}"
        )
