# Local API and inspection UI

The API and browser use the same local `RAGPipeline` as the CLI. FastAPI owns
one model, one local Qdrant client, and one execution slot for the lifetime of
the server. Pydantic validates requests, responses, and server settings. The `api/`
package groups `models.py`, `runtime.py`, and `routes.py`, matching the API
subject under `tests/api/`. Its public entry point is `create_app`.

The browser defaults to **Local (extractive)** in **Ask** and **Evaluation**.
The operator can enable OpenAI on the loopback server with one reservation
shared by both views. `GET /evaluation/openai` reports availability and,
when available, the reviewed evaluation question, model, reservation ceiling
and confirmation ID. Both OpenAI POST routes require same-origin JSON with
that ID and `confirmed: true`. `POST /questions/ask/openai` also requires the
typed `question` and returns a normal answer and trace. The app displays this
result without writing an evaluation report. `POST /evaluation/openai`
runs the fixed fixture and saves its result. See the
[operator setup and UI steps](openai-comparison.md#run-openai-in-the-browser).

## Run in OpenShell

From the project root in the active OpenShell checkout, use a POSIX shell and
the prepared model cache. Stop other processes using the index first.

```sh
uv sync --locked
uv run --locked --no-sync python -m northstar_rag rebuild
uv run --locked --no-sync python -m northstar_rag serve
```

The server binds to `127.0.0.1:8000` by default. It loads the pinned model and
opens the existing index during startup. A missing or incompatible index needs
an explicit rebuild with the server stopped.

On the trusted host machine, forward the port from a separate POSIX shell.
The `rag-workspace` SSH alias is configured in the OpenShell setup guide.

```sh
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 rag-workspace
```

Open `http://127.0.0.1:8000/` in the host browser. The API contract is available
as JSON at `/openapi.json`. The optional Swagger page at `/docs` loads its
JavaScript and CSS from a public CDN, so it needs browser internet access. Stop
the server with Ctrl-C before running a rebuild or another CLI command that opens
the same index.

## Inspect and ask

Type a question, or select a random example to fill the editable question box.
The Ask action submits it. The result shows the answer or abstention, its reason,
source citations, evidence, configuration identity, and elapsed time. The server
measures its own work. Browser round-trip time also includes transport overhead.

The case-inspection view shows expected sources, facts, and abstention labels.
Those labels stay separate from the question submission. Calibration examples
are the default. Supplemental demo cases live in their own file. Final cases
are available through explicit case inspection and in saved evaluation results.

| Route | Purpose |
| --- | --- |
| `GET /health` | Check readiness and the local generation mode |
| `POST /questions/ask` | Submit a JSON object containing only `question` for local generation |
| `POST /questions/ask/openai` | Submit a typed question with explicit confirmation of the enabled OpenAI provider |
| `GET /questions/random?set=calibration` | Return an example ID and question, ready for editing |
| `GET /index` | Read the index summary and safe sample metadata |
| `GET /evaluation/cases?set=calibration` | Inspect expected results separately |
| `GET /metrics` | Scrape local runtime counters and latency histograms |

Use the [monitoring guide](monitoring.md) for the optional Prometheus and
Grafana setup.

Random selection accepts `calibration` and `supplemental`. Case inspection also
accepts `final`. These names map to approved files on the server. Requests do
not select arbitrary filesystem paths.

Only one question can run at a time. A competing submission receives `409 busy`.
Inspection stays responsive during blocking model work. Health reports the last
observed prerequisite state. If an ask detects changed or unavailable inputs,
health returns an error until a subsequent ask validates the restored inputs.
If the caller leaves or the request times out, the execution slot stays held until the blocking work
finishes. Shutdown waits for that work before closing Qdrant.

Request errors contain a short code and message. Private paths, exception bodies,
and credential values stay out of responses. The UI renders source text as text
so markup from a document cannot become executable HTML.

## Run and inspect evaluations

`POST /evaluations` runs calibration or final cases using the same execution
slot as answering. For calibration, send
`{"case_set":"calibration","configuration_id":"draft"}`. For a final run,
pass `"final"` and the ID printed by the freeze command. The server verifies
the snapshot against the open index before running the final cases.

`GET /evaluations/{run_id}` reads a saved run. It includes the status, per-case
results, scores, and Markdown report. Use the **Evaluation** view to run or load
an evaluation and inspect expected and actual results side by side. If the
request times out, HTTP 504 includes the saved run URL in `Location`. Fetch
that URL after the worker finishes. If setup fails before the response,
a saved failure also has a `Location` and is ready to load. That record
can have an empty case list and no verified snapshot. See the
[evaluation guide](evaluation.md) for freeze, scoring and reproducibility.

The browser can also run the opt-in fixed-case OpenAI evaluation. To view a saved
OpenAI comparison, load its run ID in **Evaluation**. The report identifies
the generation mode. The [OpenAI comparison guide](openai-comparison.md)
covers OpenAI access in the browser and the separately approved CLI workflow.
