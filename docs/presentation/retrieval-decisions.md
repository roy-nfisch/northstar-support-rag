# Retrieval decisions for the presentation

## Paragraphs as retrieval units

Show the two refund paragraphs side by side. One keeps eligibility, the
required references, and the deadline together. The other answers how long
processing takes. Both can come from the same document while answering
different questions.

The pinned MiniLM tokenizer measured 33–58 WordPieces per title-plus-paragraph
input, including special tokens. That gave us room to keep these paragraphs
whole. Use index inspection to point out the source ID, paragraph number, and
part number that identify each chunk.

## A source hit can miss the evidence

During an offline MiniLM and local Qdrant design probe, we asked:

> Both card debits went through for a single bill. What details should I send finance?

| Rank | Source | Paragraph | Content |
| --- | --- | --- | --- |
| 1 | `billing-refunds` | 3 | Escalation for unrelated requests |
| 2 | `billing-refunds` | 2 | Refund processing timeline |
| 3 | `invoice-corrections` | 2 | Invoice-correction guidance |

The first paragraph of `billing-refunds`, which asks for the invoice number and
both payment references within 30 calendar days, was absent from the top three.
A test that only matched the document ID would have passed. For a slide, show
the ranked paragraphs next to the missing evidence and explain why the CI smoke
test asserts a particular evidence-bearing paragraph. This was a design probe,
with no evaluation score or threshold inferred from it.

## Validate the replacement before switching

A rebuild writes a fresh local Qdrant directory, closes and reopens it, checks the
stored chunks and their metadata, then switches the active pointer. If the rebuild
fails, the previous index stays available for its original inputs. One project
lock covers both access to the active index and publication of a replacement.

## Local answering

