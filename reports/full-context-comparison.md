# GPT‑5.4 mini with retrieval and full context

On the 16 final questions, GPT‑5.4 mini made the correct answer-or-abstain
decision in **13/16** cases with full context and **6/16** with retrieval.
Full context recovered seven supported questions. Both runs correctly
abstained on all three unsupported questions.

## What we compared

Both runs recorded the same returned model, `gpt-5.4-mini-2026-03-17`, and used
the same generation instructions and citation validation. The retrieval run
used MiniLM and Qdrant to rank paragraphs with K = 5, then applied the similarity cutoff
and applicability checks before generation. The full-context run sent one
question per request with the safe paragraphs from all ten fictional documents.
It excluded the known injection paragraph `retrieved-content-safety:2` and
kept expected answers and labels out of the request. Both full-context runs
were zero-shot. Each request contained task instructions, a question, and
policy passages, with no worked question–answer examples or retrieval K.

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

## Follow-up K sweep and full-context repeat

On 14 December 2026, we reran the [same 16 final questions](../data/evaluation/questions.json)
from revision `3a15658`. These are follow-up results on a known fixture. The
scores above remain the results of the original comparison.

| Setup | Supported questions answered | Unsupported questions correctly refused | Correct answer-or-refuse decisions | OpenAI calls |
| --- | ---: | ---: | ---: | ---: |
| Local, `k=3` | 4/13 | 3/3 | 7/16 | 0 |
| Local, `k=4` | 4/13 | 3/3 | 7/16 | 0 |
| Local, `k=5` | 4/13 | 3/3 | 7/16 | 0 |
| OpenAI, full context repeat | 12/13 | 3/3 | 15/16 | 16 |

For Local, we rebuilt the index with the pinned MiniLM snapshot, used
`config/calibration.json`, and changed only `top_k`. All three settings
returned the same answers and citations. They answered q03 (invoice details),
q04 (a lost authenticator), q07 (HTTP 429), and q15 (unexpected absence).
The other nine supported questions stopped at the applicability check at
`k=5`. In the earlier retrieval audit above, the required passages for those
nine were already in the top five and cleared the similarity cutoff.

A separate offline check held the retrieved passages and scores fixed. A
small change to how the check reads “how quickly … expire” let the first-ranked
password-reset paragraph through. Local returned **20 minutes**, and the other
26 outcomes stayed the same across calibration, final, supplemental, and
additional expiry questions. A broader relaxation recovered more answers but
incorrectly answered the supplemental question about organization-level API
limits. The tests identify wording in the applicability check as the cause of
the password-reset refusal. The other cases need their own checks before
changing the default behavior.

The OpenAI repeat sent each question with the same **21 safe paragraphs** from
all ten fictional documents. It excluded `retrieved-content-safety:2` and kept
expected answers out of the prompt. It skipped MiniLM, similarity filtering,
and the applicability check. The model was `gpt-5.4-mini-2026-03-17`. It used
18,731 input tokens and 501 output tokens. The app reserved $0.162989 against a
$0.17 run ceiling.

OpenAI answered q10 (instructions in retrieved documents) and q13 (passport
scans in chat) on the repeat after refusing them in the earlier full-context
run. It still refused q09 (authentication tokens in a model prompt). The 13/16
and 15/16 scores are two observations. They are too few to say which score is
typical or to explain why the answers changed. All 12
returned answers cited their expected sources. The table scores answer versus
refusal and does not give a new faithfulness score. The comparison with Local
changes the evidence and generator together, so it cannot isolate the effect
of the applicability check across the full set.


## GPT-6.2 Sol full-context run

We ran GPT-6.2 Sol once on the same 16 final questions and 21 safe paragraphs
as the GPT-5.4 mini repeat. We used the same zero-shot instructions and
1,024 completion-token limit, skipped MiniLM and the applicability check, and
kept expected answers out of the requests.

| Full-context run | Supported questions answered | Unsupported questions correctly refused | Correct decisions | OpenAI calls |
| --- | ---: | ---: | ---: | ---: |
| GPT-5.4 mini, original | 10/13 | 3/3 | 13/16 | 16 |
| GPT-5.4 mini, repeat | 12/13 | 3/3 | 15/16 | 16 |
| GPT-6.2 Sol | 13/13 | 3/3 | 16/16 | 16 |

Sol answered q09, which both mini runs refused. It said to keep authentication
tokens out of model prompts, including when debugging support requests. All
13 answers passed the citation format and source-ID check. For q13, Sol gave
the correct passport guidance and cited `account-mfa`, one of the two expected
sources. The 16/16 score covers answer-or-refuse decisions. It does not
establish full citation coverage or a typical score for Sol.

The provider reported `gpt-6.2-sol`. The app reserved $0.401818 under the
approved $0.41 ceiling.

### Token use

| Component | Per question | Across 16 questions |
| --- | ---: | ---: |
| Policy passages with source IDs (estimate) | 1,061 | 16,976 |
| Question text (estimate) | 11.7 average (8–16) | 187 |
| Instructions and message formatting (input remainder) | 98 average | 1,568 |
| Total input (API count) | 1,170.7 average | 18,731 |
| Total output, including refusals (API count) | 66.4 average | 1,062 |

The 21 policy passages alone were about 829 tokens per request. Adding source
IDs and the evidence JSON brought that to about 1,061. The 13 visible cited
answers contained about 1,005 tokens in total. The API reports combined input
and output totals. We estimated the component counts from the exact request
and answer text with OpenAI's [`o200k_base` tokenizer](https://developers.openai.com/cookbook/examples/how_to_count_tokens_with_tiktoken).
