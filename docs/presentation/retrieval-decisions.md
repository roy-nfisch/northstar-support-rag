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
