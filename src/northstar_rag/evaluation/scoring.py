"""Deterministic scoring of external labels against completed pipeline traces."""

import re
import unicodedata
from collections.abc import Sequence

from ..generation import validate_answer
from ..pipeline import Answer, AnswerStatus
from ..settings import LIVE_MODE
from .models import CaseResult, CaseScores, EvaluationCase, Metric, Metrics


def _words(text: str) -> str:
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())
    return " " + " ".join(words) + " "


def score_case(case: EvaluationCase, actual: Answer, top_k: int) -> CaseScores:
    """Score one answer against its labels and recorded evidence."""
    answered = actual.status == AnswerStatus.ANSWERED
    expected_status = (
        AnswerStatus.ABSTAINED if case.should_abstain else AnswerStatus.ANSWERED
    )
    recall = reciprocal_rank = relevance = None
    if not case.should_abstain:
        expected = set(case.expected_sources)
        ranked = [hit.chunk.document_id for hit in actual.trace.ranked_safe[:top_k]]
        recall = len(expected.intersection(ranked)) / len(expected)
        reciprocal_rank = next(
            (1 / rank for rank, doc in enumerate(ranked, 1) if doc in expected), 0.0
        )
        content = re.sub(r"\[[a-z0-9-]+\]", "", actual.answer or "")
        normalized = _words(content)
        relevance = (
            sum(_words(term) in normalized for term in case.required_terms)
            / len(case.required_terms)
            if answered
            else 0.0
        )
    faithful = None
    if answered and (
        actual.trace.configuration is None
        or actual.trace.configuration.mode != LIVE_MODE
    ):
        citations, error = validate_answer(
            actual.answer or "", actual.trace.passed_evidence
        )
        faithful = error is None and bool(citations) and citations == actual.citations
    return CaseScores(
        recall_at_k=recall,
        mrr_at_k=reciprocal_rank,
        relevance=relevance,
        faithfulness=faithful,
        decision_correct=actual.status == expected_status,
    )


def _metric(total: float, count: int) -> Metric:
    return Metric(
        numerator=total, denominator=count, value=total / count if count else None
    )


def summarize(
    results: Sequence[CaseResult], selected: Sequence[EvaluationCase]
) -> Metrics:
    """Aggregate scores using each metric's eligible population."""
    supported = sum(not case.should_abstain for case in selected)
    ratings = [
        row.scores.faithfulness
        for row in results
        if row.scores.faithfulness is not None
    ]
    answered = sum(row.actual.status == AnswerStatus.ANSWERED for row in results)
    return Metrics(
        recall_at_k=_metric(
            sum(row.scores.recall_at_k or 0 for row in results), supported
        ),
        mrr_at_k=_metric(sum(row.scores.mrr_at_k or 0 for row in results), supported),
        relevance=_metric(sum(row.scores.relevance or 0 for row in results), supported),
        faithfulness=_metric(sum(ratings), len(ratings)),
        faithfulness_coverage=_metric(len(ratings), answered),
        decision_accuracy=_metric(
            sum(row.scores.decision_correct for row in results), len(selected)
        ),
    )
