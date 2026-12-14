# ADR 001 — A small, inspectable support RAG pipeline

Date: 9 December 2026

Status: **Accepted — 10 December 2026**

PR #1 merged the design. Acceptance is not authorization to start implementation,
change live policies or make paid calls — ask before each milestone starts.

## Why

Build our own Northstar assistant for the [course brief](../../project-description.md).
It must retrieve approved evidence, cite answers, abstain when evidence does not
apply, and demonstrate its limits through evaluation.

The sections below record the accepted design and the implemented interfaces.
The production deployment diagram remains a proposal. Operational commands live
in the linked setup guides.

## Proposed decisions

- **API first.** FastAPI serves one small HTML/JavaScript UI. No separate frontend
  framework, agent tool execution or multi-user production service.
- **Simple domain objects.** Use typed document, chunk, search-hit and answer
  records. Ingestion builds the index. One `RAGPipeline` coordinates retrieval,
  generation and output validation. Inject the retriever and generator for tests
  and the live comparison. Use functions for stateless transformations.
- **Local baseline first.** Pinned MiniLM on CPU, paragraph-aware chunks and
  Qdrant local mode. Begin with reproducible rebuilds and a single application
  process — a local index is not a shared production database. Load all supplied
  Markdown unchanged — every chunk keeps `document_id`, title and position.
  Document chunk size, overlap, boundary handling, index configuration and the
  rebuild command alongside reproducible fresh-environment setup.
  The baseline selects complete condition-preserving sentences/spans from the
  passed evidence (whole paragraphs where they fit) and appends source citations.
  It never reconstructs omitted text and uses no generative model.
- **One live provider next.** Add OpenAI after the baseline works. Select and
  record a current account-available model and spending limit before paid calls.
  Explicit baseline/live modes — no automatic provider or mode fallback.
- **OpenShell by default.** Supply a reviewed, generic template for the development
  workload. Narrow package/model/service access — configure OpenAI credential
  handling outside the workload. Keep Git publication permission explicit.
  Do not disable existing filesystem/process protections to make setup work.
- **Inspectable decisions.** Show evidence, answer/abstention, reasons, timings,
  configuration and evaluation cases/results in the UI, not only in JSON files.

```mermaid
flowchart TD
  subgraph FLOW1[" "]
  direction TB
  D[Markdown sources] --> I[Chunk, embed and index]
  I --> Q[Local Qdrant]
  U[Web UI] --> A[FastAPI]
  A --> P[RAGPipeline]
  P --> Q
  Q --> E{Safe applicable evidence?}
  E -->|Yes| G[Extractive baseline or OpenAI]
  E -->|No| N[Abstain without a provider call]
  N --> A
  G --> V[Citation validation or abstention]
  V --> A
  C[External evaluation cases] --> R[Evaluation runner]
  F[Frozen configuration] --> R
  R --> P
  R --> O[Report and per-case trace]
  O --> A
  classDef api fill:#dbeafe,stroke:#1d4ed8,color:#172554
  classDef pipeline fill:#cffafe,stroke:#0e7490,color:#164e63
  classDef index fill:#ede9fe,stroke:#6d28d9,color:#2e1065
  classDef evaluation fill:#fce7f3,stroke:#be185d,color:#500724
  classDef generation fill:#dcfce7,stroke:#15803d,color:#14532d
  class A,U api
  class I,P,E,V pipeline
  class Q index
  class C,R,O,F evaluation
  class G,N generation
  end
  subgraph L1["Legend"]
    direction LR
    L1A["API / UI"]:::api
    L1P["Pipeline / checks"]:::pipeline
    L1I["Vector index"]:::index
    L1E["Evaluation / results"]:::evaluation
    L1G["Generation / abstention"]:::generation
    L1A ~~~ L1P ~~~ L1I ~~~ L1E ~~~ L1G
  end
  FLOW1 ~~~ L1
  style FLOW1 fill:transparent,stroke:transparent
  style L1 fill:transparent,stroke:transparent,font-size:10px
  classDef legend font-size:10px,padding:3px
  class L1A,L1P,L1I,L1E,L1G legend
```

Solid arrows show processing/data flow — they do not imply separate services.

Expected answers/labels belong to the evaluator only, never the answer pipeline.

## API and UI scope

The current API implements health, question submission/random selection, index and
case inspection, and a small browser UI. The routes use Pydantic contracts and
default to the existing local pipeline for Ask and Evaluation. The opt-in
OpenAI paths use the same local retrieval pipeline and execution slot. One
shared reservation covers either a confirmed typed question in Ask or
a fixed fictional calibration case in Evaluation. The [evaluation guide](../evaluation.md) covers saved
reports and the actual-versus-expected results view.

| Route | What the reviewer can see or do |
|---|---|
| `GET /health` | Readiness without private configuration or keys |
| `POST /questions/ask` | Submit a question locally and return the answer or status, citations, evidence, configuration ID and server elapsed time |
| `POST /questions/ask/openai` | Submit a typed question with same-origin JSON and explicit confirmation of the preview |
| `GET /index` | Counts, chunk metadata and safe sample text — no rebuild on GET |
| `GET /questions/random` | Pick a question from an approved fixture set — return its ID/text without generating an answer |
| `GET /evaluation/cases` | Select calibration/final cases and inspect expected results |
| `POST /evaluations` | Run local calibration with draft settings or local final cases with a verified frozen ID |
| `GET /evaluation/openai` | Read availability or preview the approved case, model and reservation ceiling |
| `POST /evaluation/openai` | Confirm the fixed-case OpenAI evaluation through same-origin JSON |
| `GET /evaluations/{run_id}` | Inspect actual vs expected decisions, metrics and report |

