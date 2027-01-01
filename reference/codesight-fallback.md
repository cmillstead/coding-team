<!-- Loading is determined by DIRECTORY, not frontmatter. Frontmatter is inert:
     anything under ~/.claude/rules/ auto-loads into every session and every
     subagent. This file lives in reference/ (deployed to ~/.claude/reference/),
     so it loads only when a prompt names it with an explicit `Read` line. -->

# codesight MCP Fallback

For every coding-team agent that uses `mcp__codesight__query`.

If a call fails with a connection error, a timeout or an API error, retry it
once. If it fails again, treat the tool as unavailable for the rest of the
session: the server is down, and another query does not bring it back.

From then on, use Grep and Read for the same lookups: symbols, callers, call
chains, dependencies. The check you were making still has to be made; only the
tool changes.

This is the rule for all MCP tools, `~/.claude/reference/mcp-resilience.md`,
applied to codesight.
