# OpenAI comparison

GPT-5.4 mini and the [local baseline](evaluation_report.md) produced the same
decisions on all 16 final questions. Each answered three of 13 supported
questions and correctly abstained on all three unsupported questions. GPT-5.4
mini gave shorter answers on the three it answered. The other ten supported
questions stopped at the applicability check before generation.

## Setup and provenance

- Calibration run `98a11064bdd24eed9b6692ae67b30cec`, all six cases completed.
- Final run `19ff602117c541e98829dabbce849bf4`, all 16 cases completed.
- We requested `gpt-5.4-mini`. OpenAI reported `gpt-5.4-mini-2026-03-17` in
  both runs. The [frozen settings](../config/frozen/openai/ff02ec10b134589fa01b7fea2eef9df2dc43fdbfc5dd4945249df1ff7f448241.json)
  store the requested alias. OpenAI can change what an alias resolves to.
- The corpus, MiniLM index, retrieval limits, and applicability checks were
  fixed. Comparing the final traces showed identical safe rankings, passed
  evidence, and safety events for each question. Only the generation path
  changed in this comparison.
- Live prompt SHA-256 `9f802c4b2511d3ae6c49b022b56c1d2f7560f9a338875dcfe7ba62fb4e8441ff`.
  Final fixture SHA-256 `6804651ab03693043ba5d000e1ae21d778c8d9994db9930d0fecbd4fb2b56770`.
  At-run source SHA-256 `3c49966210f36f496ed73fa479f78b45bc54c195385df90976bc43bccafbee30`.
  The trace records base commit `b1ae1be` with working-tree changes.

This was an exploratory teaching comparison using visible final questions.
The raw traces stay in the local report store and can be opened by run ID
in the [Evaluation view](../docs/evaluation.md#open-a-saved-run).

## Final results

| Metric | Local baseline | GPT-5.4 mini |
| --- | ---: | ---: |
| Recall@5 over supported cases | 13/13 | 13/13 |
| MRR@5 over supported cases | 0.9615 (n=13) | 0.9615 (n=13) |
| Mean required-term coverage | 0.2308 (n=13) | 0.2308 (n=13) |
| Correct answer-or-abstain decisions | 6/16 | 6/16 |
| Faithfulness | 3/3 literal extracts supported | 3/3 answers supported in separate claim review |
| Faithfulness review coverage | 3/3 answers | 3/3 answers |

See the [baseline rubric](evaluation_report.md#scores) for retrieval, relevance,
and decision scoring. For the live review, every substantive claim in an answer
had to follow from its cited, passed passage. The raw live trace still reports
faithfulness as unrated. The separate review below leaves the trace intact.

Of the three supported calibration questions that reached generation, mini
answered all three. Its answer to the lost-authenticator question omitted
identity verification even though the cited passage required it. Calibration
required-term coverage dropped to 0.8333 from the baseline’s 1.0, while both
made the right answer-or-abstain decision on all six calibration questions.

## Review of the live answers

Codex reviewed the substantive claims separately from the GPT-5.4 mini
generation. All six answers drew their claims from the cited passages.
The calibration omission matters for completeness even though the claims
the answer did make were supported.

| Case | Cited passage | Claim review |
| --- | --- | --- |
| cal01 | `billing-refunds:1` | Supported. The invoice number, both references, and the 30-calendar-day deadline appear in the passage. |
| cal02 | `account-mfa:1` | Supported claims about the registered email and describing the lost device. The answer omits identity verification. |
| cal03 | `technical-api-limits:2` | Supported. The passage recommends exponential backoff and explains the effect of immediate retries. |
| q03 | `invoice-corrections:1` | Supported. Finance can correct the legal name. The request needs the invoice number and exact replacement legal details. |
| q04 | `account-mfa:1` | Supported. The answer includes the registered email, lost-device details, and identity verification before reset. |
| q15 | `programme-attendance:1` | Supported. The answer says to submit the reason and gives the next-working-day deadline for an unexpected absence. |

On q05, both pipelines found the paragraph about the password reset link’s
20-minute expiry but abstained because the applicability check rejected the
wording. On q10, both filtered the supplied injection and still abstained
because the safe policy paragraph failed applicability. These cases stayed
outside the generator’s reach.

## Latency and reservations

Across the three final questions each pipeline answered, median pipeline
time was **0.090 s** for local extraction and **1.201 s** for mini. Median
provider generation time for those three live answers was **1.112 s**.
These timings describe the recorded runs. They come from separate sessions.

The six successful provider calls reserved **$0.036615** locally
($0.018331 in calibration and $0.018284 in final). With $0.018342 reserved
for the three earlier failed dated-ID attempts, the comparison work reserved
**$0.054957** of the approved $0.50. Reservations estimate cost from request
limits and rates. The traces do not establish the billed amount.
