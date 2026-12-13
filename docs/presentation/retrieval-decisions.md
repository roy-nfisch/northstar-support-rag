# Retrieval decisions for the presentation

## Paragraphs as retrieval units

The ten support sources contain 22 body paragraphs. The pinned MiniLM tokenizer
measured 33–58 WordPieces per title-plus-paragraph input, including special
tokens. We started with one paragraph per chunk and zero overlap. In the refunds
source, eligibility for duplicate-payment refunds, required references, and the
30-day deadline stay together. The next paragraph contains the processing
timeline and can be retrieved separately.

The model accepts at most 256 WordPieces. The chunker checks the whole encoder
input, keeps sentences intact when they fit, and falls back to word or character
boundaries for unusually long input. Source title, document ID, paragraph number,
and part number make splits visible in index inspection.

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

`config/calibration.json` controls how much evidence we consider, how strict
matching is, and how long the answer can be. Keeping these settings in one file
lets us compare changes and record which settings produced each answer. The
separate `data/evaluation/calibration.json` contains practice questions for
checking those choices.

For each question, we search the index, remove passages matching the known
attack, and consider the first five safe chunks. We keep chunks scoring at
least `0.25`, then check whether their words, topic, numbers, and conditions
match the question. A question with several parts needs evidence for each part.
That score measures similarity. It does not tell us how likely an answer is to
be correct.

We copy complete paragraphs that fit the answer budget and add source citations.
If there is too little relevant evidence, including after fitting it into the
budget, we abstain. A final check confirms that the copied text belongs to its
cited evidence and that every citation names an available source. The trace
records what we used or skipped and why. Longer custom paragraphs that had to
be split for MiniLM are excluded from answers to keep policy conditions together.

This is a cautious starting point. The word matcher can miss a good paraphrase
or accept a misleading match. The attack filter can miss new wording or flag a
harmless quotation. During development, the six practice questions produced
three cited answers and three abstentions as expected. We still need systematic
calibration and evaluation in NFISCH-45.

See the [ADR](../adr/001-rag-pipeline.md#local-answering-limits) for exact limits.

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

| Check | What it protects | Implementation |
| --- | --- | --- |
| Question size and index freshness | Keeps work bounded and detects changed corpus or model inputs | [`RAGPipeline._prepare_retrieval`](../../src/northstar_rag/pipeline.py) |
| Known attack patterns | Excludes the supplied malicious instruction and recognizable fragments, retaining safe surrounding paragraphs | [`contains_unsafe_content`](../../src/northstar_rag/generation.py) |
| Similarity and applicability | Requires evidence for the question's terms, topic, numbers, and conditions | [`matching_evidence`](../../src/northstar_rag/applicability.py) |
| Evidence and output budgets | Preserves complete paragraphs and checks that the remaining evidence still supports the question | [`_prepare_evidence`](../../src/northstar_rag/pipeline.py) |
| Citations and literal support | Rejects unknown source IDs and output text absent from its cited evidence | [`validate_answer`](../../src/northstar_rag/generation.py) |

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
The evaluation milestone will measure answer relevance and abstention decisions.
