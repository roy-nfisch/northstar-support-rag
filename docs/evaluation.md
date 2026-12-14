# Evaluate the local baseline

Use this guide to run the evaluation and open saved results. Each question
goes through the same pipeline as a normal API question. The evaluator reads
the expected results separately and uses them to score the response.

## Calibrate and freeze

From the project root in the active OpenShell checkout, use the locked Python
environment and the verified MiniLM cache. Stop the local server with Ctrl-C
before opening its index from the CLI.

```sh
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1
uv run --offline --locked --no-sync python -m northstar_rag inspect
uv run --offline --locked --no-sync python -m northstar_rag evaluate --set calibration
```

If `inspect` reports a missing or stale index,
[rebuild the index](../README.md#rebuild-and-inspect-the-index) with the server
stopped. To try new settings, edit `config/calibration.json` and rerun
calibration against the six questions in `data/evaluation/calibration.json`.
The runner records the draft settings for each run.

To freeze new settings or a rebuilt index with a different identity, run
`uv run --offline --locked --no-sync python -m northstar_rag freeze`. This writes
`config/frozen/<id>.json` and prints the configuration ID. If the snapshot
already exists, `freeze` refuses to overwrite it. Use the existing filename
without `.json` as the ID.

See [how we chose the baseline settings](../reports/evaluation_report.md#how-we-chose-the-settings)
for the calibration results.

## Run the final set

For the current checkout, freeze the selected settings and current source from
the project root in OpenShell. Keep the server stopped and the offline flags
above set.

```sh
uv run --offline --locked --no-sync python -m northstar_rag freeze
```

Replace `FROZEN_ID_FROM_FREEZE` with the printed ID. If the identical snapshot
already exists, use its filename under `config/frozen/` without `.json`.

```sh
rag_frozen_id='FROZEN_ID_FROM_FREEZE'
uv run --offline --locked --no-sync python -m northstar_rag evaluate \
  --set final --configuration-id "$rag_frozen_id"
```

The evaluator checks the index, configuration, and answering source against the
snapshot. Source fingerprints include comments and docstrings. Changes to those
files require a new freeze, even when the answers are unchanged.

The final questions and published results are visible teaching fixtures. Keep
the original baseline and identify later comparisons as exploratory. A fresh
report directory records its own first completed final run.

### Replay the published baseline

The original report describes the pipeline before the targeted HTTP 429 wording
change. To replay it, use checkout `5b59fb1` and its matching index, with the
server stopped. The frozen ID below belongs to that historical source.

```sh
rag_frozen_id='000921f54dd12e42785404bcf154fae1f2df852d76a37e35eb84cf2d85a2fd79'
uv run --offline --locked --no-sync python -m northstar_rag evaluate \
  --set final --configuration-id "$rag_frozen_id"
```

For a comparison with an updated pipeline, keep retrieval settings and index
inputs fixed where possible, then freeze the updated source and use its new ID.
Cite the [published report](../reports/evaluation_report.md) for the original
baseline and retain its original traces.

## Follow-up retrieval check

In the [follow-up experiment](../reports/full-context-comparison.md#follow-up-k-sweep-and-full-context-repeat),
Local gave identical answers on the 16 final questions at `k=3`, `4`, and `5`.
The password-reset trace identified the applicability check as the point where
the first-ranked passage was lost. A temporary wording change recovered that
answer with the same retrieved evidence. The report also records the separate
OpenAI full-context repeat.

## Open a saved run

Each run has a JSON file in `storage/reports/evaluations/` with the Markdown
report, scores, and per-case traces. The first completed final run becomes
the baseline. Later completed final runs are marked exploratory.

If a local run fails or is interrupted, you can rerun the same command after
fixing the error. The rerun starts the set from the beginning with a new run
ID. The previous report stays available by its original ID.

For the browser workflow, [start the local API](api.md). In **Evaluation**,
choose **Calibration** or **Final**. For **Final**, enter the matching
configuration ID. To inspect an earlier run, paste its ID into **Saved run ID**
and select **Load run**. The baseline report’s run ID works where the original
trace was saved. A fresh checkout has its own report storage, so use the new
run ID it prints. The browser fills in the run ID when the API gives it a
saved failure URL. After a timeout, wait for the worker to finish before
selecting **Load run**.

The [API guide](api.md#run-and-inspect-evaluations) has the request format and
timeout behavior. The [baseline report](../reports/evaluation_report.md#scores)
has the recorded results and explains how each score was calculated.
