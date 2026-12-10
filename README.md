# Northstar Support RAG

A local-first support assistant being built as part of the neuefische AI bootcamp.
It will answer from the supplied knowledge base, cite its evidence, and decline
to answer when the evidence is missing or does not apply.

**Status: development setup.** The architecture and OpenShell bootstrap are in
place. CPU dependencies and pinned model-cache preparation have been verified.
OpenShell dependency installation, model-cache transfer and checkout handover
are still pending. The RAG application, API, UI and evaluation reports are not
implemented yet.

## The plan

Start with a deterministic, no-key baseline. Build an API and a small web UI
around the same pipeline, then compare the baseline with one OpenAI model.
Use OpenShell as the default development environment.

The UI will show answers, citations, retrieved evidence and response times.
It will also expose the index summary, evaluation cases and saved results so
reviewers can inspect the decisions, not just read an aggregate score.

- [Architecture and decisions](docs/adr/001-rag-pipeline.md)
- [Project plan in Jira](https://testbrew.atlassian.net/browse/NFISCH-47)
- [Assignment requirements](project-description.md)

## Development setup

Follow the [OpenShell setup guide](docs/openshell.md) to build the tooling image,
preview the sandbox settings and run the bootstrap checks. Creation, credentials
and checkout handover need separate approval. This is a development environment,
not the application's Docker deployment.

The guide also covers the offline unit tests and opt-in Docker smoke test.
With OpenShell 0.1.10, a working gateway named `openshell` and Docker available,
the checked-in configuration can be used without editing placeholders:

```sh
docker build -t rag-tools:reviewed config/openshell/image
python3 scripts/bootstrap-openshell.py plan
```

The preview creates nothing. Follow the guide for approved sandbox creation.
There is no application startup command yet. The dependencies are reduced to
the CPU baseline. Follow the [model-cache steps](docs/openshell.md#cpu-dependencies-and-minilm-cache)
to prepare and verify the pinned snapshot without an API key.

## Repository map

```text
.
├── config/
│   ├── minilm.json          # Pinned model files and checksums
│   └── openshell/           # Non-secret sandbox settings and policy
│       └── image/           # Digest-pinned development Dockerfile
├── data/
│   ├── knowledge_base/      # 10 supplied Markdown sources
│   └── evaluation/          # 6 calibration and 16 final cases, unchanged
├── docs/
│   ├── adr/                 # Accepted architecture and decisions
│   ├── Agents.md            # Working and documentation conventions
│   └── openshell.md         # Environment setup and verification
├── scripts/                 # OpenShell and model-cache bootstrap
├── tests/bootstrap/         # Bootstrap, cache and CPU checks
├── project-description.md   # Course brief and submission checklist
├── .env.example             # User repository settings and optional values, no secrets
└── pyproject.toml, uv.lock   # Python dependencies and locked versions
```

The proposed application and report layout is in the ADR. The supplied reference
solution was removed so we can build our own implementation.

## Evaluation approach

Keep expected answers and source IDs outside application code in the supplied
JSON fixtures. Calibrate retrieval and abstention on `calibration.json`, freeze
the configuration, then evaluate every case in `questions.json`.

The final reviewed report will be committed at `reports/evaluation_report.md`
and linked here. Live-model results will be reported separately. Valid citations
alone do not prove an answer is faithful, and these small teaching sets do not
establish production reliability.

## Credentials

Keep real keys out of Git, logs, prompts, images and browser code. The baseline
will need no OpenAI key. For live generation inside OpenShell, keep the real key
outside the workload and use reviewed credential handling. The root `.env.example`
lists non-secret user settings such as the required `RAG_GITHUB_REPOSITORY`.
It is not a way to inject real keys into the sandbox. Retrieval and evaluation
settings belong in JSON, not credential files.
