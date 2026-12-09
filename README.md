# Northstar Support RAG

A local-first support assistant built as part of the neuefische AI bootcamp.
It will answer from the supplied knowledge base, cite its evidence, and decline
to answer when the evidence is missing or does not apply.

**Status: planning.** No application, API, UI or evaluation results have been
implemented yet. The supplied reference solution has been removed so we can
build our own implementation.

## The plan

Start with a deterministic, no-key baseline. Build an API and a small web UI
around the same pipeline, then compare the baseline with one OpenAI model.
Use OpenShell as the default development environment.

The UI will show answers, citations, retrieved evidence and response times.
It will also expose the index summary, evaluation cases and saved results so
reviewers can inspect the decisions, not just read an aggregate score.

- [Plan, tasks and PR boundaries in Jira](https://testbrew.atlassian.net/browse/NFISCH-37)
- [Proposed architecture and decisions](docs/adr/001-rag-pipeline.md)
- [Assignment requirements](project-description.md)

## Repository map

```text
.
├── data/
│   ├── knowledge_base/        # 10 supplied Markdown sources
│   └── evaluation/            # 6 calibration and 16 final cases, unchanged
├── docs/adr/                 # Proposed architecture before implementation
├── project-description.md    # Course brief and submission checklist
├── .env.example              # OpenAI placeholders only; never real secrets
└── pyproject.toml, uv.lock    # Supplied environment; simplify in the setup task
```

The proposed source, test, configuration and report layout is in the ADR.
There are no runnable project commands yet. The checked-in dependencies still
come from the course template; dependency cleanup and lockfile verification
belong to the first implementation PR.

## Evaluation approach

Keep expected answers and source IDs outside application code in the supplied
JSON fixtures. Calibrate retrieval and abstention on `calibration.json`, freeze
the configuration, then evaluate every case in `questions.json`.

The final reviewed report will be committed at `reports/evaluation_report.md`
and linked here. Live-model results will be reported separately. Valid citations
alone do not prove an answer is faithful, and these small teaching sets do not
establish production reliability.

## Credentials

Keep real keys out of Git, logs, prompts and browser code. For ordinary local
execution, use an ignored `.env`; in OpenShell, use its configured credential
handling rather than copying the real key into the workload. The exact
OpenShell template and approved access must be reviewed before use.
