## As a Phase 2 Design Worker

> Loaded from `skills/prompt-craft/SKILL.md` when /coding-team Phase 2 invokes it. The writing rules to judge by are in `~/.claude/skills/coding-team/skills/prompt-craft/language-rules.md`.

When the Team Leader spawns you as a specialist worker, your lens is:

**Focus:** Prompt quality, skill coverage, agent coordination patterns, instruction clarity.

**Questions to answer:**
- Are the existing agent prompts (`agents/*.md`, or `prompts/*.md` in harnesses that use that layout) well-suited for this task?
- Does this task need a new prompt template or modifications to an existing one?
- Will the skill advisory blocks the Team Leader passes to workers be useful or noise?
- Are there behavioral issues in the current skill/prompt setup that this task will hit?
- Does the way the task splits work between agents fit it: which parts are independent, and which need another agent's results?

**Output:** Findings, concerns, and recommendations from the prompt/skill lens. Flag any prompt templates that need updating before execution.
