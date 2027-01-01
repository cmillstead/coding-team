"""Repo-wide pytest setup: root pytest's temp dirs inside the repo.

This lives at the repo root, not in hooks/tests/conftest.py, because pytest
reads `basetemp` once, while it configures itself. A conftest.py below the
root is only loaded that early when a path inside its directory is given on
the command line; for the full-suite command (`pytest -q <repo>`) it is loaded
during collection, after the temp-dir factory has already taken the default,
and setting the option then does nothing. The root conftest.py is loaded
early for every invocation inside the repo. Command-line options are
registered here for the same reason: an option registered by a conftest.py
that is loaded during collection is unknown when the command line is parsed.
"""

import os
import re
import shutil
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent

# `<repo>/.pytest-tmp/<pid>/` is one pytest process's basetemp. A pid has at
# most 10 digits here: a longer number is no pid, and `os.kill` raises
# OverflowError for one that does not fit a C int.
_BASETEMP_NAME_RE = re.compile(r"(\d{1,10})")


def pytest_addoption(parser):
    """Register the opt-in flags for the expensive hook tests.

    The markers they unlock are gated in hooks/tests/conftest.py
    (`_GATED_MARKERS`).
    """
    parser.addoption(
        "--run-llm-judge",
        action="store_true",
        default=False,
        help="Run expensive LLM-as-judge agent quality tests (~$0.05 each)",
    )
    parser.addoption(
        "--run-llm-eval",
        action="store_true",
        default=False,
        help="Run llm_eval skill-routing tests that shell out to the real claude CLI",
    )


def process_exists(pid: int) -> bool:
    """True unless the OS says no process has this pid.

    Anything that is not a plain "no such process" counts as alive (another
    user's process, a number `os.kill` cannot take), so a caller that removes
    the leftovers of dead processes errs towards keeping them.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):
        return True
    return True


def remove_dirs_of_dead_pids(parent: Path, name_pattern: re.Pattern) -> list[Path]:
    """Remove the dirs directly under `parent` that a dead process left; return them.

    A dir goes only when its whole name matches `name_pattern` (group 1 is the
    pid of the process that made it), it is a real dir and not a symlink, it
    is this user's, and no process with that pid exists. A live pid's dir is
    never removed. `shutil.rmtree` unlinks a symlink found inside the tree
    without following it, so what the link points at is left whole. A dir
    that could not be fully removed is not reported. Never raises for an
    entry it cannot read or remove.
    """
    removed = []
    try:
        candidates = list(parent.iterdir())
    except OSError:
        return removed
    for path in candidates:
        owner = name_pattern.fullmatch(path.name)
        try:
            if owner is None or path.is_symlink() or not path.is_dir():
                continue
            if path.lstat().st_uid != os.getuid() or process_exists(int(owner.group(1))):
                continue
        except (OSError, OverflowError):
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            removed.append(path)
    return removed


def remove_basetemps_of_dead_processes(pytest_tmp: Path) -> list[Path]:
    """Remove the `<pid>/` basetemps under `pytest_tmp` whose process is gone; return them."""
    return remove_dirs_of_dead_pids(pytest_tmp, _BASETEMP_NAME_RE)


def pytest_configure(config):
    """Root pytest's tmp dirs at `<repo>/.pytest-tmp/<pid>/` unless --basetemp is given.

    Root cause (task #12, now HISTORICAL — see F3 below): write-guard.py's
    _orchestrator_exemption_category() used to treat ANY path starting with
    the literal prefix "/tmp" as an always-allowed orchestrator scratch
    file when no plan_root was known (by design, for real /tmp scratch
    work). On Linux (incl. GitHub Actions ubuntu-latest), /tmp is a real,
    non-symlinked directory, so pytest's default tmp_path base resolves to
    a literal /tmp/pytest-of-<user>/... path — a Phase5 test repo built
    under tmp_path then silently satisfied the /tmp exemption and the
    guard under test never fired, regardless of active-plan detection. On
    macOS this never reproduced because /tmp is a symlink to /private/tmp
    and pytest resolves tmp_path through it, so local runs looked green
    while CI was red.

    F3 removed the /tmp exemption from write-guard.py entirely — it was
    unreachable dead code in production (check_phase5 only ever calls
    _orchestrator_exemption_category once plan_root is confirmed non-None,
    so a /tmp-keyed branch could never return anything but None there).
    /tmp is therefore no longer special-cased by the gate at all: a test
    repo built directly under /tmp is now gated exactly like one anywhere
    else, so THIS specific root cause can no longer reproduce via this
    pathway. The rerooting is kept anyway — it still serves a second,
    independent purpose: rooting tmp dirs at the repo root, NOT under
    hooks/ (write-guard.py's is_instruction_file() treats any .py under a
    path containing a "hooks" segment as behavioral, which a
    hooks/.pytest-tmp/ placement would have made every test .py file
    falsely match), means the basetemp itself neither starts with "/tmp"
    nor has a "hooks" segment on any platform. A path a test builds below
    it still can: the `hermetic_home` and `fake_hooks_home` fixtures make
    `<tmp_path>/…/.claude/hooks`. And the repo itself lives under
    `~/.claude/skills/…`, so write-guard's unanchored patterns
    (`SKILL_MD_PATTERN`, `IDENTITY_FILE_PATTERNS`) match every `SKILL.md`
    under `tmp_path` on this machine. Only applies when --basetemp wasn't
    explicitly passed on the command line.

    The basetemp is rooted in a PER-PROCESS subdirectory
    (.pytest-tmp/<pid>/) rather than a single shared .pytest-tmp/.
    Two concurrent pytest processes (e.g. concurrent agents) must not
    share one basetemp: on startup pytest rm_rf's and recreates its
    basetemp, so a shared fixed path lets process B wipe process A's
    temp tree mid-test — surfacing as FileExistsError on .pytest-tmp
    and "could not write config file .../.git/config: No such file or
    directory" (the cwd deleted underneath a running test). Keying the
    subdir on os.getpid() confines each process's startup rm_rf to its
    own dir, so there is no cross-process collision (TRK-132). The
    .pytest-tmp/ parent stays gitignore-covered.

    Nothing else ever removes a `<pid>/` dir, and every pytest process
    (a run, a child pytest a test starts, a pytest a hook starts) makes
    one, so each start first removes the dirs of processes that no longer
    exist. That sweep is housekeeping: whatever goes wrong in it, the run
    goes on.
    """
    if config.option.basetemp is None:
        try:
            remove_basetemps_of_dead_processes(REPO_ROOT / ".pytest-tmp")
        except (OSError, ValueError, OverflowError, RuntimeError) as error:
            # Housekeeping only: a failed sweep is reported and the run goes on.
            print(f"conftest: could not sweep old test dirs: {error!r}", file=sys.stderr)
        base = REPO_ROOT / ".pytest-tmp" / str(os.getpid())
        base.mkdir(parents=True, exist_ok=True)
        config.option.basetemp = str(base)
