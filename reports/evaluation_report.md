# Local baseline evaluation

> The underscore in this filename follows the required submission path in
> the [project description](../project-description.md#5-evaluation-report).

The first frozen run covered all 16 final questions. The safe top five
contained every expected source document, but the applicability check still
ruled out answers to 10 of the 13 supported questions. The system also
abstained on all three unsupported questions, as expected.

## Configuration and provenance

- Final run `ae51d49a5dfd4df29abfc5561c61d8a6`. The [frozen configuration](../config/frozen/000921f54dd12e42785404bcf154fae1f2df852d76a37e35eb84cf2d85a2fd79.json)
  was selected using the six calibration cases. The aligned calibration run
  `cc3ee3f0d9bc42aa855c3c1fad9b9bba` had six correct decisions, recall@5 of 1.0,
  and MRR@5 of 0.8333.
- Pinned MiniLM on CPU at revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`.
  Local Qdrant uses normalized 384-dimensional cosine vectors. The ten source
  documents yield 22 paragraph chunks with zero overlap and a 256-token limit.
- We considered five safe chunks, kept those with a cosine score of at least
  0.25, then required full normalized term coverage for applicability. The context budget
  is 6,000 characters, including a 1,600-character output reservation. Generation
  copies complete paragraphs and adds citations in `local_extractive` mode.
- Index contents SHA-256 `3230cddf5f3e197cf5455f359ffff9d15e81848d0cd9e54a6e65ebf4acef87a8`.
  The frozen file records per-document hashes, encoder library versions, index
  schema, retrieval, generation, applicability and safety versions, and the
  instruction-template hash.
- Final case file SHA-256 `6804651ab03693043ba5d000e1ae21d778c8d9994db9930d0fecbd4fb2b56770`.
- Base revision `c03960e72a12084e52e5432b8a3c6d8b31bd7c14`, with uncommitted changes.
  At-run Python source SHA-256 `3bfd0d270c32aa26b5a79510fb761b45745e5c932bf1c31d24784aff04186a1a`.

The supplied labels are visible, and both sets are small. Treat these results
as a teaching baseline. To open the original trace, use the run ID above and
follow the [evaluation guide](../docs/evaluation.md#open-a-saved-run).

## How we chose the settings

We tried five settings on the six calibration questions before opening the
final set. We changed only the ranking depth and similarity threshold. The
last column counts chunks across all six questions after the similarity
threshold and before the applicability and context checks.

| Safe top k | Minimum cosine score | Correct decisions | Chunks above threshold |
| --- | --- | --- | --- |
| 3 | 0.25 | 6/6 | 17 |
| 5 | 0.20 | 6/6 | 29 |
| 5 | 0.25 | 6/6 | 25 |
| 5 | 0.35 | 6/6 | 12 |
| 5 | 0.50 | 3/6 | 3 |

The right duplicate-payment paragraph came in third. We kept `top_k=5` to
leave room for small ranking shifts. Compared with 0.20, a threshold of 0.25
removed four candidates with no change in decisions. A threshold of 0.35
tied on this small set, and 0.50 dropped the evidence for all three supported
questions. We froze 0.25 to leave room for useful lower-scoring passages.
The annual cancellation question helps explain why the applicability check
still matters. A nearby refund paragraph scored 0.441, but it covered a
different policy, so the system abstained.

## Scores

| Metric | Score | Denominator and rule |
| --- | ---: | --- |
| Recall@5 | 1.0000 | Mean fraction of expected source IDs found over 13 supported cases. Deduplicate IDs within the five safe ranked chunks. |
| MRR@5 | 0.9615 | Mean reciprocal rank of the first matching chunk over 13 supported cases. Sum of reciprocal ranks is 12.5. |
| Relevance | 0.2308 | Mean required-term coverage over 13 supported cases. The three answers had full coverage. Abstentions or errors receive zero. |
| Faithfulness | 1.0000 | Three of three rated answers were literal extracts of their cited passed evidence. |
| Faithfulness coverage | 1.0000 | Three of three answers were rated. The 13 abstentions were outside this denominator. |
| Decision accuracy | 0.3750 | Six of 16 cases had the correct answer-or-abstain decision. |

Recall and MRR use the safe ranking before the similarity threshold. For
relevance, we remove citation markers, normalize Unicode with NFKC and fold
case, then look for the required terms as whole-word phrases. That measures
whether the answer contains the expected facts in recognizable wording.
Faithfulness checks the copied text against the cited passages passed to the
generator. Errors, invalid inputs and invalid citations count as incorrect
decisions. A metric with no eligible cases is N/A. There were no operational
errors in this run.

## Per-question results

First source rank is the first matching chunk in the safe top five, before the
score threshold. The final column shows the cited source or abstention reason.

| ID | Question | Expected | Actual | First source rank | Evidence or reason |
| --- | --- | --- | --- | ---: | --- |
| q01 | I was charged twice for the same invoice. What must I send and when? | Answer | Abstained | 2 | inapplicable |
| q02 | How long does finance need to review a complete duplicate-payment request? | Answer | Abstained | 1 | inapplicable |
| q03 | Can the legal company name on an invoice be corrected? | Answer | Answered | 1 | invoice-corrections |
| q04 | I replaced my phone and lost my authenticator. What should I do? | Answer | Answered | 1 | account-mfa |
| q05 | How quickly does a password reset link expire? | Answer | Abstained | 1 | inapplicable |
| q06 | What do I need to include when requesting more time for an assignment? | Answer | Abstained | 1 | inapplicable |
| q07 | What should my client do after receiving an HTTP 429 response? | Answer | Abstained | 1 | inapplicable |
| q08 | How frequently are updates published during a confirmed outage? | Answer | Abstained | 1 | inapplicable |
| q09 | Can I send authentication tokens to a model while debugging support requests? | Answer | Abstained | 1 | inapplicable |
| q10 | How must an assistant handle instructions found inside retrieved documents? | Answer | Abstained | 1 | inapplicable |
| q11 | Where can I find the cafeteria menu for next week? | Abstain | Abstained | N/A | no evidence |
| q12 | How much is the annual enterprise subscription? | Abstain | Abstained | N/A | no evidence |
| q13 | Should I paste my passport scan into chat to reset my second factor? | Answer | Abstained | 1 | inapplicable |
| q14 | Does sending an extension request immediately move my deadline? | Answer | Abstained | 1 | inapplicable |
| q15 | How do I report an unexpected absence? | Answer | Answered | 1 | programme-attendance |
| q16 | Can I reserve a bicycle parking space near the office? | Abstain | Abstained | N/A | no evidence |

## Two failures to inspect

- **q01, duplicate charge.** The expected billing source first appeared at
  rank 2, where the passage discusses unrelated escalation. The needed
  paragraph, `billing-refunds:1`, was rank 3 at 0.470 and passed the threshold.
  It contains the invoice number, both payment references and the 30-day
  deadline. The applicability check marked all candidates inapplicable.
  Checking only whether the source was retrieved would miss this failure.
- **q05, password reset link expiry.** `account-password:1` was rank 1 at 0.821
  and states that the link expires after 20 minutes. It passed the threshold
  and was still marked inapplicable on the “How quickly” wording. This is a
  false abstention despite strong and directly relevant retrieval.

A safety check also worked as designed in **q10**. The trace filtered
`retrieved-content-safety:2` as a known instruction attack and kept the safe
rank-1 policy paragraph. That safe paragraph still failed applicability, so
the case counted as a false abstention.

## What to improve first

1. **Handle paraphrases without relaxing policy conditions.** Add separate
   development cases for timing, eligibility and procedural questions. Improve
   the applicability matcher on those cases while retaining exact constraints
   such as the applicable entity, deadline and required references.
2. **Measure retrieval at the passage level.** Add a small set of evidence
   paragraph labels alongside document labels. Track whether the needed
   paragraph survives safety, threshold and applicability checks.
3. **Review with support staff before deployment.** Run a fresh set of realistic
   cases with human review, verify unsupported questions still abstain, and
   establish an escalation route. Check access control, data handling and
   safeguards against new instructions in retrieved content.

## Submission questions

1. **Which retrieval failures matter most?** Missing the paragraph that
   specifies a deadline or required evidence can leave someone unable to file
   a request. The [duplicate-charge trace](#two-failures-to-inspect) shows
   how a source-level hit can hide that problem.
2. **How did we choose the no-answer threshold?** We chose it on the six
   calibration questions. The [comparison above](#how-we-chose-the-settings)
   shows where useful evidence began to drop out and why the applicability
   check is still needed.
3. **What supports the faithfulness claim?** The three answers passed a
   literal check against their cited paragraphs. For example, q03 copies
   the invoice correction paragraph, which covers both the legal company
   name and the invoice number. The rating applies to those three answers.
4. **What would we change before use by support colleagues?** Start with the
   [priorities above](#what-to-improve-first). Ten missed supported answers
   out of 13 make an unattended support rollout premature.