The root UI presents these views — FastAPI `/docs` helps inspect the API. Index
rebuild and configuration freeze are explicit local maintenance operations,
not extra web-admin features. The evaluator supports calibration and final
runs without feeding labels to the pipeline. Display server elapsed time
separately from browser round-trip latency — report timings per generation mode.
The server validates approved case sets and configuration IDs, not arbitrary
client file paths. Generation mode comes from the recorded configuration.
Reject conflicting overrides. Browser OpenAI access requires trusted OpenShell
transport, server-side opt-in, and explicit confirmation of the displayed
configuration. Ask discloses that the entered question and selected fictional
support excerpts can go to OpenAI. Approval applies to the displayed question,
model and reservation ceiling. The first accepted confirmation in either view
durably claims the shared reservation, including if evidence checks later lead
to abstention. The connection-check model alias remains restricted to the fixed
Evaluation case. The Ask claim contains only its originating view and Ask
saves no evaluation result. Saved evaluations are available without live credentials.

Run one API worker owning one index/client, opened and closed through application
lifespan. Serialize answer/evaluation work behind one non-queued execution slot.
Reject competing work with `409 busy`. Snapshot settings for every ask/calibration/
final run and check compatibility with the loaded index, not only on final runs.
Reject changed embedding/chunk/corpus settings until a stopped-server rebuild and
restart — never silently reuse stale vectors. Run blocking embedding/search/provider
work off the event loop so health/inspection remain responsive. Rebuild requires
the server stopped and the index closed — refuse a second owner, rather than
supporting hot swaps or concurrent local-Qdrant writers.

Evaluation is synchronous and bounded, not a background-job system. It returns a
run ID after writing an immutable report/trace — `GET /evaluations/{run_id}` reads
saved results, not job progress. Snapshot settings once at run start and cap case
count, wall time and live calls (at most one provider attempt per case, no retries).
Persist per-case failures. On a fatal error/budget stop, save a failed/incomplete
trace and release resources — never present it as a successful final evaluation.
Provider timeouts, an unavailable index and internal errors are operational errors,
not evidence-based abstentions. Use explicit error responses/outcomes — preserve
diagnostic traces without exposing provider bodies or secrets to the browser.
After client disconnect or a deadline, stop scheduling further cases, but hold
the execution slot until underlying blocking work has actually finished. A
cancelled coroutine does not kill its thread or guarantee a hard wall-time cap.
Use bounded network timeouts and never retry automatically. Test cancellation
followed by another request before treating serialization as verified.

The UI accepts a question typed by the user. **Random question** fills the same
editable box with an example. Selecting **Ask** submits to `POST /questions/ask`
for local extraction or, after confirmation, `POST /questions/ask/openai` for
OpenAI. Filling the box makes no provider request. Default to calibration cases.
Allow a separately maintained supplemental set for demos. Final-set inspection
is explicit and read-only — do not use random final cases to tune settings.
Expected answers stay in the separate inspection view, never in the answer
request. Return a clear error for an empty or unknown set. Test selection with
controlled randomness rather than flaky distribution assertions.

This is loopback-only by default. Apply input limits, provider timeouts/output
limits and safe HTML rendering. No keys in browser code or request logs. Public
deployment would require a separate access-control and abuse-prevention decision.

## Calibration and the K values

Use an editable `config/calibration.json`. Calibrate on the six supplied cases,
then explicitly freeze into a new `config/frozen/<id>.json`. Calibration runs
record a hashed copy of the current draft. A freeze refuses overwrite — final
runs require and verify the frozen configuration and matching index fingerprint.
Changing settings requires a new snapshot, not editing an old result's inputs.
Results from the first completed final evaluation must not guide further
calibration. Retain that result as the baseline. Later completed final
runs are labeled exploratory. Failed or incomplete attempts retain their
own run IDs and do not claim the baseline.

- `top_k`: number of ranked, safety-filtered chunks considered before the evidence
  threshold. Repeated chunks from one source can occupy multiple positions.
- `recall@k`: on supported cases, fraction of expected **document IDs** found in
  those top-k chunks, averaged across supported questions — deduplicate source IDs.
- `MRR@k`: reciprocal rank of the first relevant chunk within that same top-k list,
  averaged across supported questions — use zero if none is found.
- `accepted_count`: chunks retained after the threshold, from zero to top_k.
  This is not a separate tunable K. Similarity is not a probability of correctness.

Python callers can pass `top_k` to an open index.

```python
hits = index.search("How do I reset my password?", top_k=5)
```

This requests up to five raw ranked chunks from Qdrant. The default is three.
Changing the limit takes effect on the next search without rebuilding the
index. The local CLI provides rebuild and inspection commands.

The local answer pipeline reads validated settings from `config/calibration.json`
and applies `top_k` after safety filtering. It initially requests twice `top_k`,
up to the current chunk count. It doubles that request if filtering leaves too
few safe chunks and more indexed candidates are available. The score threshold
then applies to the safe top-k list. Each ask validates the active index inputs
against the corpus and MiniLM manifest before encoding the question. The trace
records the settings, algorithm versions, and index fingerprint in a
configuration snapshot. The evaluator freezes those inputs for final runs.

