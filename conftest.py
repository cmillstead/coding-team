"""Repo-wide pytest setup: root pytest's temp dirs inside the repo.

This lives at the repo root, not in hooks/tests/conftest.py, because pytest
reads `basetemp` once, while it configures itself. A conftest.py below the
root is only loaded that early when a path inside its directory is given on
the command line; for the full-suite command (`pytest -q <repo>`) it is loaded
during collection, after the temp-dir factory has already taken the default,
and setting the option then does nothing. The root conftest.py is loaded
early for every invocation inside the repo.
"""

import os
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent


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
    falsely match), means no test path can start with "/tmp" or contain
    "hooks" on any platform. Only applies when --basetemp wasn't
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
    """
    if config.option.basetemp is None:
        base = REPO_ROOT / ".pytest-tmp" / str(os.getpid())
        base.mkdir(parents=True, exist_ok=True)
        config.option.basetemp = str(base)
