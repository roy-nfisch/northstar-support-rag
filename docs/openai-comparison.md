# OpenAI comparison

Use the published [offline baseline](../reports/evaluation_report.md) as the
reference point. The comparison uses the supplied fictional support corpus
and reviewed fixture questions. Free-form Ask defaults to local generation.
Browser OpenAI access also supports one confirmed typed question.

For an interactive demo, follow [Run OpenAI in the browser](#run-openai-in-the-browser).
For the recorded results, read the [comparison report](../reports/openai-comparison.md).
The CLI experiment and historical model information appear later in this guide.

## Where the API key goes

Real OpenAI generation requires an OpenAI API key. Keep it in the OpenShell
provider store on the trusted Mac host. A fresh OpenShell session receives
`OPENAI_API_KEY` as a placeholder. Keep the key out of chat, the VM shell,
`.env`, the browser, and the comparison JSON. The local MiniLM baseline
uses the cached model and needs no OpenAI key.

## Live comparison flow

```mermaid
flowchart TD
    Q[Reviewed fixture question] --> R[MiniLM search on the published Qdrant index]
    R --> G{Safe applicable passages fit?}
    G -->|No| N[Abstain locally]
    G -->|Yes| B{Within approved run limits?}
    B -->|Yes| O[OpenAI Chat Completions]
    B -->|No| F[Save run outcome]
    O -->|Provider error| F
    O -->|Answer| C[Validate citations against sent passages]
    C --> F
    N --> F
    K[OpenShell credential placeholder] -.-> O
    F --> S[Separate live report and trace]
    classDef local fill:#dbeafe,stroke:#2563eb,color:#172554
    classDef remote fill:#ede9fe,stroke:#7c3aed,color:#4c1d95
    classDef gate fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef saved fill:#dcfce7,stroke:#16a34a,color:#14532d
    class Q,R,N,C local
    class O,K remote
    class G,B gate
    class F,S saved
```

## Approval before contacting OpenAI

1. On the trusted OpenShell host, review the effective profile for the
   application Python executable. It should allow only HTTPS POST to
   `api.openai.com/v1/chat/completions`. Verify dummy credential replacement
   and denial of an unapproved route using a controlled dummy-only fixture.
   Keep the real key in the trusted provider store and use the OpenShell
   placeholder in the workload. See the [credential setup](openshell.md).
2. Agree on a serving model and limits for one smoke call. Wait for explicit
   approval before running it with a real credential.
3. Agree on a separate spending ceiling before running calibration or the
   final set. Record the model and approved limits with the comparison.
   A failed provider request counts as a failed attempt. The app makes
   one attempt per eligible question.

The comparison uses [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).
The default Compose service and normal CI use the local extractive path.

## Run OpenAI in the browser

After the operator approves one paid attempt, use a POSIX shell in the
prepared OpenShell checkout. Keep the existing approved fictional corpus,
published baseline index and calibration files. Use a reviewed server JSON
with the fields from `config/openai-comparison.json`. Set `max_requests` to
`1` and use the exact approved model, token limit, timeout, price inputs and
budget for this one attempt. The app estimates a conservative reservation
from those inputs. The reservation ceiling is an application limit, not a
provider invoice amount.

Save the reviewed settings as `storage/openai-browser.json` in OpenShell.
Stop an existing server on port 8000, then start the loopback server with its
pinned index and attached OpenShell provider placeholder. The command below
enables the browser option. Spending starts only after confirmation in the UI.

```sh
mkdir -p storage/reports/evaluations
NORTHSTAR_ENABLE_OPENAI=1 uv run --offline --locked --no-sync \
  python -m northstar_rag serve --openai-browser-config storage/openai-browser.json
```

Open [the loopback app](http://127.0.0.1:8000/) from the browser through
the SSH forward shown in the [API guide](api.md#run-in-openshell). Use the
same port in the browser, on the host side of the forward, and in the VM server
settings. Choose how to use the one shared reservation. The connection-check
alias `gpt-6.2-sol` is available only for the fixed Evaluation case. Typed Ask
requires an operator-approved model that supports that path.

- In **Ask**, type a question and choose **OpenAI** under **Answer provider**.
  Review the configured model and reservation ceiling, then select the approval
  checkbox and click **Ask**. Changing the question, including with **Random
  question**, clears approval. If evidence and budget checks pass, the app sends
  the question and selected fictional support excerpts to OpenAI. Keep personal
  information, credentials and confidential details out of the question.
  The app displays the Ask response in the browser and saves no evaluation
  report for it.
- In **Evaluation**, choose **OpenAI evaluation** under **Answer provider**. Review the
  fixed `cal01` question, model and reservation ceiling. Select the approval
  checkbox, then click **Run OpenAI evaluation**. The saved evaluation compares the
  result with the fixture's expected outcome.

The first accepted confirmation claims the single reservation before any
provider call. This includes a run that abstains locally or ends before
contacting OpenAI. The claim survives restarts in `storage/reports/evaluations`
or the configured `--run-dir`. Keep that directory when restarting. Failed or
interrupted requests retain the claim and have no automatic retry. A crash before
writing an evaluation trace can leave a claim with no saved result.
Use **Load evaluation result** to open that trace once the worker saves it.
A new approved attempt needs a separate operator-prepared run directory.

**Local (extractive)** is the default in both views and remains available
after the shared reservation is used. To inspect a saved local or OpenAI run
without a provider credential, paste its run ID in **Saved run ID** and click
**Load run**.

## Store the key on the trusted Mac

Use Bash in Mac Terminal after the profile and dummy checks above are approved.
```bash
(
  set -eu
  test -z "${OPENSHELL_GATEWAY_ENDPOINT-}"
  case ${OPENSHELL_GATEWAY_INSECURE-} in
    ''|0|false) ;;
    *) exit 1 ;;
  esac
  unset OPENSHELL_GATEWAY_ENDPOINT OPENSHELL_GATEWAY_INSECURE
  rag_openai_profile_dir=$(mktemp -d /tmp/northstar-openai-profile.XXXXXX)
  scp -o ForwardAgent=no \
    rag-workspace:/sandbox/mle-rag-pipeline-project/config/openshell/openai-profile.yaml \
    "$rag_openai_profile_dir/openai-profile.yaml"
  openshell --gateway openshell --workspace default profile import \
    --file "$rag_openai_profile_dir/openai-profile.yaml"
)
```

With the reviewed profile in place, enter your key at the hidden Mac prompt.
The attachment applies to `rag-workspace`.

```bash
(
  set -eu
  set +x
  test -z "${OPENSHELL_GATEWAY_ENDPOINT-}"
  case ${OPENSHELL_GATEWAY_INSECURE-} in
    ''|0|false) ;;
    *) exit 1 ;;
  esac
  unset OPENSHELL_GATEWAY_ENDPOINT OPENSHELL_GATEWAY_INSECURE
  IFS= read -r -s -p 'OpenAI API key (hidden): ' OPENAI_API_KEY
  printf '\n'
  test -n "$OPENAI_API_KEY"
  export OPENAI_API_KEY
  openshell --gateway openshell --workspace default provider create \
    --name northstar-openai-key --type northstar-openai-generation \
    --credential OPENAI_API_KEY
  unset OPENAI_API_KEY
  openshell --gateway openshell --workspace default sandbox provider attach \
    rag-workspace northstar-openai-key --wait
)
```

Reconnect to OpenShell. This check prints only whether the placeholder is
present. Run it inside the VM.

```sh
python -c 'import os; assert os.getenv("OPENAI_API_KEY", "").startswith("openshell:resolve:env:"); print("OpenAI placeholder present")'
```

## Prepare a draft without a key

From the project root in OpenShell, use a POSIX shell and keep experiment
settings under `storage/` so they stay out of version control.

```sh
mkdir -p storage/openai
vim storage/openai/comparison.json
```

Use these fields. Replace the model placeholder with the approved model
ID and the zero price and budget values with the approved limits.
The other numbers are examples.

```json
{
  "model": "REPLACE_WITH_APPROVED_MODEL",
  "max_completion_tokens": 256,
  "timeout_seconds": 10,
  "max_requests": 1,
  "budget_microusd": 0,
  "input_microusd_per_million_tokens": 0,
  "output_microusd_per_million_tokens": 0
}
```

One US dollar equals 1,000,000 microdollars. A rate of one dollar per million
tokens is `1000000` in a price field. Before live use, verify the price
assumptions for the selected model and agree on the provider-side project
limits. The local spending check uses the supplied rates. Keep credentials
out of this file.

## Run the approved experiment

Run the following commands only after the relevant approval above. Use the
active OpenShell checkout and stop the app before the CLI opens its index.
A live process needs the OpenShell credential placeholder and its inspected
HTTPS route. If the sandbox supplies an explicit proxy address, the app uses
it. The opt-in is scoped to the command. In these examples,
`uv --offline` keeps dependency resolution offline. The enabled application
still makes its approved provider request.

For the approved connection check, set `max_requests` to `1`. The
`--question-id cal01` argument below selects the duplicate-payment case from
the reviewed calibration file. The `gpt-6.2-sol` alias is restricted to this
one-question check. The trace records the returned model ID.

```sh
NORTHSTAR_ENABLE_OPENAI=1 uv run --offline --locked --no-sync \
  python -m northstar_rag evaluate --set calibration --question-id cal01 \
  --live-config storage/openai/comparison.json
```

### Replay the published final settings

Get approval for the new paid run first. The shipped snapshot below belongs to
checkout `5b59fb1` and the published index or an identical rebuild. Use that
historical source for a replay of the original experiment. Current answering
source, including edited docstrings, needs a [new freeze](#freeze-new-settings)
before a final run. All CLI operations below require the app stopped.

```sh
rag_live_config='config/openai-comparison.json'
rag_live_id='ff02ec10b134589fa01b7fea2eef9df2dc43fdbfc5dd4945249df1ff7f448241'
NORTHSTAR_ENABLE_OPENAI=1 uv run --offline --locked --no-sync \
  python -m northstar_rag evaluate --set final --configuration-id "$rag_live_id" \
  --live-config "$rag_live_config"
```

### Freeze new settings

For a separately approved comparison with changed settings, run the six
calibration questions using the draft, then freeze it. Freezing only reads
local inputs and needs no credential.

```sh
rag_live_config='storage/openai/comparison.json'
NORTHSTAR_ENABLE_OPENAI=1 uv run --offline --locked --no-sync \
  python -m northstar_rag evaluate --set calibration --live-config "$rag_live_config"
uv run --offline --locked --no-sync python -m northstar_rag freeze \
  --live-config "$rag_live_config"
```

Replace `FROZEN_ID_FROM_FREEZE` with the printed ID and run the final set
with the same approved draft path. If the snapshot already exists, use its
filename under `config/frozen/openai/` without `.json`.

```sh
rag_live_id='FROZEN_ID_FROM_FREEZE'
NORTHSTAR_ENABLE_OPENAI=1 uv run --offline --locked --no-sync \
  python -m northstar_rag evaluate --set final --configuration-id "$rag_live_id" \
  --live-config "$rag_live_config"
```

### Rerun after a failure

The evaluator stops on a provider failure and saves the run. It makes no
automatic retry. Inspect the error and the recorded reservations before
asking for another paid attempt. Include any earlier reservations when
checking the spending ceiling. An approved rerun starts the selected set
from the beginning and gets a new run ID. The earlier trace stays available.

## Models listed for this project key

A host-side `GET /v1/models` request with the OpenAI project key returned
these IDs during the comparison setup. Model discovery shows what the key
can list. Generation is verified by a successful request on the approved
Chat Completions route.

| Model ID | Generation evidence in this project |
| --- | --- |
| `gpt-5.4-mini` | Completed calibration and final comparison. OpenAI returned `gpt-5.4-mini-2026-03-17`. |
| `gpt-6.1-sol` | Listed. |
| `gpt-6-astra` | Listed. |
| `gpt-6.2-sol` | Verified in the one-question connection check, run `1b65493f8c884e2aa0fd14ea5208a83a`. |
| `gpt-5.6-sol` | Listed. |

The dated `gpt-5.4-mini-2026-03-17` ID was absent from the returned list.
Its Chat Completions request returned `403 model_not_found`. See the
[API reference](https://developers.openai.com/api/reference/resources/models/methods/list)
for the model-list endpoint.

## Model for the comparison

The recorded comparison used `gpt-5.4-mini` for six calibration questions and
16 final questions. The project key listed that alias, while a request for
`gpt-5.4-mini-2026-03-17` returned `403 model_not_found`.
The recorded pricing assumptions were $0.75 per million input tokens and $4.50
per million output tokens. Verify model access and current rates before approving
another run. The [model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
provides provider details.

The freeze records the requested alias, retrieval index, and answering
settings. The saved trace also records the model ID returned by OpenAI.
OpenAI can update what an alias points to, so use the comparison as a
record of this run. An alias alone cannot pin the provider’s model version.

The [reviewed comparison settings](../config/openai-comparison.json) record
the model, token limit, and pricing assumptions. Use this same file for
calibration, freeze, and final evaluation when reproducing those settings.
The original $0.50 approval covered one six-question calibration and one
16-question final run with no retries. Agree a new ceiling for another run.
With this configuration, the conservative local reservation across both
sets is at most $0.388608. The request explicitly selects Standard
processing. Actual charges depend on provider usage. The comparison uses
the exact published retrieval index. Sol’s undated ID remains available
for the one-question connection check. If OpenAI or the gateway rejects
a request, the trace records the HTTP status. Inspect the failed run
before scheduling another paid attempt.

## Compare the runs

The [full-context follow-up](../reports/full-context-comparison.md#follow-up-k-sweep-and-full-context-repeat)
records the repeated provider run and the offline comparison at \`k=3\`, \`4\`,
and \`5\`.

The [completed comparison report](../reports/openai-comparison.md) contains
the scores, claim review, latency, and cost reservations.

The live snapshots are under `config/frozen/openai/` and saved traces are under
`storage/reports/evaluations/openai/`. Load a saved run by ID in the Evaluation
view. Use a separate reviewed report for the live comparison and record
the run ID, model, prompt fingerprint, retrieval settings, limits, and
provider latency. The final examples and local scores are visible, so describe
the comparison as exploratory teaching evidence.

A live answer still needs citations from the evidence that reached the
generator. Review every substantive claim against that evidence. In the
reviewed report, mark each answer supported, unsupported, or unrated.
Compute faithfulness over rated answers and show rated answers as a share
of all answers. Keep the saved trace as a record of what the pipeline returned.
Use the [score table and rubric](../reports/evaluation_report.md#scores) for
the baseline numbers.

The published baseline rejected 10 supported questions at the applicability
gate. Those questions never reached generation. Use the traces to distinguish
a gate rejection from an answer the provider handled poorly.