Record the ranking stage so metric comparisons remain meaningful. Tune threshold
and applicability together: a nearby refund document does not establish that a
different refund policy exists. Freeze chunking, embedding/revision, top_k,
threshold, applicability/safety versions, generation settings and prompt/template
version or content hash. Each run also records the exact code revision and dirty
state — retain a source fingerprint when uncommitted changes exist or Git metadata
is unavailable. Record corpus and case hashes too. Live generation needs its own
calibration and frozen snapshot.
For a generator-only comparison, hold retrieval settings fixed. The OpenAI
experiment uses the checked-in fictional corpus and selected evaluation cases.
Ask defaults to local generation, with a separately confirmed typed-question
path when OpenAI browser access is enabled. Evaluation can run the fixed case
and read saved live runs, including the separately approved CLI comparisons. Use the
[OpenAI comparison guide](../openai-comparison.md) for the operator workflow
and budget. Final questions and published reference results are
visible, so report the comparison as exploratory teaching evidence.

### Local CLI reference

Run commands from the project root in the prepared OpenShell checkout using a
POSIX shell. `ask` reads `config/calibration.json` by default. Pass
`--settings PATH` to select another settings file. Each ask checks the corpus
and model manifest against the open index. Rebuild and reopen when those inputs
change. Use `inspect` to investigate an `index_unavailable` result.

The JSON result contains status, reason, answer, citations, and a trace of the
configuration, timing, safety events, and evidence selection. Exit code `0`
covers an answer or abstention, `2` means invalid input, and `1` means citation
validation or an operational failure.

### Local answering limits

The current `config/calibration.json` holds provisional values for these
validated settings. Changing them affects subsequent questions without
rebuilding the index. The model revision and snapshot hashes are recorded
separately in `config/minilm.json`.

| Setting | Initial value | Meaning |
| --- | --- | --- |
| `top_k` | 5 | Safe ranked chunks considered before the score threshold |
| `similarity_threshold` | 0.25 | Lowest accepted cosine similarity score |
| `min_term_coverage` | 1.0 | Fraction of normalized question terms that evidence must cover |
| `context_chars` | 6000 | Total character budget for instructions, question, evidence, citations, and reserved output |
| `output_chars` | 1600 | Maximum answer length and the output space reserved in the context budget |

The CLI accepts at most 2,048 question characters. MiniLM separately limits the
encoded question to 256 WordPieces, including special tokens. Applicability
requires at least two body terms to match when a question clause has two or more
terms. Topics and numbers must match. Terms following condition markers such
as `if` and `within` must occur in the evidence body.

## Answers, safety and evaluation

Keep the supplied JSON expected sources/key facts/abstentions unchanged and
outside source code. Add supplemental test cases separately, never relabel to
increase scores. The API/UI makes both expected and actual outcomes inspectable.
Document any label disagreement instead of changing the supplied labels.

Use only accepted evidence. Separate retrieved text from system instructions.
Isolate the malicious example from safe policy paragraphs. Exclude/log chunks
containing the attack, including any overlapping copies, while retaining safe
surrounding evidence. With no safe applicable evidence, abstain without calling
a generator. Require in-answer `[document_id]` citations and reject IDs absent
from the evidence actually passed to generation. Use a small shared, deterministic
applicability gate: normalized query/evidence term and phrase overlap plus explicit
topic/condition matches, calibrated on calibration cases, never question IDs or
expected-label lookup. Record `no_evidence`, `unsafe_evidence` or `inapplicable`
when rejecting a request. This heuristic can falsely accept or reject a policy.
Test a supplemental near-topic unsupported case and report that limitation.
These checks are not general prompt injection prevention and do not prove each
answer claim is supported.

Bound chunk length against the pinned encoder's token limit, including the title.
Split long paragraphs without silently truncating them. Deterministically pack
ranked accepted chunks within the selected generation context budget, reserving
space for instructions, question, citation wrappers and output. Record passed and
omitted chunk IDs. Do not cut chunks mid-sentence or remove policy conditions.
Abstain if usable evidence cannot fit. Validate citations/faithfulness against
the post-packing context, not discarded chunks. Re-run the applicability gate on
that context if packing removed evidence it relied on. Freeze these budget rules.

The local implementation packs only complete matching paragraphs. It excludes
parts of a long paragraph split by the encoder budget and records their IDs
when they are otherwise eligible. This preserves policy qualifiers even when a
sentence in a split paragraph appears useful on its own. Whole paragraphs fit
for all ten supplied sources. The baseline uses character budgets for the
question, context and output, plus the MiniLM WordPiece query limit. Space for
the instruction template, question, citation wrappers, and output is reserved
before packing. The literal validator requires every cited output block to
match a complete passed paragraph after whitespace normalization.

The [baseline report](../../reports/evaluation_report.md) records the final
cases, scores, calibration evidence, and observed applicability failures.
Record any live evaluation in a separate reviewed report.
Keep raw runtime traces ignored — retain enough reviewed per-case evidence to
reproduce the reported result. Independently review live paraphrases — unreviewed
faithfulness stays unrated. No mandatory LLM-as-a-judge.

Use the following initial scoring rubric, fixed before final evaluation:

- **Relevance:** mean normalized literal `required_terms` coverage over supported
  cases — an abstention/error receives zero. This is a key-fact proxy, not semantic
  grading — document normalization and separately review paraphrases.
- **Faithfulness:** for answered cases, check literal support of extracted text in
  its cited passed context. Independently review live claims for support — record
  supported/unsupported/unrated per answer. A live answer is supported only if all
  substantive claims are supported. Score supported / rated answers, with
  rated / answered coverage alongside it. Exclude abstentions — do not report
  partial reviewed coverage as a complete faithfulness score.
