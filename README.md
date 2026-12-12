# Northstar Support RAG

Northstar is a local-first support assistant project for the neuefische AI
bootcamp. The goal is to answer questions from approved support articles, cite
the evidence, and abstain when the evidence is missing or does not apply.

The local CLI rebuilds and inspects a searchable index of all ten supplied
Markdown articles, then answers or abstains with an evidence trace. It uses
pinned MiniLM on CPU and Qdrant local mode without an OpenAI key. The API,
web UI, and evaluation reports are planned.

## Current project flow

The CLI runs these steps locally in OpenShell. This diagram is maintained
alongside changes to the implementation.

```mermaid
flowchart TD
    subgraph Build[Rebuild the index]
        D[10 Markdown articles] --> C[22 paragraph chunks]
        C --> E[MiniLM CPU embeddings]
        E --> I[(Local Qdrant index)]
    end
    I --> X[Inspect counts and sample metadata]
    subgraph Answer[Ask a question]
        Q[Question] --> QE[MiniLM CPU embedding]
        QE --> S[Search for matching chunks]
        S --> G[Filter unsafe text and check relevance]
        G --> P[Fit complete paragraphs within the budget]
        P --> V[Copy evidence and validate citations]
        V --> A[Answer with source citations]
        G --> N[Abstain when evidence is insufficient]
        P --> N
        V --> F[Report invalid output]
    end
    I --> S
    CFG[calibration.json settings] -.-> G
    CFG -.-> P

    classDef build fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef storage fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef answering fill:#cffafe,stroke:#0891b2,color:#164e63
    classDef settings fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef success fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef abstention fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef error fill:#fee2e2,stroke:#dc2626,color:#7f1d1d

    class D,C,E build
    class I storage
    class Q,QE,S,G,P,V,X answering
    class CFG settings
    class A success
    class N abstention
    class F error
    style Build fill:#eff6ff,stroke:#93c5fd,color:#172554
    style Answer fill:#ecfeff,stroke:#67e8f9,color:#164e63
```

The planned API and web UI will call the same pipeline. See the
[ADR](docs/adr/001-rag-pipeline.md#proposed-layout) for those module boundaries.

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

## Ask a support question

After rebuilding the index, run this from the project root in the same
OpenShell shell. Put the full question in quotes.

```sh
uv run --locked --no-sync python -m northstar_rag ask \
  'Which payment details must I include when reporting a duplicate charge?'
```

The command returns JSON with a cited answer or a reason it could not answer,
along with the evidence used. This example returns the duplicate-payment policy
with `[billing-refunds]`.

Answering uses the settings in `config/calibration.json`. Read how they control
[evidence selection and answer length](docs/presentation/retrieval-decisions.md#local-answering).
For command options and exit codes, see the
[CLI reference in the ADR](docs/adr/001-rag-pipeline.md#local-cli-reference).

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

The offline smoke test checks that a paraphrase finds the required evidence,
returns a cited extract, answers a multi-source question, and abstains when a
nearby policy does not apply. The
[CI workflow](.github/workflows/ci.yml) runs both suites without repository
secrets. The [Docker checks](docs/openshell.md#verification) run separately on the
host machine and are opt-in.

## Repository guide

| Path | Contents |
| --- | --- |
| [`src/northstar_rag/`](src/northstar_rag/) | Markdown ingestion, offline embeddings, local Qdrant, and cited answering |
| [`config/minilm.json`](config/minilm.json) | Pinned model revision and snapshot checksums |
| [`config/calibration.json`](config/calibration.json) | Provisional local answering settings |
| [`data/`](data/) | The approved support articles and the calibration and final question sets |
| [`tests/`](tests/) | Bootstrap, ingestion, retrieval, and answering checks |
| [`docs/presentation/`](docs/presentation/) | Design decisions and retrieval examples for the presentation |

See the [course brief](project-description.md) for what the final system must
deliver, the [ADR](docs/adr/001-rag-pipeline.md) for the application and evaluation
design, and the [Jira epic](https://testbrew.atlassian.net/browse/NFISCH-47) for
milestone tracking. Keep any future live-provider keys outside the workload
using the [OpenShell credential guidance](docs/openshell.md#credentials-and-scoped-access).
