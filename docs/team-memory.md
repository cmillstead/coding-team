# Team Memory

> Auto-maintained by coding-team. Reviewed by human.
> Max 10 entries per section. When full, oldest entries rotate to docs/team-memory-archive.md.

## Codebase Facts
- The full suite is quickest in 6 parallel parts: the parts and their expected counts are in `docs/handoff/2027-01-01-one-check-pipeline-mid-build.md` (discovered 2027-01-01)
- An agent with a `tools:` list cannot reach Skill or Agent, and `omitClaudeMd: true` in agent frontmatter works: tested live, see `docs/reports/2027-01-01-one-check-live-checks.md` (discovered 2027-01-01)
- There is no `TeamCreate` tool and `team_name` is ignored: tested live, same report (discovered 2027-01-01)

## Known Landmines
- Hooks, agents and skills under `~/.claude` are symlinks into this repo: a saved edit is live at once, on any branch. Run `scripts/probe-live-hooks.sh` after each hook edit (discovered 2026-12-31)
- `hooks/write-guard.py` sees Edit and Write only: a file changed through Bash passes it unseen. Every implementer brief says to use Edit or Write (discovered 2027-01-01)
- Headless practice runs write to the real tracker unless the brief forbids it (discovered 2027-01-01)

## Project Patterns
- State an instruction once and point to it: most defects in the instruction files were two files that disagreed (discovered 2027-01-01)
- A gate's "done" names the commit it was done for and is checked against HEAD: a bare tick let later code through at the push and the merge (discovered 2027-01-01)