- **Decision accuracy:** correct answer-vs-abstain decisions over all cases in the
  selected set: six for supplied calibration, 16 for supplied final evaluation.
  Errors, blocked inputs and invalid citations count as incorrect, not abstentions.
  A correct decision does not imply the answer's facts are correct.

Show each metric's eligible-case count. If its denominator is zero, report
**N/A**, not zero or a perfect score — this also applies to reviewed-answer coverage.

CI stays keyless: fast tests plus a small cached CPU real-model integration check,
including paraphrase retrieval through pinned MiniLM/Qdrant with metadata checks.
Automatic paid generation is excluded from pull-request checks. Fake-provider
tests cover generation being skipped after a failed gate, attack exclusion with
safe policy retained, fabricated citations, busy requests and operational failures.

## Proposed OpenShell environment and configuration

The project uses the OpenShell checkout at `/sandbox/mle-rag-pipeline-project`
after the accepted handover. The Mac copy remains an inactive recovery copy.
The coding agent, Python API, and local Qdrant run in the project sandbox. VS Code
connects over SSH, and the host browser uses a loopback-forwarded UI/API port.

The setup was reviewed with OpenShell 0.1.10. Check the installed version before
applying templates to another environment. Live policy and credential changes
use the trusted-host workflow in the [OpenShell guide](../openshell.md).

### Development environment layout

This shows development boundaries — the earlier flowchart shows answer processing.
Current setup and verification evidence are recorded in the OpenShell guide and Jira.

```mermaid
flowchart TB
  subgraph FLOW2[" "]
  direction TB
  subgraph MAC["Developer's Mac"]
    B["Browser: question and inspection UI"]
    IDE["VS Code"]
    MON["Optional Prometheus + Grafana"]
  end

  subgraph TRUSTED["Trusted OpenShell services — outside the workload"]
    GW["Gateway: policy and provider management"]
    KEYS["Real API keys and GitHub token"]
    PROXY["Supervisor / proxy: enforce policy and resolve placeholders"]
    KEYS -.-> GW
    GW -.->|"Policy and credential state"| PROXY
  end

  subgraph SANDBOX["OpenShell sandbox — one project checkout"]
    AGENT["Coding agent: edits and tests"]
    API["FastAPI: UI, ask and inspection endpoints"]
    RAG["RAGPipeline: retrieve, validate, answer or abstain"]
    INDEX["MiniLM + local Qdrant"]
    EVAL["Evaluation: draft or frozen settings, cases and reports"]
    AGENT -.->|"Develops"| API
    API --> RAG
    RAG --> INDEX
    API --> EVAL
    EVAL -->|"Same answer logic — no labels passed"| RAG
  end

  B <-->|"Loopback-forwarded HTTP"| API
  IDE <-->|"SSH"| AGENT
  MON -->|"Scrape /metrics through reviewed local route"| API
  RAG -->|"Live mode: placeholder credential"| PROXY
  AGENT -->|"Approved development requests"| PROXY
  PROXY -->|"Bound OpenAI route only"| AI["OpenAI API: optional live generation"]
  PROXY -->|"Scoped reads / approved Git actions"| DEV["Package hosts and project GitHub repo"]
  classDef api fill:#dbeafe,stroke:#1d4ed8,color:#172554
  classDef pipeline fill:#cffafe,stroke:#0e7490,color:#164e63
  classDef index fill:#ede9fe,stroke:#6d28d9,color:#2e1065
  classDef evaluation fill:#fce7f3,stroke:#be185d,color:#500724
  classDef openai fill:#dcfce7,stroke:#15803d,color:#14532d
  classDef control fill:#ffedd5,stroke:#c2410c,color:#431407
  classDef credential fill:#fef3c7,stroke:#a16207,color:#422006
  class API api
  class RAG pipeline
  class INDEX index
  class EVAL evaluation
  class AI openai
  class GW,PROXY control
  class KEYS credential
  classDef neutral fill:#f1f5f9,stroke:#475569,color:#0f172a
  class B,IDE,AGENT,DEV,MON neutral
  end
  subgraph L2["Legend"]
    direction LR
    L2A["API / UI"]:::api
    L2P["RAG pipeline"]:::pipeline
    L2I["Embedding / index"]:::index
    L2E["Evaluation"]:::evaluation
    L2AI["OpenAI"]:::openai
    L2C["OpenShell controls"]:::control
    L2K["Real credentials"]:::credential
    L2N["Tools / other destinations"]:::neutral
    L2A ~~~ L2P ~~~ L2I ~~~ L2E ~~~ L2AI ~~~ L2C ~~~ L2K ~~~ L2N
  end
  FLOW2 ~~~ L2
  style FLOW2 fill:transparent,stroke:transparent
  style L2 fill:transparent,stroke:transparent,font-size:10px
  classDef legend font-size:10px,padding:3px
  class L2A,L2P,L2I,L2E,L2AI,L2C,L2K,L2N legend
```

Boxes group locations/trust boundaries. Solid arrows show requests or calls.
dashed arrows show development or management, not answer data. Real credentials
are resolved on the trusted side, not handed to the agent. Baseline answering
uses the local model/index without an OpenAI call. Evaluation labels stay in the
evaluator — Grafana shows runtime behaviour, not evidence of answer correctness.

### Project configuration files