A live demo can show how the app copies a whole policy paragraph, keeps its
conditions with the answer, and cites the source. Open the trace to see why
another plausible passage was skipped. The [ADR](../adr/001-rag-pipeline.md#local-answering-limits)
has the exact evidence and answer limits.

## Guardrails along the answer path

For the presentation, show where each check runs and what happens when it fails.
The pipeline checks the question, selects usable evidence, and validates the
finished answer. A failed evidence check stops generation. An operational error
has its own outcome so we can diagnose it separately.

```mermaid
flowchart TD
    Q[Question] --> I[Check input size and index freshness]
    I --> R[Retrieve candidate paragraphs]
    R --> S[Remove known attack patterns]
    S --> A[Check similarity and policy conditions]
    A --> B[Fit whole paragraphs and recheck support]
    B --> G[Copy evidence with source citations]
    G --> V[Validate output size, citations, and copied text]
    V --> Y[Return cited answer]
    S --> N[Abstain if usable evidence is insufficient]
    A --> N
    B --> N
    I --> E[Report invalid input or an operational error]
    V --> F[Reject invalid output]

    classDef checks fill:#cffafe,stroke:#0891b2,color:#164e63
    classDef success fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef abstention fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef error fill:#fee2e2,stroke:#dc2626,color:#7f1d1d
    class I,R,S,A,B,G,V checks
    class Y success
    class N abstention
    class E,F error
```

### Examples to show

| Example | What to show the audience |
| --- | --- |
| Ask which references are needed for a duplicate charge | The full paragraph, its 30-day condition, and `[billing-refunds]` |
| Ask whether the API limit applies per organization | An `inapplicable` abstention because the source defines a limit per API key |
| Test retrieval containing the supplied attack and safe evidence | The filtered chunk ID in `safety_events`, plus safe evidence retained for answering |
| Test a generator that returns an unknown citation | An `invalid_citation` result with the answer suppressed |

The first two examples run through the local CLI. The latter two use controlled
fixtures in the [answering tests](../../tests/answering/test_pipeline.py). When
presenting them, identify which evidence came from a real index and which came
from a test fixture. Show `status`, `reason`, and the evidence decisions from
the trace alongside the answer.

The checks have limits. Pattern matching can miss a newly worded attack, and
lexical matching can accept the wrong meaning or reject a useful paraphrase.
Copying and citation checks establish literal support in the selected evidence.

## Frozen offline baseline

Use the [baseline report](../../reports/evaluation_report.md) as the source
for these slides. It covers the [project evaluation requirements](../../project-description.md#5-evaluation-report).

1. **How we picked the settings.** Show the
   [calibration table](../../reports/evaluation_report.md#how-we-chose-the-settings).
   Explain when we froze the settings and why raising the threshold can
   remove a useful paragraph.
2. **What the results mean.** Put source recall and answer-or-abstain
   accuracy side by side from the [score table](../../reports/evaluation_report.md#scores).
   Explain what each score counts and show how many answered cases were rated
   when discussing faithfulness.
3. **Where the pipeline stopped.** Open q05 in the saved Evaluation view
   where the original trace is available. If you have a fresh checkout, use
   the run ID from a [replay](../evaluation.md#open-a-saved-run). Show the
   password-reset paragraph and the abstention in the same trace.
   Walk through q01 from the [failure analysis](../../reports/evaluation_report.md#two-failures-to-inspect),
   then close with the [three priorities](../../reports/evaluation_report.md#what-to-improve-first).

### What we fixed after the baseline

Use q05 to explain the answer-quality finding. The app found the passage
with the reset-link expiry, then its wording check ruled out the answer.
Handling paraphrases while preserving policy conditions is the next
answer-quality improvement. See the [failure analysis](../../reports/evaluation_report.md#two-failures-to-inspect).

The evaluation implementation supports recovery from interrupted runs.

- **Baseline.** Only a completed final run can claim the baseline. A
  cancelled first attempt stays available under its own run ID.
- **Timeout trace.** If setup fails after the request times out, the API can
  still return the saved failure when you look it up by run ID.
- **Browser recovery.** The Evaluation view fills in **Saved run ID** after
  a timeout. Select **Load run** when the worker finishes.

If showing timeout recovery, use a test run so the audience can also open the
original baseline. See the [saved-run workflow](../evaluation.md#open-a-saved-run).

## From local MiniLM to OpenAI

![Correct decisions out of 16. Frozen Local baseline 6, Local with targeted wording 7, and GPT-5.4 mini with retrieval 6, all at K = 5. The GPT-5.4 mini full-context runs scored 13 and 15. GPT-6.2 Sol scored 16 on one full-context run.](minilm-to-openai.svg)

The [chart](minilm-to-openai.svg) keeps the original scores and shows the
full-context repeat separately. The frozen Local baseline and original OpenAI
retrieval run each used K = 5. The wording update moved Local from 6/16 to
7/16 by recovering the HTTP 429 answer. Both Local runs used K = 5 and
retrieved the same passage. The question said “after receiving an HTTP 429
response” and the policy said “Clients receiving 429 should wait and retry
using exponential backoff.” The frozen check required “response.” The updated
check normalized the question phrase to `receive 429` and checked that the
same policy sentence linked that exact status to the retry action. In a
separate follow-up, we held the wording fixed and tried K = 3, 4, and 5.
The answers stayed the same.

**What blocked the password-reset answer?** MiniLM ranked the right paragraph
first. It cleared the similarity cutoff, then the applicability check rejected
it. A temporary wording change recovered the **20-minute** answer with the
same ranking and left the other 26 test outcomes unchanged. Show the trace
and the recovered answer together. The test identified which check blocked
this answer. It did not establish that removing the check is safe for every
question. [Follow-up results](../../reports/full-context-comparison.md#follow-up-k-sweep-and-full-context-repeat)

## Retrieval versus full context

This table shows the original GPT‑5.4 mini comparison on the 16 final
questions. The later full-context repeat answered 12 of 13 supported questions
and correctly refused all three unsupported questions, for 15/16 correct
decisions. It sent each question with 21 safe paragraphs and used 16 calls.
Both full-context runs used zero-shot prompts, with task instructions, one
question, and policy passages. There were no worked question–answer examples.
They skipped MiniLM and the applicability check, so retrieval K did not apply.

**What to say on the slide:** “We observed 13/16 on the original full-context
run and 15/16 on the repeat. The repeat answered two more supported questions.
Two runs are too few to say which score is typical or why the answers changed.”

**GPT-6.2 Sol:** With the same questions and passages, it scored **16/16** on
answer-or-refuse decisions. It answered the authentication-token question that
both GPT-5.4 mini runs refused. Present this as one observed run. In the
passport question, Sol gave the right instruction but cited one of the two
expected sources. [Sol result and citation notes](../../reports/full-context-comparison.md#gpt-62-sol-full-context-run)

| Final evaluation | OpenAI with retrieval | OpenAI with full context |
|---|---:|---:|
| Supported questions answered | 3/13 | **10/13** |
| Unsupported questions correctly abstained on | 3/3 | 3/3 |
| Answers supported in separate review of the cited evidence | 3/3 | 10/10 |
| Provider calls | 3 | 16 |

- Explain the extra calls. Retrieval asked OpenAI only after the local evidence
  checks passed. Full context sent every question with safe evidence from all ten
  documents, even when the model eventually abstained.
- Show q05. MiniLM ranked the paragraph with the 20-minute password reset
  expiry first. The applicability check dropped it before generation. The
  same pattern held for all ten missed supported questions.
- Close with the trade-off. Full context recovered seven answers with 13 extra
  final calls. To isolate the effect of the applicability check on generated
  answers, keep retrieval fixed and vary that check alone.

See the [full-context report](../../reports/full-context-comparison.md) for the
per-question trace audit, request totals and citation review.
