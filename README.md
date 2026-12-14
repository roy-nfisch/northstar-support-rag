# Northstar Support RAG

A local-first support assistant that answers from fictional policy documents,
cites its sources, and checks whether the evidence applies before answering. Built for the
neuefische AI bootcamp, it uses retrieval-augmented generation (RAG) to find and
show the evidence behind each decision.

The CLI, FastAPI API, and browser UI share one pipeline with pinned MiniLM on CPU
and a local Qdrant index. Local extraction runs without an OpenAI key. The browser
shows ranked evidence, citations, and saved evaluation results.

In a 16-question evaluation with GPT-5.4 mini, full context improved correct
answer-or-abstain decisions from 6 to 13 and increased OpenAI requests from 3 to
16. The experiment changed both the passages available to the model and the use
of the local applicability check. [Full-context report](reports/full-context-comparison.md)

[Run the app](#open-the-inspection-ui) · [See the evaluation results](#evaluation-results) ·
[Explore the repository](#repository-guide)

## Current local flow

By default, the CLI and server retrieve evidence with MiniLM and copy the
applicable policy paragraphs into a cited answer. The optional OpenAI path uses
the same local evidence checks before generation. See the
[OpenAI comparison](docs/openai-comparison.md#live-comparison-flow) for that flow.

```mermaid
flowchart TD
    subgraph Build[Rebuild the index]
        D[10 Markdown articles] --> C[22 paragraph chunks]
        C --> E[MiniLM CPU embeddings]
        E --> I[(Local Qdrant index)]
    end
    I --> X[Inspect counts and sample metadata]
    subgraph Answer[Ask a question]
        U[Inspection web UI] --> API[FastAPI]
        API --> Q[Shared question pipeline]
        CLI[Ask from the CLI] --> Q
        Q --> QE[MiniLM CPU embedding]
        QE --> S[Search for matching chunks]
        S --> G[Filter unsafe text and check relevance]
        G --> P[Fit complete paragraphs within the budget]
        P --> L[Copy evidence locally]
        L --> V[Validate citations]
        V --> A[Answer with source citations]
        G --> N[Abstain when evidence is insufficient]
        P --> N
        V --> F[Report invalid output]
    end
    I --> S
    EC[Calibration or final questions] --> EV[Evaluation runner]
    EV -->|Question only| Q
    EV --> ER[Saved scores and traces]
    CFG[calibration.json settings] -.-> G
    CFG -.-> P

    classDef build fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef storage fill:#ede9fe,stroke:#7c3aed,color:#2e1065
    classDef answering fill:#cffafe,stroke:#0891b2,color:#164e63
    classDef settings fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef web fill:#e0e7ff,stroke:#4f46e5,color:#312e81
    classDef success fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef abstention fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef error fill:#fee2e2,stroke:#dc2626,color:#7f1d1d

    class D,C,E build
    class I storage
    class Q,QE,S,G,P,L,V,X answering
    class EC,EV,ER build
    class CFG settings
    class U,API,CLI web
    class A success
    class N abstention
    class F error
    style Build fill:#eff6ff,stroke:#93c5fd,color:#172554
    style Answer fill:#ecfeff,stroke:#67e8f9,color:#164e63
```

The web UI submits questions through the API. Case inspection shows expected
results separately from the answering flow. See the
[ADR](docs/adr/001-rag-pipeline.md#proposed-layout) for the module boundaries.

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

Rebuild and inspect both report **10 documents and 22 chunks** for the supplied
corpus. The output shows a sample chunk with its source ID, title, and position.
Generated index data lives under `storage/index/`.

Stop other processes using the index before rebuilding. A rebuild validates the
replacement before activating it. If validation fails, the previous index stays
in place. Inspection detects when the index needs to be rebuilt because the
sources, encoder settings, or encoder package versions changed. After updating
dependencies, stop the server and rebuild before opening an existing index.

From another working directory, pass explicit paths with `--corpus`, `--manifest`,
`--model-cache`, and `--index`. `--corpus` expects the ten shipped source IDs. Use
`--custom-corpus PATH` for a different Markdown directory. `--model-cache` points
to the parent of the pinned revision directory.

Read about [paragraph chunking](docs/presentation/retrieval-decisions.md#paragraphs-as-retrieval-units)
and see the [Python search example](docs/adr/001-rag-pipeline.md#calibration-and-the-k-values)
in the ADR.

## Open the inspection UI

For Docker on the Mac, follow the [container guide](docs/containers.md). It uses
a separate deployment copy exported from OpenShell.

With the index prepared and other index users stopped, start the server from the
project root in the active OpenShell checkout for direct development use.

```sh
uv run --locked --no-sync python -m northstar_rag serve
```

The default address is `http://127.0.0.1:8000/`. The page supports typed questions,
random examples, cited answers, evidence inspection, index metadata, and a
separate view of expected case results. `/openapi.json` provides the API
contract offline. The optional `/docs` Swagger page needs browser internet
access for its documentation assets.

Use the [API guide](docs/api.md#run-in-openshell) to forward the server port to
your host browser. For a fresh checkout, use the [Docker monitoring setup](docs/monitoring.md#start-with-docker-on-the-mac).
The [native monitoring runbook](docs/monitoring.md#native-monitoring-on-the-demo-vm)
applies to the separately provisioned OpenShell demo VM.

The browser defaults to local answers. The [OpenAI browser setup](docs/openai-comparison.md#run-openai-in-the-browser)
explains how an operator enables one confirmed attempt shared by Ask and
Evaluation.

## Ask a support question

Stop the server before using the same index from the CLI. From the project root
in OpenShell, put the full question in quotes.

```sh
uv run --locked --no-sync python -m northstar_rag ask \
  'Which payment details must I include when reporting a duplicate charge?'
```

The command returns JSON with a cited answer or a reason it could not answer,
along with the evidence used. This example returns the duplicate-payment policy
with `[billing-refunds]`.

Answering uses the settings in `config/calibration.json`. The ADR explains
[evidence selection and answer length](docs/adr/001-rag-pipeline.md#local-answering-limits).
For command options and exit codes, see the
[CLI reference in the ADR](docs/adr/001-rag-pipeline.md#local-cli-reference).

## Evaluation results

![Correct decisions out of 16. Frozen Local baseline 6, Local with targeted wording 7, and GPT-5.4 mini with retrieval 6, all at K = 5. The GPT-5.4 mini full-context runs scored 13 and 15. GPT-6.2 Sol scored 16 on one full-context run.](docs/presentation/minilm-to-openai.svg)

The frozen baseline scored 6/16. Targeted wording recovered the HTTP 429
answer. In a follow-up, Local gave the same answers at `k=3`, `4`, and `5`,
scoring 7/16 each time. The applicability check rejected the first-ranked
password-reset paragraph. With retrieval held fixed, a temporary wording
change let that paragraph through and recovered the correct answer.

The two OpenAI full-context runs sent safe passages from all ten documents and
scored 13/16 and 15/16. A single GPT-6.2 Sol run with the same full context
scored 16/16 on answer-or-refuse decisions. See the [follow-up results](reports/full-context-comparison.md#follow-up-k-sweep-and-full-context-repeat)
for the test conditions and what the tests tell us about the applicability check.

The [baseline report](reports/evaluation_report.md) explains the frozen local
run and its failure cases. The [OpenAI report](reports/openai-comparison.md)
records the live retrieval experiment and citation review. Use the
[evaluation guide](docs/evaluation.md) to calibrate, freeze a configuration, and
inspect saved results.

## Run the checks

From the project root in the prepared **OpenShell checkout**, run lint and the
fast unit suite. `--inexact` keeps the CPU dependencies already installed there.

```sh
uv tool run --from ruff==0.17.7 ruff check src scripts tests
uv run --locked --only-dev --inexact pytest -m unit \
  --ignore=tests/retrieval/test_local_index.py --ignore=tests/api \
  --ignore=tests/evaluation --ignore=tests/answering/test_openai.py
```

For the offline CPU and Qdrant integration tests, use the staged model snapshot.

```sh
revision=$(python3 -c 'import json; print(json.load(open("config/minilm.json"))["revision"])')
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1 \
  RAG_MODEL_CACHE="$PWD/storage/models/minilm/$revision" \
  uv run --locked --no-sync pytest -m integration \
  tests/bootstrap/test_model_cache.py tests/retrieval
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1 \
  RAG_MODEL_CACHE="$PWD/storage/models/minilm/$revision" \
  uv run --locked --no-sync pytest -m 'unit or integration' \
  tests/api tests/evaluation tests/answering/test_openai.py
```

The offline smoke test checks that a paraphrase finds the required evidence,
returns a cited extract, answers a multi-source question, and abstains when a
nearby policy does not apply. The
[CI workflow](.github/workflows/ci.yml) runs both suites without repository
secrets. The [application image check](docs/containers.md#isolated-verification) runs in a
separate CI job. The [bootstrap Docker checks](docs/openshell.md#verification)
remain opt-in on the host machine.

## Repository guide

| Path | Contents |
| --- | --- |
| [`src/northstar_rag/`](src/northstar_rag/) | Ingestion, local retrieval, answering, API contracts, and the web UI |
| [`config/minilm.json`](config/minilm.json) | Pinned model revision and snapshot checksums |
| [`config/calibration.json`](config/calibration.json) | Provisional local answering settings |
| [`data/`](data/) | The approved support articles and the calibration and final question sets |
| [`tests/`](tests/) | Checks grouped by component, including retrieval, answering, API, evaluation, and deployment |
| [`reports/`](reports/) | Reviewed local, live OpenAI, and full-context evaluation results |
| [`monitoring/`](monitoring/) | Prometheus scrape configuration and the Grafana dashboard |
| [`docs/presentation/`](docs/presentation/) | Design decisions and retrieval examples for the presentation |

See the [course brief](project-description.md) for what the final system must
deliver, the [ADR](docs/adr/001-rag-pipeline.md) for the application and evaluation
design, and the [Jira epic](https://testbrew.atlassian.net/browse/NFISCH-47) for
milestone tracking. Store application keys through the trusted-host workflow in
the [OpenShell credential guide](docs/openshell.md#credentials-and-scoped-access).
