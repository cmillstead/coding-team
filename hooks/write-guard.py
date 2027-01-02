#!/usr/bin/env python3
"""Claude Code PreToolUse hook: consolidated write guard.

You are a file-write integrity guardian. Consolidates 4 guards into one:
1. Phase 5 edit guard — blocks orchestrator edits to non-allowlisted files during execution
2. Migration guard — blocks edits to deployed migration files
3. No-mocks guard — blocks mock usage in test files
4. Identity framing check — advisory when agent/skill files lack identity framing

Execution order: first block wins, but advisory checks always run.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(__file__))

import re
import subprocess
from pathlib import Path

from _lib import event as _event
from _lib import graduated_checks as _graduated_checks
from _lib import output as _output
from _lib.active_plan import (
    AmbiguousActivePlanError,
    INSTRUCTION_ALLOWLIST_KEY,
    MalformedInstructionAllowlistError,
    _parse_frontmatter,
    _resolve_target_git_roots,
    find_active_plan,
    find_active_plan_cached,
    read_instruction_allowlist,
)


# ---------------------------------------------------------------------------
# Phase 5 edit guard
# ---------------------------------------------------------------------------


def _orchestrator_exemption_category(
    file_path: str, *, plan_root: "Path | None" = None
) -> "str | None":
    """Return which orchestrator-exempt root FILE_PATH matches, or None.

    Checked in priority order — a path could structurally match more than
    one root (e.g. a memory/ dir nested inside .paul/), and the roots are
    NOT interchangeable: some are unconditional, one is not, so the caller
    must know exactly which root matched rather than a bare bool.
    check_phase5() calls this directly so it can apply the memory/-specific
    conjunction with is_instruction_file() without re-deriving which root
    actually matched. No other production caller exists (P2-C removed the
    is_orchestrator_file() wrapper — it had zero production callers and its
    own tests never exercised how check_phase5 actually calls this
    function, which is why the P1-A worktree bypass shipped green).

    `plan_root`, when supplied, is the repo the CALLER already resolved as
    owning FILE_PATH and confirmed to be armed (check_phase5 derives it from
    FILE_PATH's own git identity via _resolve_target_git_roots(), then only
    reaches this function once find_active_plan_cached(plan_root=plan_root)
    found an active plan for that exact repo). So `plan_root is not None`
    already MEANS "FILE_PATH belongs to an armed repo".

    F3: there used to be a fourth, /tmp-based root here ("a scratch file in
    /tmp stays exempt"), removed as DEAD PRODUCTION CODE. check_phase5 only
    ever calls this function once plan_root has been confirmed non-None (it
    returns early on `plan_root is None` before ever reaching this call —
    see its docstring), so a /tmp branch keyed on `plan_root is not None`
    could never return anything but None in production; the "genuinely
    exempt /tmp scratch" case it was meant to protect was ALREADY handled
    by that same upstream early return, one level up. Keeping an
    unreachable exemption branch in a security-adjacent guard invites a
    future reader to "restore" it — which is exactly how the P1-A worktree
    bypass came to exist in the first place (a containment comparison
    added to this same branch, which went the wrong way on a linked
    worktree). A /tmp path is therefore not a distinct exemption root at
    all now; it falls through this function like any other path that
    doesn't match .paul, vault, or memory/.
    """
    try:
        path = Path(file_path)
        parts = path.parts

        # .paul/ — UNCONDITIONAL. check_paul_phase_gate() (main()'s second
        # blocking check) governs everything under .paul/phases/<dir>/, and
        # those artifacts (DISCOVERY.md, GROUND.md, ...) classify as
        # behavioral instruction files. Conjoining this with
        # is_instruction_file() would block them here, before
        # check_paul_phase_gate ever runs — making that gate unreachable
        # and killing the PAUL workflow. Component match, not substring, so
        # `x.paul.bak` does not falsely match.
        if ".paul" in parts:
            return "paul"

        # Obsidian vault — UNCONDITIONAL. Vault notes are KB reference
        # material; nothing loads agent prompts from the vault, so a note
        # nested under a component literally named "agents" or "phases" is
        # still just a note (204 real vault notes live this way). Match the
        # consecutive component pair rather than anchoring to
        # ~/Documents/obsidian-vault (the vault may be reached via a
        # symlinked $HOME) or a bare "obsidian-vault" component (too loose).
        for i in range(len(parts) - 1):
            if parts[i] == "Documents" and parts[i + 1] == "obsidian-vault":
                return "vault"

        # memory/ — CONDITIONAL. Orchestrator-owned data, but a behavioral
        # instruction file could plausibly be laundered through it, so the
        # caller additionally requires `not is_instruction_file(...)`
        # before treating a memory/ match as exempt. Component match, not
        # substring, so `mymemory/` does not falsely match.
        if "memory" in parts:
            return "memory"

        return None
    except Exception:
        # Any path-construction/comparison failure -> not exempt
        # (fail-closed: None means "gate applies"). Not reachable via the
        # input today, since nothing above resolves it — kept as defensive
        # depth, not a hot path.
        return None


# Behavioral instruction files: high-impact surface — always delegate
# regardless of edit size. A 1-line change to an agent prompt, a skill
# definition, or a hook can cascade through the entire pipeline.
#
# Classification is a POSITIVE allowlist of behavioral roles, NOT mere
# membership under /skills/. The bare "/skills/" substring used to live in
# this list and over-classified co-located reference/DATA files (e.g.
# `codex-learnings.d/*.md`, `reference.md`, `references/*.md`) as behavioral
# instruction files — appending a row to a learnings table cannot cascade
# through any pipeline. We gate by role instead:
#
#   - basename SKILL.md / SKILL.md.tmpl / CLAUDE.md  -> behavioral
#   - any .md inside an agents/prompts/phases/workers/commands/steps dir
#     -> behavioral (these dirs hold prompt/role content)
#   - any .py/.sh inside a hooks dir                  -> behavioral
#
# Everything else co-located under /skills/ (references/, docs/, cookbook/,
# memory/, top-level *-learnings.md / reference.md / README.md, etc.) is a
# reference/data doc and is NOT gated. memory/ is also covered by
# _orchestrator_exemption_category().
BEHAVIORAL_INSTRUCTION_BASENAMES = {"SKILL.md", "SKILL.md.tmpl", "CLAUDE.md"}
BEHAVIORAL_INSTRUCTION_DIRS = {
    "agents",
    "prompts",
    "phases",
    "workers",
    "commands",
    "steps",
}


def is_instruction_file(file_path: str) -> bool:
    """Return True only for behavioral instruction files — high-impact surface.

    Uses structural Path matching (Path.parts / basename), not substring
    checks, so co-located reference/data docs are not swept in by a parent
    directory name. See BEHAVIORAL_INSTRUCTION_* for the exact rule.
    """
    path = Path(file_path)
    name = path.name
    if name in BEHAVIORAL_INSTRUCTION_BASENAMES:
        return True

    parts = path.parts
    suffix = path.suffix.lower()

    # Hooks: only executable hook scripts are behavioral; co-located .md
    # notes / test data under a hooks dir are not.
    if "hooks" in parts and suffix in (".py", ".sh"):
        return True

    # Prompt/role docs live in dedicated behavioral subdirs.
    if suffix == ".md" and any(d in parts for d in BEHAVIORAL_INSTRUCTION_DIRS):
        return True

    return False


def _is_declared_instruction_file(
    file_path: str, allowed: frozenset[Path]
) -> bool:
    """Return True only when file_path IS one of the plan-declared paths.

    Comparison is structural `Path` equality on RESOLVED ABSOLUTE paths —
    never a SUBSTRING or PREFIX test, never `startswith`, never raw string
    equality (case study #35). The `in` below is set membership over
    `Path` objects, which is `Path.__eq__` on whole resolved paths — that
    is the safe operation, not the banned one. A declared `agents/x.md`
    therefore does NOT authorize `evil/agents/x.md` (different parts) or
    `agents/x.md.backup.md` (different final component).

    Fails CLOSED: any resolution error returns False, which blocks.

    Catches `RuntimeError` alongside `OSError`/`ValueError` — VERIFIED on
    Python 3.11.14 (the version this repo targets): `Path.resolve()` on a
    self-referential symlink (ELOOP) raises `RuntimeError`, not `OSError`.
    Without this, an ELOOP path propagates past this function to the
    top-level handler, which emits its own crash-block — so a negative test
    on this path would pass BECAUSE THE HOOK CRASHED, not because the
    matcher correctly rejected the path (P2-7, deferred from the
    reachability plan; closed here since the matcher is new code this task
    introduces).
    """
    try:
        return Path(file_path).resolve() in allowed
    except (OSError, ValueError, RuntimeError):
        return False


# Acknowledged-override escape hatch. This hook is a process-global
# PreToolUse Edit|Write hook that fires identically inside a dispatched
# sub-agent — Claude Code's PreToolUse event payload carries no reliable
# "this edit is inside a sub-agent" or "PROMPT_CRAFT_ADVISORY" signal
# (only tool_name / tool_input / tool_result are exposed; raw events add
# session_id / cwd / transcript_path, none of which distinguish a
# sub-agent edit from an orchestrator edit). So "go through the Agent
# tool" is NOT a real escape — it loops back into this same block. The
# only deliberate-human path is this opt-in env var, mirroring the
# `# mock-ok:` escape hatch (Golden Principle #1). Default is block.
INSTRUCTION_EDIT_OVERRIDE_ENV = "WRITE_GUARD_ALLOW_INSTRUCTION_EDIT"
MIGRATION_EDIT_OVERRIDE_ENV = "WRITE_GUARD_ALLOW_MIGRATION_EDIT"

# A plan left `status: in-progress` for longer than this is almost
# certainly stale (the orchestrator forgot the Phase 6 -> complete
# transition). We don't auto-unblock on staleness (fail-safe), but we
# surface it in the block message so the operator can fix it in one read.
STALE_PLAN_AGE_DAYS = 3


def _instruction_edit_overridden() -> bool:
    """True if the operator has explicitly acknowledged an instruction-file edit."""
    value = os.environ.get(INSTRUCTION_EDIT_OVERRIDE_ENV, "")
    return value.strip().lower() in ("1", "true", "yes", "on")


def _migration_edit_overridden() -> bool:
    """True if the operator has explicitly acknowledged a migration-file edit."""
    value = os.environ.get(MIGRATION_EDIT_OVERRIDE_ENV, "")
    return value.strip().lower() in ("1", "true", "yes", "on")


def _plan_staleness_note(plan: Path) -> str:
    """Return an advisory line if the arming plan looks stale, else ''."""
    try:
        import time

        age_days = (time.time() - plan.stat().st_mtime) / 86400.0
    except OSError:
        return ""
    if age_days >= STALE_PLAN_AGE_DAYS:
        return (
            f"\nNOTE: this plan was last modified {age_days:.0f} days ago — "
            f"it may be STALE (an orchestrator that finished Phase 6 should "
            f"have set `status: complete`). If the pipeline is actually done, "
            f"mark the plan complete to disarm this gate."
        )
    return ""


def _text_after_edit(current: str, tool_input: dict) -> "str | None":
    """Return `current` with an Edit applied, or None if its strings are not strings."""
    old_string = tool_input.get("old_string", "")
    new_string = tool_input.get("new_string", "")
    if not isinstance(old_string, str) or not isinstance(new_string, str):
        return None
    count = -1 if tool_input.get("replace_all") else 1
    return current.replace(old_string, new_string, count)


def _plan_edit_result_not_in_progress(
    tool_name: "str | None", tool_input: "dict | None", target: Path
) -> bool:
    """Return True iff the POST-edit plan content would NOT be status: in-progress.

    TRK-161 helper. Reconstructs what `target` will contain after this
    Write/Edit and parses its frontmatter. Exception-total (never raises):
      - Write -> uses tool_input["content"] verbatim (no file read, so a
        write-repair of an UNREADABLE plan still works). A non-str content
        (e.g. JSON `null` -> None) cannot be sliced/parsed, so it returns
        False (fail closed) rather than letting `None[:4096]` raise TypeError.
      - Edit  -> reads the current file text (OSError/PermissionError -> False,
        i.e. an unreadable plan cannot be edit-repaired) and applies
        old_string->new_string (honoring replace_all: all vs. first only). A
        non-str old_string/new_string (e.g. JSON `null`) returns False rather
        than letting `str.replace(None)` raise TypeError.
      - a duplicate-key result raises AmbiguousActivePlanError from
        _parse_frontmatter -> caught -> False.
    Returning False on any failure is FAIL CLOSED: a recovery edit must
    POSITIVELY prove its result is not in-progress before it is allowed.
    """
    tool_input = tool_input or {}
    if tool_name == "Write":
        new_content = tool_input.get("content", "")
        if not isinstance(new_content, str):
            return False
    else:
        try:
            current = target.read_text(encoding="utf-8", errors="replace")
        except (OSError, PermissionError):
            return False
        new_content = _text_after_edit(current, tool_input)
        if new_content is None:
            return False
    try:
        fm = _parse_frontmatter(new_content[:4096])
    except AmbiguousActivePlanError:
        return False
    return fm.get("status") != "in-progress"


def _is_ambiguity_recovery_edit(
    tool_name: "str | None",
    file_path: str,
    tool_input: "dict | None",
    plan_root: Path,
) -> bool:
    """Return True iff this edit is a reachable ambiguity-recovery edit.

    TRK-161. Exception-total (never raises): any failure -> False (block).
    ALL THREE conditions must hold:
      1. `file_path` is a DIRECT child of `<plan_root>/docs/plans/` and ends
         `.md`. The parent comparison is STRUCTURAL Path equality on resolved
         paths — NOT substring / startswith / is_relative_to — so a nested
         `docs/plans/agents/x.md` (whose parent is docs/plans/agents) FAILS.
      2. `file_path` is NOT a behavioral instruction file. is_instruction_file()
         classifies by BASENAME first, so CLAUDE.md / SKILL.md / SKILL.md.tmpl
         are instruction files in ANY directory — including directly under
         docs/plans/. Without this explicit exclusion, `docs/plans/CLAUDE.md`
         and `docs/plans/SKILL.md` would pass condition 1 and slip through as
         "recovery" edits, granting instruction-file authority the ambiguity
         gate exists to withhold. This invariant is enforced HERE, by this
         check — it is NOT a structural property of a docs/plans/*.md path.
      3. `_plan_edit_result_not_in_progress(...)` is True — so a new
         in-progress plan or a planned->in-progress promotion cannot slip
         through (its result would be in-progress).
    Because a single Edit/Write touches one file and condition 3 forbids an
    in-progress result, the in-progress plan count can only stay or decrease.
    Condition 2 guarantees this recovery never grants instruction-file
    authority.
    """
    try:
        target = Path(file_path)
        plans_dir = (plan_root / "docs" / "plans").resolve()
        if target.resolve().parent != plans_dir:
            return False
        if target.suffix != ".md":
            return False
        if is_instruction_file(file_path):
            return False
        return _plan_edit_result_not_in_progress(tool_name, tool_input, target)
    except (OSError, ValueError, RuntimeError, TypeError):
        return False


def check_phase5(
    file_path: str,
    tool_name: "str | None" = None,
    tool_input: "dict | None" = None,
) -> str | None:
    """Check coding-team pipeline edit guard. Returns block reason or None.

    `tool_name`/`tool_input` are supplied by main() so the ambiguity handler
    can recognize a reachable ambiguity-recovery edit (TRK-161): a
    docs/plans/*.md edit whose POST-edit result is not `status: in-progress`
    is allowed even while >=2 plans race to in-progress, so the documented
    remedy (demote one plan) is not itself blocked by the same gate. They
    default to None so a legacy `check_phase5(file_path)` call still parses.

    Root resolution is TARGET-scoped (P1-5): both the active-plan lookup and
    the orchestrator-exemption containment check use the repo that OWNS
    file_path, resolved via `_resolve_target_git_roots()` — never the
    process's cwd. This means relocating the working directory (e.g.
    running from an unrelated repo, or a repo with an empty docs/plans/)
    cannot disarm or rearm the gate for a given file; only the file's own
    git identity can. If file_path is not inside any git repository, the
    gate is dormant for it (there is no pipeline-owning repo to consult).

    Pipeline state is derived from the active plan file (under
    `<owning repo>/docs/plans/`) via `find_active_plan_cached()`. The
    active plan is the unique plan whose YAML frontmatter declares
    `status: in-progress`. When such a plan exists, behavioral
    instruction-file edits are blocked — a 1-line change to an agent
    prompt, skill, or hook can cascade through the entire pipeline.

    When no active plan exists, all edits are allowed: there is no
    pipeline to gate against.

    If multiple plans claim `status: in-progress` or a plan is
    unreadable, fail closed and block with a remediation message.

    Escape hatch: the active plan's `instruction_files` frontmatter key is
    the PREFERRED route to a deliberate instruction-file edit — it declares
    exactly which files the reviewed plan authorizes. Set
    WRITE_GUARD_ALLOW_INSTRUCTION_EDIT=1 only as the EMERGENCY route (it
    disarms the gate for every instruction file for the whole session; it
    also covers the ambiguous/stale-state block so a wedged gate is
    recoverable).
    """
    overridden = _instruction_edit_overridden()
    worktree_root, plan_root = _resolve_target_git_roots(file_path)
    if plan_root is None:
        # file_path is not inside any git repository -> not pipeline-gated.
        # Do NOT fall back to cwd here — that reintroduces the defect this
        # target-scoped resolution exists to close (P1-5).
        return None

    # P2-A: compute the exemption category BEFORE the active-plan lookup,
    # and return early for the UNCONDITIONAL roots (.paul, vault), so an
    # ambiguous plan state (multiple in-progress plans, or an unreadable
    # one) cannot shadow them. check_paul_phase_gate() (main()'s own
    # downstream gate) must stay reachable regardless of plan state —
    # conjoining .paul with the ambiguity block below made it unreachable
    # exactly when two plans race to in-progress, silently killing the
    # PAUL workflow at the worst possible moment. memory/ is NOT
    # unconditional (see _orchestrator_exemption_category()'s docstring)
    # and is re-evaluated below, once an active plan is confirmed — this
    # does not weaken the ambiguity block for it or for any non-exempt
    # path (/tmp included, since F3 it isn't a distinct category at all),
    # which still fails closed exactly as before.
    category = _orchestrator_exemption_category(file_path, plan_root=plan_root)
    if category in ("paul", "vault"):
        return None

    try:
        active = find_active_plan_cached(plan_root=plan_root)
    except AmbiguousActivePlanError as exc:
        if overridden:
            return None
        # TRK-161: the documented remedy for this wedged state — demote one of
        # the racing in-progress plans — is itself a docs/plans/*.md edit, so
        # without this branch it would be blocked by the very gate it is meant
        # to clear (self-deadlock). Allow a docs/plans/*.md edit whose POST-edit
        # result is not `status: in-progress`; arming a new plan, a
        # planned->in-progress promotion, an instruction-file edit, and a nested
        # docs/plans/<subdir>/*.md edit all fail one of the two conditions and
        # stay blocked.
        if _is_ambiguity_recovery_edit(
            tool_name, file_path, tool_input, plan_root
        ):
            return None
        return (
            f"BLOCKED: cannot determine active plan state — {exc}.\n\n"
            f"File: {file_path}\n\n"
            f"REACHABLE REMEDY: edit exactly ONE of the in-progress plan files "
            f"under docs/plans/ and set its frontmatter to `status: complete` "
            f"(or `status: planned`). That single demotion is PERMITTED even "
            f"while the gate is wedged, because it is a docs/plans/*.md edit "
            f"whose RESULT is not `status: in-progress` — the hook allows it as "
            f"an ambiguity-recovery edit. Editing an instruction file, arming a "
            f"NEW in-progress plan, or a nested docs/plans/<subdir>/*.md edit "
            f"all stay blocked.\n"
            f"To proceed deliberately for this one edit instead, set "
            f"{INSTRUCTION_EDIT_OVERRIDE_ENV}=1 in the environment."
        )
    if active is None:
        # No active plan -> no pipeline state to gate.
        return None
    if category is not None:
        # memory/ is the one exempt root that is NOT unconditional — an
        # instruction file must not be laundered through it. "paul" and
        # "vault" already returned above, so only "memory" can still be
        # non-None here — it's the only remaining category this extra
        # conjunction needs to apply to. (/tmp isn't a category
        # _orchestrator_exemption_category() can return at all since F3,
        # so it can't reach this point either.)
        if category != "memory" or not is_instruction_file(file_path):
            return None

    # Behavioral instruction files: ALWAYS delegate — high-impact surface
    # regardless of edit size. Source code: allowed for small edits
    # (orchestrator uses a ≤20-line threshold).
    if is_instruction_file(file_path):
        if overridden:
            return None

        # Plan-scoped allowlist. The active plan may declare which
        # instruction files it is authorized to edit. Declared -> allow.
        # Undeclared, key absent, or unparseable -> BLOCK.
        #
        # FAIL CLOSED: every branch below that is not an explicit
        # "declared" match returns a block reason. No `except` returns
        # None (memory/feedback-hooks-fail-open.md, case study #44).

        # --- D1: reject a stale-POSITIVE cache hit -------------------------
        # `active` above came from `find_active_plan_cached()`. Re-resolve it
        # via the AUTHORITATIVE UNCACHED path on THIS branch only, before any
        # allowlist authority is attached to it. A cache hit can return plan A
        # while the authoritative call would raise `AmbiguousActivePlanError`
        # (`hooks/_lib/active_plan.py:467-474`). Because the allowlist
        # attaches per-file authority to the SPECIFIC plan path returned,
        # that misidentification is an authorization bug, not just a
        # staleness quirk: plan A's declaration would be honored while plan B
        # is the plan actually armed. This does not touch the general cache —
        # it costs one extra directory scan only on this rare branch
        # (instruction file being edited AND a plan armed), and it does not
        # close the general stale-POSITIVE hole (still open — see the
        # Deferred items subsection).
        try:
            find_active_plan(plan_root=plan_root)
        except AmbiguousActivePlanError:
            return (
                f"BLOCKED: cannot determine active plan state — more than "
                f"one plan is `status: in-progress`, or on-disk state "
                f"changed since the cached lookup. This is a fail-closed "
                f"block on the instruction-file gate specifically: the "
                f"allowlist would otherwise attach edit authority to "
                f"whichever plan the cache happened to return.\n\n"
                f"File: {file_path}\n\n"
                f"Resolve the ambiguity (finish or archive the extra "
                f"plan(s)) and retry."
            )

        # --- D2: resolve declared entries against the file's OWN WORKTREE,
        # not the plan's location -------------------------------------------
        # `plan_root` (computed earlier in check_phase5 via
        # `_resolve_target_git_roots()`) is derived through `--git-common-dir`
        # and always lands on the MAIN checkout, even when `file_path` is
        # under a linked worktree. Declared entries must resolve against
        # `worktree_root` instead (Step 4a) so a correctly-declared file
        # matches identically from the main checkout or any linked worktree.
        # The plan itself is still found via the shared `plan_root` above —
        # only the allowlist's root changes.
        try:
            allowed = read_instruction_allowlist(active, worktree_root)
        except MalformedInstructionAllowlistError as exc:
            # The cause only. For an empty entry, _lib/active_plan.py goes on to
            # say that an edit of the plan is blocked as well, which is wrong:
            # with one plan armed, check_phase5() lets that edit through.
            cause = str(exc).split(" STOP and escalate", 1)[0]
            return (
                f"BLOCKED: the active plan's `{INSTRUCTION_ALLOWLIST_KEY}` "
                f"declaration is unusable — {cause}\n\n"
                f"File:        {file_path}\n"
                f"Arming plan: {active}\n\n"
                f"Repair the list in the frontmatter of {active}. This guard "
                f"allows that edit, because one plan is armed and a plan is not "
                f"an instruction file. List only files that the reviewed plan "
                f"covers; if you cannot tell which those are, stop and ask the "
                f"user. Accepted `{INSTRUCTION_ALLOWLIST_KEY}` forms "
                f"(repo-root-relative paths, no empty entries):\n"
                f"  - inline comma: {INSTRUCTION_ALLOWLIST_KEY}: "
                f"agents/ct-qa-reviewer.md, hooks/write-guard.py\n"
                f"  - block list:   `{INSTRUCTION_ALLOWLIST_KEY}:` then "
                f"indented `- agents/ct-qa-reviewer.md` lines\n"
                f"  - flow list:    {INSTRUCTION_ALLOWLIST_KEY}: "
                f"[agents/ct-qa-reviewer.md, hooks/write-guard.py]\n"
                f"To recover a wedged gate, the operator sets "
                f"{INSTRUCTION_EDIT_OVERRIDE_ENV}=1 in the environment."
            )
        except Exception as exc:  # noqa: BLE001 — fail closed, never allow
            return (
                f"BLOCKED: could not evaluate the active plan's "
                f"`{INSTRUCTION_ALLOWLIST_KEY}` allowlist — {exc!r}\n\n"
                f"File:        {file_path}\n"
                f"Arming plan: {active}\n\n"
                f"This is a fail-closed block. Report it to the user. To "
                f"recover, set {INSTRUCTION_EDIT_OVERRIDE_ENV}=1."
            )

        if allowed is not None and _is_declared_instruction_file(
            file_path, allowed
        ):
            return None

        if allowed is None:
            declared_note = (
                f"Declared `{INSTRUCTION_ALLOWLIST_KEY}`: (none — the arming "
                f"plan declares no `{INSTRUCTION_ALLOWLIST_KEY}` key, so "
                f"EVERY instruction-file edit is blocked)"
            )
        else:
            rendered = ", ".join(sorted(str(p) for p in allowed))
            declared_note = (
                f"Declared `{INSTRUCTION_ALLOWLIST_KEY}`: {rendered}"
            )

        return (
            f"BLOCKED: behavioral instruction-file edit not authorized by the "
            f"active plan.\n\n"
            f"File:        {file_path}\n"
            f"Arming plan: {active}{_plan_staleness_note(active)}\n"
            f"{declared_note}\n\n"
            f"This is a process-global hook: dispatching the edit through the "
            f"Agent tool fires this same guard inside the sub-agent, so that "
            f"is NOT a way around it. Real paths to proceed:\n"
            f"  1. PREFERRED — declare this file in the arming plan's "
            f"frontmatter as a comma-separated, repo-root-relative list:\n"
            f"         {INSTRUCTION_ALLOWLIST_KEY}: agents/ct-qa-reviewer.md, "
            f"hooks/write-guard.py\n"
            f"     Declare it only if the REVIEWED plan actually covers this "
            f"edit. The declaration is inspectable process state, NOT an "
            f"audit trail — `docs/plans/` is gitignored, so the declaration "
            f"leaves no durable record.\n"
            f"     Only files inside THIS repo can be declared. If the file "
            f"belongs to another project, that is not a limitation to work "
            f"around: cross-repo instruction edits are forbidden outright "
            f"(`CLAUDE.md`, session-directory discipline). Write a handoff "
            f"this turn, then restart the session rooted in the owning "
            f"repo.\n"
            f"  2. Let the pipeline finish — when the arming plan reaches "
            f"`status: complete` this gate disarms automatically.\n"
            f"  3. If the plan is stale/abandoned, set the arming plan's "
            f"frontmatter to `status: complete` (or remove "
            f"`status: in-progress`).\n"
            f"  4. EMERGENCY ONLY — set {INSTRUCTION_EDIT_OVERRIDE_ENV}=1. "
            f"This disarms the gate for the WHOLE session and is the recovery "
            f"path for a wedged fail-closed state, not the routine way to "
            f"edit an instruction file."
        )

    # Non-instruction source code: allow (orchestrator judges ≤20-line threshold)
    return None


# ---------------------------------------------------------------------------
# Migration guard constants
# ---------------------------------------------------------------------------
MIGRATION_DIR_NAMES = {"migrations", "versions", "migrate"}

MIGRATION_PATH_PATTERNS = [
    ("migrations",),
    ("alembic", "versions"),
    ("db", "migrate"),
    ("prisma", "migrations"),
]

MIGRATION_FILE_PATTERN = re.compile(r'^\d+[_\-]')


def is_migration_file(filepath: str) -> bool:
    """Check if a file path points to a migration file using structural path matching."""
    path = Path(filepath)
    parts = path.parts
    for pattern in MIGRATION_PATH_PATTERNS:
        pattern_len = len(pattern)
        for i in range(len(parts) - pattern_len):
            if parts[i:i + pattern_len] == pattern:
                return True
    if MIGRATION_FILE_PATTERN.match(path.name):
        for part in parts[:-1]:
            if part.lower() in MIGRATION_DIR_NAMES:
                return True
    return False


def _has_commit_history(filepath: str) -> bool:
    """Return True iff the file has at least one commit in git history.

    TRK-091: the migration gate must key on COMMIT HISTORY, not tracked
    state. `git ls-files --error-unmatch` returns 0 for a STAGED-but-never-
    committed file, so a freshly `git add`ed new migration was falsely
    treated as deployed. A migration is "deployed" only once it has been
    committed at least once — a staged/untracked file is still in the
    create-and-audit cycle and must stay editable.

    Uses `git log -1 --format=%H -- <name>` (cwd = the file's parent), with
    stdout captured DIRECTLY — never piped to grep, which can yield a false
    negative when the passing answer is "no output" (memory: git-piped-to-
    grep). Interpretation:
      - exit 0 + empty stdout  -> no commits touch it -> not deployed -> False
      - exit 0 + non-empty     -> has commit history  -> deployed     -> True
      - non-zero / git absent / timeout / OSError -> conservative True (block)
        (covers an unborn repo, a path outside any repo, and a missing git).
    """
    path = Path(filepath)
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%H", "--", path.name],
            cwd=path.parent,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return True
    if result.returncode != 0:
        return True
    return bool(result.stdout.strip())


def check_migration(tool_name: str, file_path: str) -> str | None:
    """Check migration guard. Returns block reason or None."""
    # Test files are never deployed migrations, even when they live under a
    # tests/.../migrations/ directory (e.g. migration-NN-*.test.ts). Exempt
    # them so the migration-immutability guard doesn't block legitimate test
    # edits. Real migrations (incl. Prisma's migration.sql) are not test files.
    if is_test_file(file_path):
        return None

    if tool_name == "Write" and not Path(file_path).exists():
        return None  # New file creation is allowed

    if not is_migration_file(file_path):
        return None

    # A migration with no commit history is not yet deployed — allow edits
    # during the create-and-audit cycle, before the first commit. A staged
    # (git add-ed) but never-committed migration counts as not-yet-deployed
    # (TRK-091: tracked-state via `git ls-files` wrongly blocked it).
    if not _has_commit_history(file_path):
        return None

    # Sanctioned escape hatch: operator has explicitly acknowledged this edit.
    if _migration_edit_overridden():
        return None

    path = Path(file_path)
    return (
        f"BLOCKED: editing deployed migration file '{path.name}'.\n\n"
        f"Deployed migrations are immutable, comments included. Create a new migration instead.\n"
        f"See rules-on-demand/migration-files.md for migration file rules.\n\n"
        f"Golden Principle #9: Ask Before High-Impact Changes.\n"
        f"Modifying a deployed migration can cause:\n"
        f"  - Schema drift between environments\n"
        f"  - Failed rollbacks\n"
        f"  - Data loss\n\n"
        f"If this migration edit is explicitly user-approved (e.g. adding idempotency "
        f"guards, not a schema change), set {MIGRATION_EDIT_OVERRIDE_ENV}=1 for the "
        f"approved edit."
    )


# ---------------------------------------------------------------------------
# No-mocks guard constants
# ---------------------------------------------------------------------------
MOCK_PATTERNS = [
    # Python
    (r'\bfrom\s+unittest\.mock\s+import\b', 'unittest.mock import'),
    (r'\bfrom\s+unittest\s+import\s+mock\b', 'unittest mock import'),
    (r'\bimport\s+unittest\.mock\b', 'unittest.mock import'),
    (r'\bmock\.patch\b', 'mock.patch'),
    (r'\b@patch\b', '@patch decorator'),
    (r'\bMagicMock\b', 'MagicMock'),
    (r'\bAsyncMock\b', 'AsyncMock'),
    (r'\bPropertyMock\b', 'PropertyMock'),
    (r'\bmonkeypatch\b', 'monkeypatch'),
    (r'\bcreate_autospec\b', 'create_autospec'),
    # TypeScript/JavaScript
    (r'\bjest\.mock\b', 'jest.mock'),
    (r'\bjest\.spyOn\b', 'jest.spyOn'),
    (r'\bvi\.mock\b', 'vi.mock (vitest)'),
    (r'\bvi\.spyOn\b', 'vi.spyOn (vitest)'),
    (r'\bsinon\.\w+\b', 'sinon'),
    # Rust
    (r'\b#\[mockall::automock\]', 'mockall automock'),
    (r'\bmock!\s*\{', 'mock! macro'),
]

TEST_FILE_PATTERNS = [
    r'test[s]?[/_]',
    r'_test\.',
    r'\.test\.',
    r'\.spec\.',
    r'test_\w+\.',
]

ALLOWLIST_MARKER = 'mock-ok:'


def is_test_file(path: str) -> bool:
    """Check if a file path is a test file."""
    return any(re.search(p, path) for p in TEST_FILE_PATTERNS)


def check_content_for_mocks(content: str) -> list[dict]:
    """Return list of mock violations found in content."""
    violations = []
    lines = content.split('\n')
    for i, line in enumerate(lines):
        if ALLOWLIST_MARKER in line:
            continue
        if i > 0 and ALLOWLIST_MARKER in lines[i - 1]:
            continue
        for pattern, name in MOCK_PATTERNS:
            if re.search(pattern, line):
                violations.append({
                    'line': i + 1,
                    'pattern': name,
                    'text': line.strip()[:80],
                })
                break
    return violations


def check_no_mocks(tool_name: str, tool_input: dict) -> str | None:
    """Check no-mocks guard. Returns block reason or None."""
    file_path = tool_input.get('file_path', '')
    if not file_path or not is_test_file(file_path):
        return None

    if tool_name == 'Write':
        content = tool_input.get('content', '')
    else:
        content = tool_input.get('new_string', '')

    if not content:
        return None

    violations = check_content_for_mocks(content)
    if not violations:
        return None

    msg = "BLOCKED: Mock usage detected in test file.\n\n"
    msg += "Golden Principle #1: Real Over Mocks.\n"
    msg += "This codebase requires REAL implementations, not mocks.\n\n"
    msg += "Violations found:\n"
    for v in violations:
        msg += f"  Line {v['line']}: {v['pattern']} → {v['text']}\n"
    msg += "\n"
    msg += "REMEDIATION — replace mocks with real implementations:\n"
    msg += "  - Database:     Use SQLite temp DB or Docker test container\n"
    msg += "  - HTTP client:  Use httpx.AsyncClient(app=app) or real test server\n"
    msg += "  - File system:  Use tempfile.mkdtemp() or tmp_path fixture\n"
    msg += "  - Redis:        Use Docker test container or fakeredis\n"
    msg += "  - External API: ONLY mock if no sandbox/test mode exists\n"
    msg += "                  In that case, add '# mock-ok: <reason>' on the line\n"
    msg += "\n"
    msg += "If mocking is truly unavoidable (paid API, no sandbox), add:\n"
    msg += "  # mock-ok: <specific reason why real impl is impossible>\n"
    return msg


# ---------------------------------------------------------------------------
# Identity framing check constants
# ---------------------------------------------------------------------------
IDENTITY_FILE_PATTERNS = [
    r"\.claude/agents/.*\.md$",
    r"\.claude/skills/.*/SKILL\.md$",
    r"agents/.*\.md$",
    r"skills/.*/SKILL\.md$",
]

IDENTITY_MARKERS = [
    r"^you are ",
    r"^your role",
    r"^as the ",
    r"^you serve as",
]


def is_identity_file(file_path: str) -> bool:
    """Check if the file path matches known identity instruction file patterns."""
    for pattern in IDENTITY_FILE_PATTERNS:
        if re.search(pattern, file_path):
            return True
    return False


def has_identity_framing(content: str) -> bool:
    """Check if content starts with identity framing (after frontmatter/headers)."""
    if not content:
        return False

    lines = content.split("\n")
    in_frontmatter = False
    content_started = False

    for line in lines:
        stripped = line.strip()
        if stripped == "---":
            in_frontmatter = not in_frontmatter
            continue
        if in_frontmatter:
            continue
        if not stripped:
            continue
        if stripped.startswith("#"):
            content_started = True
            continue
        if content_started or not stripped.startswith("#"):
            for marker in IDENTITY_MARKERS:
                if re.match(marker, stripped, re.IGNORECASE):
                    return True
            return False

    return False


def check_identity_framing(tool_name: str, tool_input: dict) -> str | None:
    """Check identity framing on a Write. Returns the reminder text or None.

    Write only: it carries the whole file. An Edit carries just `new_string`,
    which cannot say how the file opens, so nearly every partial edit of an
    agent file would read as "lacks framing".
    """
    if tool_name != "Write":
        return None

    file_path = tool_input.get("file_path", "")

    if not file_path or not is_identity_file(file_path):
        return None

    content = tool_input.get("content", "")

    if not content:
        return None

    if not has_identity_framing(content):
        return (
            f"Identity framing missing in {file_path}.\n"
            f"Agent/skill instruction files should start with identity framing: "
            f"'You are the [role]' — this sets behavioral defaults stronger than prohibitions.\n"
            f"See skill-files.md rule for guidance."
        )
    return None


# ---------------------------------------------------------------------------
# SKILL.md line cap constants
# ---------------------------------------------------------------------------
SKILL_MD_MAX_LINES = 500
SKILL_MD_PATTERN = re.compile(r"\.claude/skills/.*/SKILL\.md(\.tmpl)?$")


def _line_count_after_edit(current: str, tool_input: dict) -> int:
    """Return how many lines `current` has after an Edit.

    An Edit that cannot be applied here is estimated instead of ignored, so
    that it does not get past the cap: the Edit tool may accept a near match.
    """
    old_string = tool_input.get("old_string", "")
    new_string = tool_input.get("new_string", "")
    current_lines = len(current.splitlines())
    text = _text_after_edit(current, tool_input)
    if text is None:
        # A string is missing, so nothing can be taken out.
        added = new_string if isinstance(new_string, str) else ""
        return current_lines + len(added.splitlines())
    if old_string and old_string not in current:
        return current_lines - old_string.count("\n") + new_string.count("\n")
    return len(text.splitlines())


def check_skill_line_cap(tool_name: str, tool_input: dict) -> str | None:
    """Block writes to SKILL.md or SKILL.md.tmpl files that exceed the line cap.

    Gstack skills use a template system: SKILL.md.tmpl is the source of truth,
    SKILL.md is generated with ~570 lines of expanded preamble boilerplate.
    When a .tmpl exists, enforce the cap on the .tmpl only — the generated
    SKILL.md is exempt (its size is driven by preamble expansion, not skill content).

    Counts the lines of the text the file will hold afterwards, in the same way
    for a Write and an Edit. A final newline ends the last line; it does not
    add one.
    """
    file_path = tool_input.get("file_path", "")
    if not file_path or not SKILL_MD_PATTERN.search(file_path):
        return None

    # If editing SKILL.md (not .tmpl) and a .tmpl exists, skip — generated file is exempt
    if file_path.endswith("SKILL.md") and not file_path.endswith(".tmpl"):
        tmpl_path = file_path + ".tmpl"
        if Path(tmpl_path).exists():
            return None  # Gstack-generated file — enforce on .tmpl instead

    if tool_name == "Write":
        content = tool_input.get("content", "")
        line_count = len(content.splitlines()) if content else 0
    else:
        try:
            current = Path(file_path).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            current = ""  # an Edit with an empty old_string creates the file
        except OSError:
            return None
        line_count = _line_count_after_edit(current, tool_input)

    if line_count > SKILL_MD_MAX_LINES:
        file_label = "SKILL.md.tmpl" if file_path.endswith(".tmpl") else "SKILL.md"
        return (
            f"BLOCKED: {file_label} would be {line_count} lines (limit: {SKILL_MD_MAX_LINES}).\n"
            f"A long file costs context whenever it is loaded and is read less well; "
            f"{SKILL_MD_MAX_LINES} lines is the documented guidance.\n"
            f"Move detail that is needed only sometimes to its own file, in phases/ or "
            f"steps/ for example, and name that file at the step that needs it."
        )
    return None


# ---------------------------------------------------------------------------
# PAUL phase gate
# ---------------------------------------------------------------------------
PHASE_SKIP_OVERRIDE_ENV = "WRITE_GUARD_ALLOW_PHASE_SKIP"

# Regex matching a PLAN artifact basename like "03-01-PLAN.md"
_PLAN_BASENAME_RE = re.compile(r"^\d+-\d+-PLAN\.md$")


def _phase_gate_log_path() -> Path:
    """Phase-gate override log path. Resolved from HOME per call so tests can redirect it."""
    return Path.home() / ".claude" / "security" / "phase-gate-overrides.log"


def _phase_skip_overridden() -> bool:
    """True if the operator has explicitly acknowledged a PAUL phase-gate skip."""
    value = os.environ.get(PHASE_SKIP_OVERRIDE_ENV, "")
    return value.strip().lower() in ("1", "true", "yes", "on")


def _log_phase_gate_override(file_path: str, missing_upstream: str) -> None:
    """Best-effort: append one override log line.  Never raises."""
    try:
        import datetime
        log_path = _phase_gate_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with log_path.open("a") as fh:
            fh.write(f"{ts}\t{file_path}\t{missing_upstream}\n")
    except Exception:  # noqa: BLE001 — best-effort logging, never raise
        pass


def _is_paul_phase_artifact(path: Path) -> tuple[Path, str] | None:
    """Return (phase_dir, basename) if path is inside .paul/phases/<dir>/, else None.

    Detection uses Path.parts segment matching, never substring comparison.
    The structure must be: .../.paul/phases/<phase-dir>/<file>
    The phase_dir returned is the direct parent of <file>.
    """
    parts = path.parts
    # Need at least: ... / .paul / phases / <phase-dir> / <file>
    # so len(parts) >= 4 and we find .paul then phases in the right positions
    for i, part in enumerate(parts):
        if part == ".paul":
            # Next must be "phases", then a phase sub-dir, then a file
            if i + 3 < len(parts) and parts[i + 1] == "phases":
                # parts[i+2] is the phase dir name, parts[i+3] is the filename
                # The file must be a DIRECT child of the phase dir (no deeper)
                if i + 3 == len(parts) - 1:
                    phase_dir = Path(*parts[:i + 3])
                    return phase_dir, parts[i + 3]
    return None


def check_paul_phase_gate(file_path: str) -> str | None:
    """Check PAUL phase pre-planning staircase.  Returns block reason or None.

    Enforces artifact ordering within a single .paul/phases/<dir>/ phase:
      ASSUMPTIONS → DISCOVERY → GROUND → PLAN files

    Fail-open: any IO/stat/parse error returns None (never raises).
    This is critical — write-guard's top-level handler blocks-CLOSED on
    uncaught exceptions, so a raise here would wedge ALL Edit/Write.
    """
    try:
        path = Path(file_path)
        match = _is_paul_phase_artifact(path)
        if match is None:
            return None

        phase_dir, basename = match
        override = _phase_skip_overridden()

        def _block(reason: str, missing_upstream: str) -> str | None:
            if override:
                _log_phase_gate_override(file_path, missing_upstream)
                return None
            return reason

        # ASSUMPTIONS — top of chain, always allowed
        if basename == "ASSUMPTIONS.md":
            return None

        # DISCOVERY — requires ASSUMPTIONS
        if basename == "DISCOVERY.md":
            if not (phase_dir / "ASSUMPTIONS.md").exists():
                return _block(
                    f"BLOCKED: PAUL phase '{phase_dir.name}' isn't assumed — "
                    f"ASSUMPTIONS.md is missing.\n"
                    f"Run /paul:assumptions first; discovery requires a current assumptions artifact.\n"
                    f"Deliberate fast-lane skip (Trivial/Small): set {PHASE_SKIP_OVERRIDE_ENV}=1.",
                    "ASSUMPTIONS.md",
                )
            return None

        # GROUND — requires DISCOVERY
        if basename == "GROUND.md":
            if not (phase_dir / "DISCOVERY.md").exists():
                return _block(
                    f"BLOCKED: PAUL phase '{phase_dir.name}' isn't discovered — "
                    f"DISCOVERY.md is missing.\n"
                    f"Run /paul:discover first; grounding requires a current discovery artifact.\n"
                    f"Deliberate fast-lane skip (Trivial/Small): set {PHASE_SKIP_OVERRIDE_ENV}=1.",
                    "DISCOVERY.md",
                )
            return None

        # PLAN files (e.g. 03-01-PLAN.md) — requires GROUND present and DISCOVERY present and fresh
        if _PLAN_BASENAME_RE.match(basename):
            ground = phase_dir / "GROUND.md"
            if not ground.exists():
                return _block(
                    f"BLOCKED: PAUL phase '{phase_dir.name}' isn't grounded — "
                    f"GROUND.md is missing.\n"
                    f"Run /paul:ground first; a plan requires a current ground artifact.\n"
                    f"Deliberate fast-lane skip (Trivial/Small): set {PHASE_SKIP_OVERRIDE_ENV}=1.",
                    "GROUND.md",
                )
            # DISCOVERY must also exist to confirm the full ASSUMPTIONS→DISCOVERY→GROUND→PLAN chain.
            # GROUND may have been written via the WRITE_GUARD_ALLOW_PHASE_SKIP override while
            # DISCOVERY was absent; a PLAN write must not be allowed in that case.
            discovery = phase_dir / "DISCOVERY.md"
            if not discovery.exists():
                return _block(
                    f"BLOCKED: PAUL phase '{phase_dir.name}' is missing DISCOVERY.md — "
                    f"the full ASSUMPTIONS→DISCOVERY→GROUND→PLAN chain is required.\n"
                    f"Run /paul:discover first; a plan requires a current discovery artifact.\n"
                    f"Deliberate fast-lane skip (Trivial/Small): set {PHASE_SKIP_OVERRIDE_ENV}=1.",
                    "DISCOVERY.md",
                )
            # Freshness check: GROUND must be at least as recent as DISCOVERY
            ground_mtime = ground.stat().st_mtime
            discovery_mtime = discovery.stat().st_mtime
            if ground_mtime < discovery_mtime:
                return _block(
                    f"BLOCKED: PAUL phase '{phase_dir.name}' has a stale GROUND.md — "
                    f"GROUND.md is older than DISCOVERY.md.\n"
                    f"Run /paul:ground first; a plan requires a current ground artifact.\n"
                    f"Deliberate fast-lane skip (Trivial/Small): set {PHASE_SKIP_OVERRIDE_ENV}=1.",
                    "GROUND.md (stale — older than DISCOVERY.md)",
                )
            return None

        # Any other basename in a .paul/phases/<dir>/ dir — not gated
        return None

    except Exception:  # noqa: BLE001 — fail-open: NEVER raise from inside this check
        return None


# ---------------------------------------------------------------------------
# Path safety check constants (Case study #35)
# ---------------------------------------------------------------------------
PATH_SAFETY_PATTERNS = [
    (re.compile(r'(?:str\(|f["\'])\s*\w*path\w*.*\bin\b', re.I), 'string "in" check on path variable'),
    (re.compile(r'\w*path\w*\.startswith\s*\(', re.I), '.startswith() on path string'),
    (re.compile(r'["\'][^"\']*[/\\][^"\']*["\']\s+in\s+\w*path', re.I), 'string literal path in check'),
]

PATH_SAFE_PATTERNS = [
    re.compile(r'\.is_relative_to\('),
    re.compile(r'\.parts\b'),
    re.compile(r'Path\('),
]


# Partial enforcement of Codex learning C17 (alias "Case study #35") — usage-site proxy only;
# structural segment-alignment stays in Codex review.
# Responsibility: C17 — flags USAGE-SITE string ops on paths (substring-collision risk);
# structural segment-alignment is NOT verified here (owned by Codex review).
def check_path_safety(tool_name: str, tool_input: dict) -> str | None:
    """Advisory: warn when Python code uses string operations on paths instead of Path API.

    Case study #35: string operations on paths are bypassable via substring collisions.
    """
    file_path = tool_input.get("file_path", "")
    if not file_path or not file_path.endswith(".py"):
        return None

    if tool_name == "Write":
        content = tool_input.get("content", "")
    else:
        content = tool_input.get("new_string", "")

    if not content:
        return None

    violations = []
    for pattern, name in PATH_SAFETY_PATTERNS:
        if pattern.search(content):
            # Check if the same content also uses safe Path APIs (allow if so)
            if any(safe.search(content) for safe in PATH_SAFE_PATTERNS):
                continue
            violations.append(name)

    if not violations:
        return None

    return (
        f"Path safety advisory: {', '.join(violations)}.\n"
        f"Case study #35: string operations on paths are bypassable via substring collisions, "
        f"'../' and overlapping prefixes.\n"
        f"Use Path.is_relative_to(), Path.parts, or Path() for structural path matching."
    )


# ---------------------------------------------------------------------------
# Main dispatch
# ---------------------------------------------------------------------------
def main():
    event = _event.parse_event()
    if not event:
        return

    tool_name = _event.get_tool_name(event)
    if tool_name not in ("Edit", "Write"):
        return  # Silent return for non-Edit/Write tools

    tool_input = _event.get_tool_input(event)
    file_path = tool_input.get("file_path", "")
    if not file_path:
        return

    # 1. Phase 5 edit guard (blocking)
    reason = check_phase5(file_path, tool_name=tool_name, tool_input=tool_input)
    if reason:
        _output.block(reason)
        return

    # 1b. PAUL phase gate (blocking)
    reason = check_paul_phase_gate(file_path)
    if reason:
        _output.block(reason)
        return

    # 2. Migration guard (blocking)
    reason = check_migration(tool_name, file_path)
    if reason:
        _output.block(reason)
        return

    # 3. No-mocks guard (blocking)
    reason = check_no_mocks(tool_name, tool_input)
    if reason:
        _output.block(reason)
        return

    # 4. SKILL.md line cap (blocking)
    reason = check_skill_line_cap(tool_name, tool_input)
    if reason:
        _output.block(reason)
        return

    # 5-7. Advisory checks — aggregated into a SINGLE emission to avoid
    # corrupt PreToolUse output when multiple advisories co-fire.
    #
    # Block-mode graduated results: emit ONE block and return immediately.
    # Advisory-mode results: collect all reasons (identity, path-safety, and
    # graduated checks) then emit exactly ONE context object with joined
    # reasons. Context makes no permission decision and reaches the model; the
    # legacy {"decision":"allow","reason":...} shape never did.
    graduated_results = _graduated_checks.dispatch(tool_name, tool_input)

    block_reasons = [r.reason for r in graduated_results if r.mode == "block"]
    if block_reasons:
        _output.block("\n\n".join(block_reasons))
        return

    advisory_reasons = []
    reason = check_identity_framing(tool_name, tool_input)
    if reason:
        advisory_reasons.append(reason)
    reason = check_path_safety(tool_name, tool_input)
    if reason:
        advisory_reasons.append(reason)
    advisory_reasons.extend(r.reason for r in graduated_results if r.mode == "advisory")

    if advisory_reasons:
        _output.context("PreToolUse", "\n\n".join(advisory_reasons))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        try:
            from _lib import output as _fallback_output
            _fallback_output.block(
                f"HOOK CRASH — write-guard failed with: {exc}\n\n"
                f"Blocking to maintain safety. Report this error to the user.\n"
                f"Traceback:\n{traceback.format_exc()}"
            )
        except Exception:
            # Last resort: raw JSON to stdout if even _lib is broken
            import json
            print(json.dumps({
                "decision": "block",
                "reason": f"HOOK CRASH (fallback) — write-guard: {exc}"
            }))
