# Northstar Support RAG

A local-first support assistant being built as part of the neuefische AI bootcamp.
It will answer from the supplied knowledge base, cite its evidence, and decline
to answer when the evidence is missing or does not apply.

**Development setup.** The OpenShell checkout handover is complete. Locked CPU
dependencies and offline MiniLM encoding have been verified in OpenShell. The
Python package and CI checks are in place. The RAG application, API, UI and
evaluation reports are still planned.

## The plan

Start with a deterministic, no-key baseline in OpenShell. Keep one Python
package and one application process. The web UI will call the FastAPI routes,
which call the answer pipeline. The pipeline uses the retrieval and generation
components and can be tested independently of the web and API. Add it with cited
answers, then add the API and web as their milestones need them. Compare the
baseline with one OpenAI model afterward.

The UI will show answers, citations, retrieved evidence and response times.
It will also expose the index summary, evaluation cases and saved results so
reviewers can inspect the decisions, not just read an aggregate score.

- [Architecture and decisions](docs/adr/001-rag-pipeline.md)
- [Project plan in Jira](https://testbrew.atlassian.net/browse/NFISCH-47)
- [Assignment requirements](project-description.md)

## Development setup

Follow the [OpenShell setup guide](docs/openshell.md) to build the tooling image,
preview the sandbox settings and run the bootstrap checks for a new environment.
Creation, credentials and checkout handover need separate approval.

The guide also covers the offline unit tests and opt-in Docker smoke test.
On the **host machine**, run these commands from the project root in a POSIX
shell with OpenShell 0.1.10, a working gateway named `openshell` and Docker.

```sh
docker build -t rag-tools:reviewed config/openshell/image
python3 scripts/bootstrap-openshell.py plan
```

The preview creates nothing. Follow the guide for approved sandbox creation.

## CI and local checks

[GitHub Actions](.github/workflows/ci.yml) runs on pull requests and pushes to
`main`. One job runs Python lint and the unit tests using only the development
dependencies for pytest. A separate job installs the locked CPU environment,
checks the package import and runs real MiniLM encoding. It caches the public
snapshot using a cache key based on the manifest and lockfile, and verifies the
files on every run. Both jobs run without API keys or repository secrets.

From the active **OpenShell checkout**, run these commands in a POSIX shell.
They use the checked-in Python version and require uv 0.13.13 or later. Ruff
uses the configured PyPI routes on first run. The same commands work in a
prepared host checkout.

```sh
uv tool run --from ruff==0.14.13 ruff check src scripts tests
uv run --locked --only-dev --inexact pytest -m unit --ignore=tests/retrieval/test_local_index.py
```

`--inexact` keeps the CPU dependencies already installed in the active checkout.
The unit job excludes the integration-only test file because it imports the
CPU model and Qdrant packages during collection. The CPU job runs that file.
On the **host machine**, run these commands from the project root to install the
package with its locked CPU dependencies and build a wheel in `dist/`.

```sh
uv sync --locked
uv build --wheel
```

Prepare the snapshot on the **host machine** using the
[model-cache steps](docs/openshell.md#cpu-dependencies-and-minilm-cache). To test
the staged snapshot, run these commands from the root of the prepared
**OpenShell checkout**.

```sh
revision=$(uv run --locked --no-sync python -c 'import json; print(json.load(open("config/minilm.json"))["revision"])')
RAG_MODEL_CACHE="$PWD/storage/models/minilm/$revision" uv run --locked --no-sync pytest -m integration tests/bootstrap/test_model_cache.py
```

Docker checks are opt-in. Run them on the **host machine** with Docker and the
built development image by following the [Docker test commands](docs/openshell.md#verification).

## Rebuild and inspect the local index

In the active **OpenShell checkout**, run these commands from the project root
in a POSIX shell. They require the locked CPU environment and the verified
snapshot staged under `storage/models/minilm/`.

```sh
uv sync --locked
uv run --locked --no-sync python -m northstar_rag rebuild
uv run --locked --no-sync python -m northstar_rag inspect
```

Both commands print the document count, chunk count, and one sample chunk with
its source ID, title, paragraph and chunk position. The default corpus is
`data/knowledge_base/`, the model manifest is `config/minilm.json`, and the local
Qdrant index lives under `storage/index/`. From another directory, pass explicit
paths with `--corpus`, `--manifest`, `--model-cache`, and `--index`. The model
cache path is the parent of the pinned revision directory. The default corpus
and any path passed with `--corpus` must include all ten shipped source IDs.
Use `--custom-corpus PATH` for a different Markdown corpus.

The chunker keeps one paragraph per chunk when it fits. The title and model
special tokens count toward the 256-WordPiece limit. For long paragraphs, it
prefers sentence boundaries, then word boundaries, then character boundaries.
Chunks have zero overlap. The index stores normalized 384-dimensional CPU
embeddings and uses cosine similarity in local Qdrant.

Stop any process using the index before rebuilding. A rebuild validates a fresh
Qdrant directory before switching the active pointer. Failed rebuilds preserve
the previous index, and inspection rejects an index from different sources or
encoder settings. Old builds remain under `storage/index/`. With the index
closed, remove only build directories you no longer need and keep the directory
named in `storage/index/active`.

The offline MiniLM and Qdrant integration test checks that a paraphrase
retrieves the specific paragraph with the expected answer and source metadata.
See the [presentation notes](docs/presentation/retrieval-decisions.md) for the
chunking decision and a retrieval example where a document match missed the evidence.

### Set the search result limit

Python callers can pass `top_k` to an open index. For example,
`index.search("How do I reset my password?", top_k=5)` requests up to five raw
ranked chunks. The default is three. Changing the limit does not rebuild the
index. The local CLI currently supports rebuild and inspection. The future
answer pipeline will read its evidence budget from validated calibration or
frozen settings.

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
├── src/northstar_rag/        # Installable Python package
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
