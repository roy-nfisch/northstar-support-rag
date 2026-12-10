# Agent working conventions

## Branch names

Use this format for new branches:

```text
<type>/<JIRA-TICKET>-<short-description>
```

- Allowed types: `feature`, `debug`, `fix`, `bug`.
- Keep the Jira ticket key, including its uppercase project key.
- Use a short, lowercase, hyphen-separated description.
- Do not use the `codex/` prefix.
- If no relevant Jira ticket exists, create one before creating the branch.
  Check existing tickets first to avoid duplicates.
- Apply this convention to new branches; do not rename existing branches unless
  Roy asks.

Examples:

```text
feature/NFISCH-50-openshell-bootstrap
debug/NFISCH-52-model-download-denial
fix/NFISCH-52-model-download-policy
bug/NFISCH-44-random-question-error
```

These names illustrate the convention; they do not create or start the tickets.
