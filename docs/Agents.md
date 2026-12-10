# Agent working conventions

## Documentation and tests

- Write simple, human-readable documentation with short, direct explanations.
- Avoid semicolons in prose. Use a full stop, comma or separate sentence.
- Explain placeholders and show how to obtain real values. Clearly label examples.
- State which machine runs each command. Use `vim` in editing examples.
- Use “host machine” for generic setup commands. Keep “Mac” for our specific
  VS Code, Tart and SSH-relay setup. State shell and platform prerequisites.
- Classify pytest tests with registered `unit`, `integration` or `docker` markers.
  Mocked unit tests are not evidence that a real service works.
- Organize tests by subject, not test level: `tests/<subject>/test_<behaviour>.py`.
  For example, bootstrap tests belong in `tests/bootstrap/test_bootstrap.py`.
  Keep unit, integration and Docker tests with their subject and use markers to
  select the test level. Do not create top-level test-level folders.
- Keep bootstrap-only helper scripts under `scripts/bootstrap/` and their tests
  under `tests/bootstrap/`. Keep unit/integration markers explicit on tests or classes.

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
- Apply this convention to new branches — do not rename existing branches unless
  Roy asks.

Examples:

```text
feature/NFISCH-50-openshell-bootstrap
debug/NFISCH-52-model-download-denial
fix/NFISCH-52-model-download-policy
bug/NFISCH-44-random-question-error
```

These names illustrate the convention — they do not create or start the tickets.