| File | Responsibility |
|---|---|
| `config/openshell/sandbox-policy.yaml` | Complete creation-time filesystem/process/network policy — review executable paths for the chosen image |
| `config/openshell/development-policy.yaml` | Complete project development policy, requiring separate review before application |
| `config/openshell/openai-profile.yaml` | Rules-only credential binding and allowed OpenAI request route — no real key |
| `config/openshell/github-profile.yaml` | Rules-only HTTPS Git access scoped to this student repository — no personal repositories |
| `config/openshell/runtime.json` | Non-secret gateway, workspace, sandbox, image and policy settings — not an OpenShell policy |
| `scripts/bootstrap-openshell.py` | Reviewed non-secret bootstrap for a new sandbox — preflight, explicit confirmation and verification |
| `docs/openshell.md` | Separate host-admin and sandbox commands, bootstrap, forwarding, verification and recovery |

Runtime values are separate from retrieval/generation settings in calibration
and frozen JSON. Cache locations and loopback forwarding are configured during
later environment preparation and handover, not accepted as bootstrap JSON fields.

Project configurations are tracked — machine-specific policy exports and
credential material are not. No passwords, keys, private host paths or copied
login caches belong in these files.

### Repeatable bootstrap for another developer

Provide a short guide and project-specific bootstrap script, not a general
provisioning framework or a collection of machine-specific commands. The developer runs reviewed setup on their trusted
host with their own OpenShell installation — do not execute an unreviewed
agent-edited script with access to host credentials.

The bootstrap should:

1. Check supported OpenShell/runtime versions, pinned image, required tools,
   target name, port availability and rendered policy paths. Offer a plan-only
   preview before any change.
2. Read the checked-in project settings, with an explicit optional local override.
   Resolve the built image tag to an immutable ID, lint the complete policy,
   show intended permissions and require confirmation
   before sandbox creation. Never silently reuse an existing sandbox or overwrite
   its policies/providers — stop on conflicts and explain recovery.
3. Create the sandbox with the reviewed policy and establish the single checkout.
   Use public access or a separately approved repo credential for a private clone.
   Never copy host login caches or forward an SSH agent. Document the explicit
   checkout handover when starting from an existing host copy.
4. Install locked dependencies and bootstrap the pinned embedding cache. Once
   the application exists, check the no-key baseline, API/index readiness and
   loopback UI forwarding — initial environment setup must not claim those passed.
5. Print the sandbox identity, UI URL and stop/reconnect instructions, never
   secret values. A rerun verifies state or stops safely — it does not recreate or
   delete resources automatically. On failure, identify resources created so
   far and leave cleanup to an explicit command.

Credential entry/attachment stays a separate trusted-host step, not a secret
prompt inside the repository bootstrap. Baseline setup must work without OpenAI
or GitHub keys where the repository is publicly readable. Test plan rendering
and failure paths without a real token — verify an actual fresh sandbox separately.

### Expected credentials

| Credential or login | When needed | Handling |
|---|---|---|
| `OPENAI_API_KEY` | Live RAG generation only — not the baseline or ordinary CI | Dedicated development key stored outside the workload — profile supplies a placeholder |
| GitHub token, e.g. `GITHUB_TOKEN` | Private repository access or approved Git/PR writes | Repository-scoped provider — exact environment name and permissions follow the chosen client — no separate PR key unless required |
| Coding-agent login | Only if running that agent inside the sandbox | Its own sign-in flow — a ChatGPT subscription login is not an OpenAI API key |
| Grafana admin password | Only if the optional monitoring stack is enabled | Local ignored secret/store — never commit a shared default password |

Public MiniLM downloads and public package reads should not require a Hugging
Face or registry token. Add neither by default. Baseline CI needs no external
service secret — automatic paid generation is not part of PR checks. OpenAI and
GitHub access still require the separate reviewed grants below.

### Permissions and credential handling

- **Files/processes:** preserve hard-required isolation and process safeguards.
  Allow the project, Python environment, explicit model/package caches and required
  temporary/device paths — do not grant the workload the host home directory or keys.
- **Packages:** allow only the verified package-manager executable to read the
  package index/files over HTTPS. Installation is not permission to publish.
- **Embeddings:** use the pinned host-staged public snapshot described below,
  without model-host grants in the sandbox. A future direct-download alternative
  requires separate review of the exact revision, files and redirect/storage hosts.
- **OpenAI:** baseline mode has no provider attachment requirement. Before live
  runs, store a dedicated development key through trusted host-side administration.
  The workload receives a placeholder. Bind it to the selected API host, route,
  method and verified application executable. The implemented transport uses
  `POST /v1/chat/completions`. Bind the profile to that route.
- **Git:** scope access to `roy-nfisch/mle-rag-pipeline-project`. Fetch/read first.
  Branch push or PR access needs an explicit reviewed grant and user instruction.
  Do not inherit the previous taxi project's provider grants or repositories.
- **Agent sign-in:** review its separate endpoints and login state. A coding-agent
  subscription login is not the RAG application's OpenAI API credential.

Review the **effective** base policy plus all attached profiles — overlapping
rules may grant more than one file suggests. Keep TLS verification and the injected
CA working. Never bypass it or place a raw key in the workload `.env`, browser,
prompt or log. A trusted supervisor/proxy resolves bound placeholders — the gateway
manages policies and provider state, rather than being the request data path.

The coding agent and app share a workload identity here. This does not isolate
the app's approved API authority from the agent: permitted calls can still spend
quota, and permitted pushes can change a repo. An agent on the host also retains its
own host-user access. If stronger separation is needed, propose a separate runtime
boundary rather than claiming that a hidden token solves it. Application request
limits are useful controls, not a hard provider-wide budget guarantee.
Placeholders can also be inherited by child processes. Send only supplied
fictional or separately reviewed non-sensitive inputs to OpenAI — respect the
corpus privacy rules instead of forwarding arbitrary user secrets or personal data.

