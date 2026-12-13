# Northstar Support RAG

Northstar is a local-first support assistant project for the neuefische AI
bootcamp. The goal is to answer questions from approved support articles, cite
the evidence, and abstain when the evidence is missing or does not apply.

**Current milestone:** rebuild and inspect a searchable index of all ten supplied
Markdown articles. The index uses pinned MiniLM embeddings on CPU and Qdrant
local mode. The corpus and index workflow runs without an OpenAI key. Cited
answers, the API, the web UI, and evaluation reports are planned.

## Rebuild and inspect the index

Use the active **OpenShell checkout** with the Python version in `.python-version`,
uv 0.13.13 or later, and the verified MiniLM snapshot staged under
`storage/models/minilm/`. For a new environment, follow the
[OpenShell setup guide](docs/openshell.md) and its
[model-cache instructions](docs/openshell.md#cpu-dependencies-and-minilm-cache).

From the project root in OpenShell, run these commands in a POSIX shell.

```sh
uv sync --locked
uv run --locked --no-sync python -m northstar_rag rebuild
uv run --locked --no-sync python -m northstar_rag inspect
```

Both commands report **10 documents and 22 chunks** for the supplied corpus and
show one sample chunk with its source ID, title, and position. Generated index
data lives under `storage/index/`.

Stop other processes using the index before rebuilding. A rebuild validates the
replacement before activating it. If validation fails, the previous index stays
in place. Inspection detects when the index needs to be rebuilt because the
sources or encoder settings changed.

From another working directory, pass explicit paths with `--corpus`, `--manifest`,
`--model-cache`, and `--index`. `--corpus` expects the ten shipped source IDs. Use
`--custom-corpus PATH` for a different Markdown directory. `--model-cache` points
to the parent of the pinned revision directory.

Read about [paragraph chunking](docs/presentation/retrieval-decisions.md#paragraphs-as-retrieval-units)
and see the [Python search example](docs/adr/001-rag-pipeline.md#calibration-and-the-k-values)
in the ADR.

## Run the checks

From the project root in the prepared **OpenShell checkout**, run lint and the
fast unit suite. `--inexact` keeps the CPU dependencies already installed there.

```sh
uv tool run --from ruff==0.14.13 ruff check src scripts tests
uv run --locked --only-dev --inexact pytest -m unit \
  --ignore=tests/retrieval/test_local_index.py
```

For the offline CPU and Qdrant integration tests, use the staged model snapshot.

```sh
revision=$(python3 -c 'import json; print(json.load(open("config/minilm.json"))["revision"])')
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1 \
  RAG_MODEL_CACHE="$PWD/storage/models/minilm/$revision" \
  uv run --locked --no-sync pytest -m integration \
  tests/bootstrap/test_model_cache.py tests/retrieval
```

The retrieval smoke test checks that a paraphrase finds the paragraph containing
the expected evidence, along with its source metadata. The
[CI workflow](.github/workflows/ci.yml) runs both suites without repository
secrets. The [Docker checks](docs/openshell.md#verification) run separately on the
host machine and are opt-in.

## Repository guide

| Path | Contents |
| --- | --- |
| [`src/northstar_rag/`](src/northstar_rag/) | Markdown ingestion, offline embeddings, local Qdrant, and the CLI |
| [`config/minilm.json`](config/minilm.json) | Pinned model revision and snapshot checksums |
| [`data/`](data/) | The approved support articles and the calibration and final question sets |
| [`tests/`](tests/) | Bootstrap, ingestion, and retrieval checks |
| [`docs/presentation/`](docs/presentation/) | Design decisions and retrieval examples for the presentation |

See the [course brief](project-description.md) for what the final system must
deliver, the [ADR](docs/adr/001-rag-pipeline.md) for the application and evaluation
design, and the [Jira epic](https://testbrew.atlassian.net/browse/NFISCH-47) for
milestone tracking. Keep any future live-provider keys outside the workload
using the [OpenShell credential guidance](docs/openshell.md#credentials-and-scoped-access).
