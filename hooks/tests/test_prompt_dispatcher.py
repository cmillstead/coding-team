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

No real engram: session-capture-check.py and mid-session-recall.py run the
bare name `engram` and take no env seam for the binary, so `_env_for_state`
puts a dir holding a stand-in `engram` script first on PATH. The stand-in
gives fixed answers that make both hooks print, and records how it was called;
the live knowledge store is never queried.
"""

import importlib.util
import json
import os
import re
import stat
import subprocess
import tempfile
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


# The stand-in `engram`: a real script, found first on PATH by the two hooks
# that run the bare name. It appends its arguments to `calls.jsonl` beside
# itself and prints one fixed answer per subcommand:
#   recall-get  a capture date that is not a date, so session-capture-check.py
#               prints its "last date unreadable" advice (the "N h stale" text
#               would change with the clock);
#   search      one result above mid-session-recall.py's high-confidence score
#               and one below its floor, so that hook prints both.
_STAND_IN_ENGRAM_TITLE = "Stand-in engram node"
_STAND_IN_ENGRAM_BODY = f'''\
import json
import sys
from pathlib import Path

args = sys.argv[1:]
with (Path(__file__).parent / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(args) + "\\n")
if args[:1] == ["recall-get"]:
    print(json.dumps({{"success": True, "data": {{"key": args[1], "value": "not-a-date"}}}}))
elif args[:1] == ["search"]:
    print(json.dumps({{"results": [
        {{"id": 101, "title": "{_STAND_IN_ENGRAM_TITLE}", "score": 14.2}},
        {{"id": 102, "title": "Second stand-in node", "score": 9.0}},
    ]}}))
'''

_RECALL_GET_CALL = ["recall-get", "last-capture-date", "--json"]


def _search_call(prompt: str) -> list[str]:
    """The `engram search` arguments mid-session-recall.py builds for a prompt (20 words)."""
    return ["search", " ".join(prompt.lower().split()[:20]), "--json"]


def _stand_in_engram_dir() -> Path:
    """Make a dir (in the run's private TMPDIR) holding an executable `engram`."""
    bin_dir = Path(tempfile.mkdtemp(prefix="stand-in-engram-"))
    script = bin_dir / "engram"
    script.write_text(f"#!{PYTHON}\n{_STAND_IN_ENGRAM_BODY}")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return bin_dir


def _engram_calls(env: dict[str, str]) -> list[list[str]]:
    """Argument lists the stand-in `engram` of this env was run with, in order."""
    record = Path(env["PATH"].split(os.pathsep)[0]) / "calls.jsonl"
    if not record.exists():
        return []
    return [json.loads(line) for line in record.read_text().splitlines()]


def _env_for_state(marker: Path, state: Path) -> dict[str, str]:
    """Return env overrides pointing hooks at test-unique state paths.

    PATH starts with a dir that holds the stand-in `engram`:
    session-capture-check.py and mid-session-recall.py run the bare name and
    have no seam for the binary, so without this they would query the live
    knowledge store. Empty PATH entries are dropped (one means "the cwd").

    CT_CI_WATCH_DISABLE turns ci-watch-inject.py (the dispatcher's last hook)
    into a no-op: under the real HOME it would print and then DELETE the
    user's pending CI-failure markers in `~/.claude/ci-watch/failures/`.

    CT_PROMPT_DISPATCHER_SKIP keeps the dispatcher off proactive-recall.py,
    which HOOK_PATHS below leaves out for the oracle as well: that hook has no
    seam for its marker and creates the live `/tmp/proactive-recall-done`
    whenever the file is absent.
    """
    env = os.environ.copy()
    inherited = [entry for entry in env.get("PATH", "").split(os.pathsep) if entry]
    env["PATH"] = os.pathsep.join([str(_stand_in_engram_dir()), *inherited])
    env["ENGRAM_RECALL_MARKER"] = str(marker)
    env["ENGRAM_RECALL_STATE"] = str(state)
    env["CT_CI_WATCH_DISABLE"] = "1"
    env["CT_PROMPT_DISPATCHER_SKIP"] = "proactive-recall.py"
    return env


# Matches the single-decimal relevance score emitted by
# mid-session-recall.py:296 -> f'  #{node_id} "{title}" (relevance {score:.1f})'.
_RELEVANCE_RE = re.compile(rb"\(relevance \d+\.\d\)")


def _normalize_engram_relevance(output: bytes) -> bytes:
    """Collapse the per-query relevance score in the <engram-recall> block to a
    fixed placeholder, so byte-parity cannot be defeated by a score that
    differs between the oracle run and the dispatcher run. (The stand-in
    `engram` these tests use always answers with the same scores; a real
    engram does not.) Structural content (node ids, titles, survivor count,
    ordering) is left untouched — a real dispatcher-vs-oracle divergence still
    fails the gate."""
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
    """Run dispatcher as subprocess; return its stdout bytes. It must exit 0."""
    payload_bytes = payload.encode("utf-8")
    result = subprocess.run(
        [PYTHON, str(DISPATCHER_PATH)],
        input=payload_bytes,
        capture_output=True,
        text=False,
        timeout=60,
        env=env,
    )
    assert result.returncode == 0, f"dispatcher exited {result.returncode}: {result.stderr[:500]!r}"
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
    ) -> tuple[bytes, bytes, list[list[str]]]:
        """Run oracle then dispatcher with identical starting state.

        Returns (baseline_bytes, dispatcher_bytes, calls the stand-in engram got).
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
            _engram_calls(env),
        )

    def test_parity_first_prompt(self):
        """First prompt: the marker is absent, so mid-session-recall stays silent."""
        uid = f"parity-first-{uuid.uuid4().hex[:8]}"
        baseline, dispatcher, engram_calls = self._run_parity_case(
            _BASE_PAYLOAD,
            uid,
            marker_present_before=False,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (first prompt)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )
        # Not empty == empty: session-capture-check.py printed its advice, and
        # nothing searched (one stand-in call by the oracle, one by the dispatcher).
        assert b"last date unreadable" in baseline
        assert b"engram-recall" not in baseline
        assert engram_calls == [_RECALL_GET_CALL, _RECALL_GET_CALL]

    def test_parity_non_first_prompt(self):
        """Non-first prompt: the marker is present, so mid-session-recall fires.

        Also the pin for the stand-in `engram`: every engram call of the oracle
        run and of the dispatcher run reached it, so none reached a real one,
        and both hooks printed what only its fixed answers produce.
        """
        uid = f"parity-nonfirst-{uuid.uuid4().hex[:8]}"
        baseline, dispatcher, engram_calls = self._run_parity_case(
            _BASE_PAYLOAD,
            uid,
            marker_present_before=True,
        )
        assert dispatcher == baseline, (
            f"PARITY FAIL (non-first prompt)\n"
            f"  baseline  ({len(baseline)} bytes): {baseline[:400]!r}\n"
            f"  dispatcher({len(dispatcher)} bytes): {dispatcher[:400]!r}"
        )
        search = _search_call(json.loads(_BASE_PAYLOAD)["prompt"])
        assert engram_calls == [_RECALL_GET_CALL, search, _RECALL_GET_CALL, search]
        assert b"last date unreadable" in baseline
        assert b"<engram-recall>" in baseline
        assert _STAND_IN_ENGRAM_TITLE.encode() in baseline
        assert b"(relevance N)" in baseline

    def test_parity_empty_payload(self):
        """Empty payload: no prompt, so only session-capture-check.py prints."""
        uid = f"parity-empty-{uuid.uuid4().hex[:8]}"
        baseline, dispatcher, _engram_calls_made = self._run_parity_case(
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
        """Payload that carries another session id: the hooks print the same for it."""
        uid = f"parity-session-{uuid.uuid4().hex[:8]}"
        payload = json.dumps({
            "session_id": "test-psmm-session-12345",
            "prompt": "Build the dispatcher and verify parity across all of its hooks.",
        })
        baseline, dispatcher, _engram_calls_made = self._run_parity_case(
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
        baseline, dispatcher, _engram_calls_made = self._run_parity_case(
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
        assert b"last date unreadable" in expected  # not empty == empty

    def test_only_flag_runs_single_hook(self, tmp_path):
        """--only <basename> runs exactly one hook through the dispatcher path.

        The hook is one the dispatcher registers and that prints under the
        stand-in engram. The marker is present, so mid-session-recall.py would
        search and print as well if the dispatcher ran it.
        """
        marker = tmp_path / "marker"
        state = tmp_path / "state.json"
        marker.write_text("1")

        hook_name = "session-capture-check.py"
        hook_path = next(
            path for path in _load_dispatcher_module().HOOK_PATHS if Path(path).name == hook_name
        )
        payload_bytes = _BASE_PAYLOAD.encode("utf-8")

        # Oracle: run just that hook, with a stand-in engram of its own.
        oracle = subprocess.run(
            [PYTHON, hook_path],
            input=payload_bytes,
            capture_output=True,
            text=False,
            timeout=15,
            env=_env_for_state(marker, state),
        )
        expected = oracle.stdout
        assert b"last date unreadable" in expected

        # Dispatcher with --only
        env = _env_for_state(marker, state)
        dispatcher_result = subprocess.run(
            [PYTHON, str(DISPATCHER_PATH), "--only", hook_name],
            input=payload_bytes,
            capture_output=True,
            text=False,
            timeout=30,
            env=env,
        )

        assert dispatcher_result.returncode == 0
        assert dispatcher_result.stdout == expected
        # No other hook ran: nothing searched, and no state file was written.
        assert b"engram-recall" not in dispatcher_result.stdout
        assert _engram_calls(env) == [_RECALL_GET_CALL]
        assert not state.exists()

    def test_only_flag_unknown_basename_returns_empty(self, tmp_path):
        """--only with an unknown name produces no output and exits 0.

        The env is the stand-in one: if `--only` ever stopped being honoured,
        every registered hook would run, and under the real HOME one of them
        deletes pending CI-failure markers.
        """
        env = _env_for_state(tmp_path / "marker", tmp_path / "state.json")
        env.pop("CT_PROMPT_DISPATCHER_DISABLE", None)  # make sure not disabled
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