### CPU dependencies and pinned model cache

The runtime uses Sentence Transformers, NumPy, Pydantic and local Qdrant.
FastAPI and Uvicorn serve the API. The OpenAI transport uses HTTPX directly
for bounded requests and response validation. The locked environment contains
these dependencies in `pyproject.toml` and `uv.lock`.

Use uv's explicit CPU-only PyTorch index. The previous PyPI lock included CUDA,
NVIDIA and Triton packages on Linux. Setting `device="cpu"` changes execution,
not the installed dependencies. Keep the compatible release and lock its CPU
builds. Check Python 3.13 wheels for Linux ARM64/AMD64 and macOS ARM64, without
claiming that wheel availability proves execution on every platform.

`config/minilm.json` is the source of truth for the MiniLM repository, full commit,
384 dimensions, exact file allowlist, sizes and SHA-256 checksums. Download only
Safetensors, required tokenizer/configuration files and the model card. No pickle
weights, training scripts or alternate runtimes. The weight hash comes from the
pinned upstream LFS metadata. Small-file hashes were computed after checking the
bytes against the pinned tree's Git blob IDs. These checks trust the publisher
and HTTPS metadata, not an independent security audit or signature.

Use `scripts/bootstrap/model-cache.py` to stage public files on the host without
the Hugging Face SDK or login lookup. Verify them before publishing
`storage/models/minilm/<revision>`. Reuse valid snapshots, but never silently
repair a damaged cache. Failed downloads must not publish a completed snapshot.
Use a private directory with one writer. Hash checks do not protect against
another process changing files during use. Redirects and reads are bounded,
but socket timeouts are not a hard end-to-end cancellation guarantee.

Transfer only the verified model directory, never a host environment or complete
Hugging Face cache. This avoids granting model-host access to OpenShell. Package
installation there still needs separately approved routes, including the CPU-wheel
hosts. No credential attachment is required for public model/package preparation.

Verify offline loading with CPU placement, `local_files_only=True`,
`trust_remote_code=False`, Safetensors, and `use_kernels=False`. Optional Hub
kernel replacements stay disabled for this baseline. A small finite-vector smoke
check proves the environment can encode, not that retrieval or answers are
correct. Retrieval quality remains part of the ingestion/retrieval implementation.

### Verification before calling the setup ready

1. Lint/review templates, check effective permissions and verify required isolation.
   Apply only after approval. Keep the prior configuration for recovery.
2. Verify package/model bootstrap and a repeat run from cache without live generation.
3. Use a dummy credential to check placeholder delivery and controlled replacement.
   Verify a disallowed destination/method is denied. Do not print secret values or
   treat an upstream authentication error alone as proof of successful replacement.
4. After explicit live approval, attach the real credential and start fresh app
   processes. Make one bounded OpenAI call before a separately approved evaluation.
5. Test browser/API forwarding, index inspection and absence of secrets in responses
   and logs. A policy file in Git is not evidence that these checks passed.

