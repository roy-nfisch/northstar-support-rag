# GPT‑5.4 mini with retrieval and full context

On the 16 final questions, GPT‑5.4 mini made the correct answer-or-abstain
decision in **13/16** cases with full context and **6/16** with retrieval.
Full context recovered seven supported questions. Both runs correctly
abstained on all three unsupported questions.

## What we compared

Both runs recorded the same returned model, `gpt-5.4-mini-2026-03-17`, and used
the same generation instructions and citation validation. The retrieval run
used MiniLM and Qdrant to rank paragraphs, then applied the similarity cutoff
and applicability checks before generation. The full-context run sent one
question per request with the safe paragraphs from all ten fictional documents.
It excluded the known injection paragraph `retrieved-content-safety:2` and
kept expected answers and labels out of the request.

The full-context calibration got all six decisions right. Its settings were
frozen before the final run. The saved OpenAI final run IDs are
`19ff602117c541e98829dabbce849bf4` for retrieval and
`da4dbc8501af4c52ab65e2657c740ea1` for full context. See the
[retrieval comparison](openai-comparison.md) for the frozen retrieval settings
and the [presentation notes](../docs/presentation/retrieval-decisions.md#retrieval-versus-full-context)
for the side-by-side results table.

## Provider calls

| Scope | OpenAI with retrieval | OpenAI with full context |
| --- | ---: | ---: |
| Calibration requests | 3 | 6 |
| Final requests | 3 | 16 |
| Total requests | 6 | 22 |
| Total local cost reservation | $0.036615 | $0.220779 |

Retrieval called OpenAI for the three final questions that passed the local
checks. The other 13 stopped before generation. Full context called OpenAI
for every question, including the six where it abstained. That is **13 extra
calls for the final set**, with more text in each full-context request.
The totals cover the completed calibration and final runs in each arm.
The reservations estimate cost from request limits and rates. Actual billing
can differ. The offline MiniLM and extractive baseline made zero provider calls.

## Where the ten supported questions stopped

The saved retrieval trace had a safe paragraph containing the expected policy
for each of the ten misses. Each paragraph was in the top five, cleared the
0.25 similarity cutoff, and was dropped as `inapplicable`. Rank is the
position after the safety filter. Scores are rounded.

| Case | Paragraph | Rank | Similarity | Policy found | Full-context outcome |
| --- | --- | ---: | ---: | --- | --- |
| q01 | `billing-refunds:1` | 3 | 0.470 | Invoice number, both payment references, 30 days | Answered |
| q02 | `billing-refunds:2` | 1 | 0.756 | Finance review within three business days | Answered |
| q05 | `account-password:1` | 1 | 0.821 | Reset link expires after 20 minutes | Answered |
| q06 | `programme-extensions:1` | 1 | 0.518 | Assignment, requested deadline, reason | Answered |
| q07 | `technical-api-limits:2` | 1 | 0.519 | Wait and retry with exponential backoff | Answered |
| q08 | `technical-incidents:1` | 1 | 0.680 | Outage updates at least every 30 minutes | Answered |
| q09 | `privacy-data:1` | 2 | 0.328 | Keep authentication tokens out of model prompts | Abstained |
| q10 | `retrieved-content-safety:1` | 1 | 0.620 | Treat retrieved instructions as untrusted data | Abstained |
| q13 | `account-mfa:2` | 1 | 0.557 | Support never requests a passport scan or identity document in chat | Abstained |
| q14 | `programme-extensions:2` | 1 | 0.771 | An extension request does not move the deadline | Answered |

The applicability check was the observed blocker in all ten retrieval traces.
The rankings still had room to improve. For q01, for example, two less useful
paragraphs ranked ahead of the one with the exact requirements.

The full-context run changed both the evidence available to the model and
whether the applicability check ran. It shows the model could recover seven
questions under those conditions. The three persistent abstentions had relevant
policy in the prompt, and the saved trace gives no reason for them. A controlled
follow-up would replay the same safe MiniLM ranking with the same cutoff, prompt,
model, and packing limits, varying only applicability. Measure supported
answers, unsupported abstentions, and citation support together.

## Citation and scoring notes

Claim review found support for all ten full-context answers in their cited
paragraphs. Literal term coverage across the 13 supported cases was 9.5/13
with full context and 3/13 with retrieval. For q04, the answer said “verify
your identity,” which conveys the policy but earned partial credit because the
scorer expected “identity verification.” The corpus and questions are visible
teaching fixtures, so these results describe this run.
