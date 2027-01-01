# Wiki Article

> Loaded from `phases/completion.md`, at its records step, when the conditions there call for an article. Go back there when it is written.

An article on what this project taught, for the wiki in the vault. That it is written is already decided, by the tier and the completion summary. So do not ask the user, and do not weigh up whether the project is worth an article.

## 1. Choose the topic

Read `~/Documents/obsidian-vault/AI/wiki/_master-index.md`. It has the current list of topics, such as `ai-agents`, `ai-coding-tools`, `ai-data-tools`, `rag` and `security`. Take the one that fits best and print one line. The user can move the article later.

```
Wiki article filed under: {topic}
```

If none fits, name a new topic after the feature's domain:

1. Create its directory with `mkdir -p`.
2. Create `_index.md` in it with the Write tool:

   ```markdown
   # {Topic Name}

   > Part of [[_master-index]]

   {One-sentence description}

   ## Articles

   | Article | Description |
   |---------|-------------|
   ```

3. Add a row to the `## Topics` table in `_master-index.md`:
   `| [[{topic-slug}/_index|{Topic Name}]] | {description} |`

## 2. Write the article

The content comes from the completion summary and the decisions the user named for the decision log. Do not analyse the codebase again. Leave out a section that has nothing in it.

Write it to `~/Documents/obsidian-vault/AI/wiki/{topic}/{slug}.md` with the Write tool:

```markdown
# {Feature Name}

> Part of [[{topic}/_index|{Topic Name}]]

{1-paragraph summary from completion summary}

## Key Takeaways

- {From completion summary recurring patterns or user-provided decisions}

## Patterns

- **{Pattern}**: {description, when to reuse}

## Retrospective

- What went well: {from completion summary}
- What to improve: {from deferred/unresolved items}

## Related

- [[{other wiki articles in same topic, if any}]]
```

## 3. Add it to the topic's index

Read the topic's `_index.md` and add a row to its `## Articles` table:
`| [[{topic}/{slug}|{Feature Name}]] | {one-line description} |`