References: [OpenShell architecture](https://docs.nvidia.com/openshell/v0.1.10/about/architecture)
and [provider endpoint binding](https://docs.nvidia.com/openshell/v0.1.10/how-it-works/providers/profiles).

## Docker image and Compose

The application image packages the API, UI, corpus, and locked CPU dependencies.
It runs as UID 1000. Compose publishes the host port on loopback and keeps index
and report state in named volumes. The model snapshot and calibration settings
are mounted read-only. See the [container guide](../containers.md) for setup,
start/stop commands, and isolated verification.

| File | Responsibility |
|---|---|
| `Dockerfile` | Build the CPU application image from a pinned Python base and locked dependencies — package the API, UI and supplied data |
| `.dockerignore` | Exclude `.git`, `.env`, keys, local environments, caches and generated outputs from the build context |
| `compose.yaml` | Run one API/UI service, persistent local state, health check and loopback-only host port |
| `compose.monitoring.yaml` | Optional Prometheus/Grafana services — keep them out of the default baseline startup |

The image starts one non-root API worker, not a development reload server.
Baseline mode is the default and needs no OpenAI key. Load/build the pinned model
and index at an explicit bootstrap/startup stage, never on the first question.
Provide writable, non-root-compatible locations for model cache, local Qdrant
and reports — keep packaged source documents unchanged. Do not mount the whole
host home or put a real credential in an image layer/build argument.

Use the existing JSON settings/frozen snapshots — Compose controls runtime paths,
ports and explicit live opt-in, not another copy of retrieval settings. Supply
an optional local key at runtime only. This ordinary Compose mode does not provide
OpenShell placeholder protection — do not describe the two security boundaries as
equivalent. Verify container binding separately from the loopback host mapping.

**Two run options, one application:** OpenShell is the default development path
shown in the system diagram. Docker Compose is a standalone local demonstration
or verification path from the authoritative checkout, not a second development
checkout to keep in sync. Build/use a compatible workload image for the selected
OpenShell runtime during setup — do not assume the runtime image has coding tools.
Do not run Compose inside OpenShell or give the sandbox access to the host Docker
socket. Choose the active run option before startup — never let both own the same
local Qdrant directory.

Document fresh build/start/stop and non-destructive volume handling. Verify the
image as its default non-root user: health, custom/random question flow, index
inspection and report persistence. Image build/smoke checks belong in a separate
CI job — no provider credentials or paid calls are required.

### Production application services

**Proposed deployment architecture, not a production-readiness claim.** OpenShell
and the coding agent are development tools, not part of the deployed application.
This shows a small single-instance deployment using the application image.
authentication, TLS, backups and operational verification are gates before any
public launch, not services already implemented by this ADR.

```mermaid
flowchart TB
  subgraph FLOW3[" "]
  direction LR
  B["User browser"]
  ADMIN["Authorized operator"]
  subgraph DEPLOY["Deployment host — private application network"]
    EDGE["HTTPS ingress + authentication<br/>Public entry: 443"]
    API["app: FastAPI + web UI<br/>One Python worker, internal 8000"]
    LOCAL["RAG pipeline, MiniLM and Qdrant local<br/>Inside app process, not extra services"]
    STATE[("Persistent model cache, index and reports")]
    SECRET["Runtime secret store<br/>OpenAI key, outside image/Git"]
    PROM["Optional prometheus<br/>Internal 9090"]
    GRAF["Optional grafana<br/>Internal 3000"]
    EDGE -->|"Authorized application routes"| API
    API --> LOCAL
    LOCAL --> STATE
    SECRET -.->|"Server-side live credential"| API
    PROM -->|"Scrape app:8000/metrics"| API
    GRAF -->|"Query metrics"| PROM
  end
  B -->|"HTTPS"| EDGE
  ADMIN -->|"Protected admin access — no public service ports"| GRAF
  API -.->|"Live generation only: HTTPS 443"| AI["OpenAI API"]
  classDef ingress fill:#fef3c7,stroke:#a16207,color:#422006
  classDef api fill:#dbeafe,stroke:#1d4ed8,color:#172554
  classDef library fill:#cffafe,stroke:#0e7490,color:#164e63
  classDef prometheus fill:#ffedd5,stroke:#c2410c,color:#431407
  classDef grafana fill:#ede9fe,stroke:#6d28d9,color:#2e1065
  classDef openai fill:#dcfce7,stroke:#15803d,color:#14532d
  classDef secret fill:#fce7f3,stroke:#be185d,color:#500724
  classDef storage fill:#f1f5f9,stroke:#475569,color:#0f172a
  class EDGE ingress
  class API api
  class LOCAL library
  class PROM prometheus
  class GRAF grafana
  class AI openai
  class SECRET secret
  class STATE storage
  class B,ADMIN storage
  end
  subgraph L3["Legend"]
    direction LR
    L3E["HTTPS ingress"]:::ingress
    L3A["API / UI"]:::api
    L3L["In-process RAG"]:::library
    L3P["Prometheus"]:::prometheus
    L3G["Grafana"]:::grafana
    L3AI["OpenAI"]:::openai
    L3S["Secret store"]:::secret
    L3N["Storage / users"]:::storage
    L3E ~~~ L3A ~~~ L3L ~~~ L3P ~~~ L3G ~~~ L3AI ~~~ L3S ~~~ L3N
  end
  FLOW3 ~~~ L3
  style FLOW3 fill:transparent,stroke:transparent
  style L3 fill:transparent,stroke:transparent,font-size:10px
  classDef legend font-size:10px,padding:3px
  class L3E,L3A,L3L,L3P,L3G,L3AI,L3S,L3N legend
```

Solid arrows show requests
or local access — dashed arrows show credential delivery or optional live calls.
The deployment boundary groups runtime components — coloured boxes do not all
represent separate containers. Labels identify optional services.

| Component | How it runs | Proposed access |
|---|---|---|
| HTTPS ingress | Deployment entry point with authentication/TLS | Public 443 only — implementation selected before deployment |
| API and UI | One `app` container/Python worker | Internal 8000, not directly public |
| Pipeline, MiniLM, Qdrant local, evaluator | Code/libraries inside `app` | No extra containers or ports — evaluation/index/config inspection restricted to operators |
| Prometheus | Optional monitoring container | Scrapes API on private network — 9090 is not public |
| Grafana | Optional monitoring container | Internal 3000 — protected operator access only |
| OpenAI | External service, live mode only | Outbound HTTPS with a server-side credential |

Production ports are proposed internal defaults. The local development Compose
file may publish loopback ports for testing — public deployment requires the
separate reviewed ingress/access configuration above. Never expose metrics,
evaluation controls, the index or monitoring dashboards anonymously. Keep one
index owner — scaling beyond one app instance needs a separate storage decision.
Persist and back up reviewed state — bootstrap pinned model/index artifacts before
serving traffic. Package/model downloads are setup operations, not runtime services.

## Local monitoring — Prometheus and Grafana

The API exposes `GET /metrics` for Prometheus. Grafana reads that time-series
store. The Compose stack starts only when requested. See the
[monitoring guide](../monitoring.md) for the Mac commands and scrape checks.

Start with one dashboard:

- Request count and errors by route template/status.
- Server response-time histograms and latency percentiles, split by baseline/live mode.
- Answered, abstained and rejected-citation outcomes.
- Provider call counts and reservations are recorded in saved live evaluation
  reports. Provider-specific Prometheus counters and token-usage series are
  outside the current metrics implementation.

Use bounded labels only. Never label metrics with questions, answers, document
text, run IDs, user identifiers, keys or tokens. Dashboard health/latency is not
answer relevance or faithfulness — those stay in the reviewed evaluation reports.
An abstention rate alone does not distinguish correct refusals from missed answers.

The repository includes scrape configuration, a provisioned datasource and one
dashboard under `monitoring/`. The `compose.monitoring.yaml` overlay runs
Prometheus and Grafana with loopback-only host ports.
Use a reviewed loopback forward/proxy to the sandbox's metrics endpoint — verify
the actual container-to-host route because a container's localhost is not the
host's localhost. Do not solve scraping by exposing the API to the LAN, mounting
the Docker socket into OpenShell or broadly allowing sandbox-to-host access.
Provide explicit start/stop instructions and storage cleanup choices.
When using the standalone application Compose stack instead, Prometheus scrapes
the API service over its private Compose network — it needs no OpenShell forward.
Select the scrape target for the chosen run option, rather than starting a second API.

Verify that a known API request changes the expected counter and latency
histogram, and that a controlled error appears without exposing its contents.

## Proposed layout

Keep one `northstar_rag` package and one application process. The web UI calls
the `api/` package, which validates requests and owns the index lifetime. The API
calls `RAGPipeline` in `pipeline.py`. The pipeline coordinates retrieval, evidence
selection, generation, and validation through the domain components. The
pipeline can be tested without FastAPI or a browser. Add it with cited answers,
then add the API and web as their milestones need them.

The corpus and index milestone keeps typed records with the code that owns them.
Bootstrap and runtime share one standard-library snapshot validator. The local
CLI takes filesystem paths as flags. The model pin and file digests stay in
`config/minilm.json`. Schema and chunking defaults stay in code and are recorded
in the index manifest so a rebuild can detect incompatible inputs. The manifest
also records the installed NumPy, Safetensors, Sentence Transformers, Tokenizers,
PyTorch, and Transformers versions. A changed encoder stack requires a rebuild
with the server stopped, including for indexes created before this identity
was recorded. Answer traces include the resulting index identity.

```text
.
├── src/northstar_rag/
│   ├── __main__.py               # Rebuild, inspect, ask, serve, freeze and evaluate
│   ├── ingestion.py              # Documents, chunks and source loading
│   ├── model_snapshot.py         # Shared manifest and snapshot validation
│   ├── embedding.py              # Offline MiniLM token counts and embeddings
│   ├── index.py                  # Local Qdrant ownership, rebuild and search
│   ├── retrieval.py              # Search hits and retriever interface
│   ├── applicability.py          # Query terms, topics and condition matching
│   ├── settings.py               # Validated answering settings and identity
│   ├── generation.py             # Local extraction and output validation
│   ├── openai_generation.py      # Optional OpenAI transport and request limits
│   ├── pipeline_factory.py       # MiniLM and answer-pipeline construction
│   ├── pipeline.py               # Answer orchestration and guardrails
│   ├── evaluation/
│   │   ├── __init__.py           # Public evaluation entry point
│   │   ├── runner.py             # Run evaluation, verify freezes and save results
│   │   ├── models.py             # Pydantic evaluation and report contracts
│   │   ├── scoring.py            # Deterministic rubric and metric aggregation
│   │   └── storage.py            # Atomic publication of immutable records
│   ├── api/
│   │   ├── __init__.py           # Public application factory
│   │   ├── models.py             # Pydantic contracts and runtime settings
│   │   ├── runtime.py            # Index lifetime and shared execution slot
│   │   ├── routes.py             # FastAPI routes and application lifespan
│   │   ├── openai_browser.py     # Shared confirmed OpenAI attempt
│   │   └── metrics.py            # Bounded request and outcome metrics
│   └── web/                      # Small UI — calls the API
├── config/
│   ├── calibration.json          # Local answering settings
│   ├── openai-comparison.json    # OpenAI model, limits and pricing assumptions
│   ├── frozen/                   # Reviewed local and live snapshots
│   └── openshell/                # Generic reviewed template, no credentials
├── data/                         # Supplied corpus and external case JSON
├── tests/
│   ├── bootstrap/                # Sandbox bootstrap behaviour
│   ├── retrieval/                # Chunk search and real index/model checks
│   ├── answering/                # Local pipeline and fake-provider checks
│   ├── evaluation/               # Metrics, freeze and report checks
│   ├── api/                      # Routes and request/response checks
│   ├── container/                # Installed application image smoke checks
│   └── openshell/                # Scoped policy and profile template checks
├── reports/                      # Reviewed baseline/live reports
├── scripts/                      # Reviewed bootstrap and local maintenance
├── monitoring/                   # Optional Prometheus/Grafana configuration
├── Dockerfile                    # Non-root CPU application image
├── .dockerignore                 # Keep secrets and local artifacts out of builds
├── compose.yaml                  # Local API/UI, state volumes and health check
├── compose.monitoring.yaml       # Optional host-side monitoring stack
├── docs/adr/                     # This decision and later changes
└── .github/workflows/            # Lint, fast tests and real-model checks
```

Tests are grouped by subject: `tests/<subject>/test_<behaviour>.py`, for example
`tests/bootstrap/test_bootstrap.py`. Add subject folders only when tests exist.
Use registered pytest markers (`unit`, `integration`, `docker`) to select test
levels within those folders, not separate top-level folders for test levels.

## Trade-offs and review gate

The UI, CI, OpenShell and live comparison expand the assignment. Keep one process,
one vector backend, one provider and three milestone PRs — schedule the single
Grafana dashboard after the API, with explicit deferral when needed, and defer broader monitoring,
rerankers, agents, deployment and elaborate abstractions. Prefer short orchestration
and tests for observable behaviour over duplicating the reference's module count.

The design is accepted. Track milestone scope, approvals, and dependencies in
the project tracker. Plan and review each milestone before implementation, and
obtain independent review before its PR and merge. Task recommendations include
the goal, prerequisites, model, reasoning level, and proposed checks.
Docker and OpenAI remain in scope. Agree a per-run model and spending ceiling
before paid checks. Account credit is separate from that spending limit.
