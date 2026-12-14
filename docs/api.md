# Local API and inspection UI

Use the browser to ask questions, inspect the retrieved evidence, and compare
actual answers with expected evaluation results. The browser and CLI share the
same `RAGPipeline`. The server owns one model, one local Qdrant client, and one
execution slot.

**Local (extractive)** is the default in Ask and Evaluation. An operator can
also enable one OpenAI attempt shared by both views. Follow the
[OpenAI browser setup](openai-comparison.md#run-openai-in-the-browser) when you
need that option.

## Run in OpenShell

Use a POSIX shell in the active OpenShell checkout. For first-time setup,
[install dependencies and rebuild the index](../README.md#rebuild-and-inspect-the-index)
with the verified model cache. Once the index is ready, start the app from the
project root.

```sh
uv run --locked --no-sync python -m northstar_rag serve
```

The server binds to `127.0.0.1:8000` by default. It loads the pinned model and
opens the existing index during startup. Stop any other process that owns the
same index before starting it. If startup reports a missing or incompatible
index, stop the server, rebuild explicitly, and start it again.

On the trusted host machine, forward the port from a separate POSIX shell.
Use the direct SSH alias configured in the [OpenShell setup guide](openshell.md#host-vs-code).
The example uses `rag-workspace`. Keep the same port on both sides for browser
OpenAI.

```sh
ssh -N -o ForwardAgent=no -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8000:127.0.0.1:8000 rag-workspace
```

Leave the tunnel running while using the browser. Closing it ends the forward.
The VM services keep running.

Open [Northstar](http://127.0.0.1:8000/) in the host browser. The API contract
is available as JSON at `/openapi.json`. The optional Swagger page at `/docs` loads its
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

One answer or evaluation can run at a time. A competing submission receives
`409 busy`.
Inspection stays responsive during blocking model work. Health reports the last
observed prerequisite state. If an ask detects changed or unavailable inputs,
health returns an error until a subsequent ask validates the restored inputs.
If the caller leaves or the request times out, the execution slot stays held
until the blocking work finishes. Shutdown waits for that work before closing Qdrant.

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

For OpenAI, `GET /evaluation/openai` reports availability and previews the
question, model, reservation ceiling, and confirmation ID. Both OpenAI POST
routes require same-origin JSON with that ID and `confirmed: true`.
`POST /questions/ask/openai` also takes the typed `question` and returns its
answer and trace. `POST /evaluation/openai` runs the fixed calibration case and
saves a report. A typed Ask response is displayed without saving an evaluation.

To view a saved OpenAI comparison, load its run ID in **Evaluation**. The report
identifies the generation mode. The [OpenAI comparison guide](openai-comparison.md)
covers browser confirmation and the separately approved CLI workflow.
