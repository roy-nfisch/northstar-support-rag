"""Coordinate local retrieval, evidence checks, and grounded answering."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from time import perf_counter

from .applicability import matching_evidence
from .generation import (
    CONTEXT_INSTRUCTIONS,
    GenerationError,
    contains_unsafe_content,
    evidence_text,
    extract_answer,
    validate_answer,
    validate_live_answer,
)
from .ingestion import TOKEN_LIMIT
from .retrieval import Retriever, SearchHit
from .settings import (
    BASELINE_MODE,
    LIVE_MODE,
    MAX_QUESTION_CHARS,
    AnswerSettings,
    Configuration,
    OpenAISettings,
)

_LOG = logging.getLogger(__name__)


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    ABSTAINED = "abstained"
    INVALID_INPUT = "invalid_input"
    INVALID_CITATION = "invalid_citation"
    OPERATIONAL_ERROR = "operational_error"


@dataclass(frozen=True)
class EvidenceEvent:
    chunk_id: str
    reason: str


@dataclass
class AnswerTrace:
    configuration: Configuration | None = None
    configuration_id: str | None = None
    timings_ms: dict[str, float] = field(default_factory=dict)
    query_tokens: int | None = None
    raw_candidate_count: int = 0
    ranked_safe: tuple[SearchHit, ...] = ()
    accepted_chunk_ids: tuple[str, ...] = ()
    passed_evidence: tuple[SearchHit, ...] = ()
    omitted_evidence: tuple[EvidenceEvent, ...] = ()
    safety_events: tuple[EvidenceEvent, ...] = ()


@dataclass(frozen=True)
class Answer:
    status: AnswerStatus
    trace: AnswerTrace
    reason: str | None = None
    answer: str | None = None
    citations: tuple[str, ...] = ()


def question_text(question: str) -> str | None:
    """Normalize question whitespace, returning None for invalid or oversized input."""
    if not isinstance(question, str) or len(question) > MAX_QUESTION_CHARS:
        return None
    return " ".join(question.split()) or None


def _matching_candidates(
    query: str, settings: AnswerSettings, trace: AnswerTrace
) -> tuple[tuple[SearchHit, ...], list[EvidenceEvent]]:
    """Filter ranked hits and record accepted IDs and reasons for omissions."""
    accepted = []
    omitted = []
    for hit in trace.ranked_safe:
        if hit.score < settings.similarity_threshold:
            omitted.append(EvidenceEvent(hit.chunk_id, "below_threshold"))
        else:
            accepted.append(hit)
    trace.accepted_chunk_ids = tuple(hit.chunk_id for hit in accepted)

    complete = []
    for hit in accepted:
        if hit.complete_paragraph:
            complete.append(hit)
        else:
            omitted.append(EvidenceEvent(hit.chunk_id, "incomplete_paragraph"))
    matching = matching_evidence(query, complete, settings.min_term_coverage)
    matching_ids = {hit.chunk_id for hit in matching}
    omitted.extend(
        EvidenceEvent(hit.chunk_id, "inapplicable")
        for hit in complete
        if hit.chunk_id not in matching_ids
    )
    return matching, omitted


def _pack_evidence(
    query: str, settings: AnswerSettings, matching: Sequence[SearchHit]
) -> tuple[tuple[SearchHit, ...], list[EvidenceEvent]]:
    """Pack complete hits in rank order within context and output character budgets."""
    context_remaining = (
        settings.context_chars
        - settings.output_chars
        - len(f"{CONTEXT_INSTRUCTIONS}\nQuestion: {query}\nEvidence:\n")
    )
    output_remaining = settings.output_chars
    packed = []
    omitted = []
    for hit in matching:
        chunk = hit.chunk
        context_size = len(
            f"{chunk.title}\n{chunk.text}\n[{chunk.document_id}]\n\n"
        )
        output_size = len(evidence_text(hit)) + (2 if packed else 0)
        if context_size > context_remaining:
            omitted.append(EvidenceEvent(hit.chunk_id, "context_budget"))
        elif output_size > output_remaining:
            omitted.append(EvidenceEvent(hit.chunk_id, "output_budget"))
        else:
            packed.append(hit)
            context_remaining -= context_size
            output_remaining -= output_size
    return tuple(packed), omitted


def _prepare_evidence(
    query: str, settings: AnswerSettings, trace: AnswerTrace
) -> Answer | None:
    """Populate the evidence trace or return an abstention before generation."""
    started = perf_counter()
    matching, omitted = _matching_candidates(query, settings, trace)
    if not matching:
        trace.omitted_evidence = tuple(omitted)
        trace.timings_ms["evidence_check"] = (perf_counter() - started) * 1000
        reason = "inapplicable" if trace.accepted_chunk_ids else "no_evidence"
        return Answer(AnswerStatus.ABSTAINED, trace, reason)

    packed, packing_omissions = _pack_evidence(query, settings, matching)
    omitted.extend(packing_omissions)
    usable = matching_evidence(query, packed, settings.min_term_coverage)
    if not usable:
        omitted.extend(
            EvidenceEvent(hit.chunk_id, "post_packing_inapplicable")
            for hit in packed
        )
    trace.omitted_evidence = tuple(omitted)
    trace.timings_ms["evidence_check"] = (perf_counter() - started) * 1000
    if not usable:
        return Answer(AnswerStatus.ABSTAINED, trace, "evidence_budget")

    trace.passed_evidence = packed
    return None


class RAGPipeline:
    def __init__(
        self,
        retriever: Retriever,
        generator: Callable[[str, Sequence[SearchHit]], str | None] | None = None,
        *,
        openai: OpenAISettings | None = None,
    ) -> None:
        """Bind the retriever and select local extraction or a supplied generator.

        Args:
            retriever: Index operations used to validate inputs and rank chunks.
            generator: Optional callable receiving only the accepted question and evidence.
            openai: Provider settings selecting live validation and configuration identity.

        Raises:
            ValueError: Live settings are supplied without a generator.
        """
        if openai is not None and generator is None:
            raise ValueError("Live mode requires its OpenAI generator")
        self._retriever = retriever
        self._generator = extract_answer if generator is None else generator
        self._openai = openai

    def _retrieve(
        self, question: str, top_k: int
    ) -> tuple[tuple[SearchHit, ...], tuple[EvidenceEvent, ...], int]:
        """Overfetch until safety filtering yields top_k hits or candidates run out."""
        count = self._retriever.chunk_count
        limit = min(count, 2 * top_k)
        while limit:
            raw = self._retriever.search(question, top_k=limit)
            safe = []
            unsafe = []
            for hit in raw:
                if contains_unsafe_content(hit.chunk.encoder_input):
                    unsafe.append(
                        EvidenceEvent(hit.chunk_id, "known_injection")
                    )
                else:
                    safe.append(hit)
            if len(safe) >= top_k or limit >= count or len(raw) < limit:
                return tuple(safe[:top_k]), tuple(unsafe), len(raw)
            limit = min(count, limit * 2)
        return (), (), 0

    def _prepare_retrieval(
        self, query: str, settings: AnswerSettings, trace: AnswerTrace
    ) -> Answer | None:
        """Validate and retrieve into the trace, returning any terminal outcome."""
        started = perf_counter()
        try:
            fingerprint = self._retriever.validate_current()
            trace.configuration = Configuration(
                settings,
                fingerprint,
                mode=LIVE_MODE if self._openai else BASELINE_MODE,
                openai=self._openai,
            )
            trace.configuration_id = trace.configuration.configuration_id
            trace.query_tokens = self._retriever.token_count(query)
        except Exception as error:
            _LOG.debug(
                "Could not check the local index and encoder (%s)",
                type(error).__name__,
            )
            return Answer(
                AnswerStatus.OPERATIONAL_ERROR,
                trace,
                "index_or_encoder_unavailable",
            )
        finally:
            trace.timings_ms["input_check"] = (perf_counter() - started) * 1000
        if trace.query_tokens > TOKEN_LIMIT:
            return Answer(
                AnswerStatus.INVALID_INPUT, trace, "query_token_limit"
            )

        started = perf_counter()
        try:
            (
                trace.ranked_safe,
                trace.safety_events,
                trace.raw_candidate_count,
            ) = self._retrieve(query, settings.top_k)
        except Exception as error:
            _LOG.debug("Local retrieval failed (%s)", type(error).__name__)
            return Answer(
                AnswerStatus.OPERATIONAL_ERROR, trace, "retrieval_failed"
            )
        finally:
            trace.timings_ms["retrieval"] = (perf_counter() - started) * 1000
        if not trace.ranked_safe:
            reason = (
                "unsafe_evidence" if trace.safety_events else "no_evidence"
            )
            return Answer(AnswerStatus.ABSTAINED, trace, reason)
        return None

    def _generate_answer(
        self, query: str, output_chars: int, trace: AnswerTrace
    ) -> Answer:
        """Generate from passed evidence and map errors or invalid citations to outcomes."""
        started = perf_counter()
        try:
            answer = self._generator(query, trace.passed_evidence)
        except GenerationError as error:
            return Answer(AnswerStatus.OPERATIONAL_ERROR, trace, str(error))
        except Exception as error:
            _LOG.debug(
                "Answer generation failed (%s)", type(error).__name__
            )
            return Answer(
                AnswerStatus.OPERATIONAL_ERROR, trace, "generation_failed"
            )
        finally:
            trace.timings_ms["generation"] = (perf_counter() - started) * 1000
        if self._openai is not None and answer is None:
            return Answer(AnswerStatus.ABSTAINED, trace, "provider_abstained")
        if not isinstance(answer, str) or len(answer) > output_chars:
            return Answer(
                AnswerStatus.OPERATIONAL_ERROR,
                trace,
                "invalid_generator_output",
            )

        started = perf_counter()
        validate = validate_live_answer if self._openai else validate_answer
        citations, error = validate(answer, trace.passed_evidence)
        trace.timings_ms["validation"] = (perf_counter() - started) * 1000
        if error is not None:
            return Answer(AnswerStatus.INVALID_CITATION, trace, error)
        return Answer(
            AnswerStatus.ANSWERED, trace, answer=answer, citations=citations
        )

    def ask(self, question: str, settings: AnswerSettings) -> Answer:
        """Answer a question using the validated index and applicable evidence.

        Args:
            question: User text subject to character and encoder token limits.
            settings: Retrieval, applicability, context and output limits for this call.

        Returns:
            An Answer containing the outcome, evidence trace and timings. Invalid
            input, retrieval failures and generator failures are represented as
            outcomes. Evidence rejected by the gates never reaches generation.
        """
        started = perf_counter()
        trace = AnswerTrace()
        try:
            query = question_text(question)
            if query is None:
                return Answer(
                    AnswerStatus.INVALID_INPUT,
                    trace,
                    "empty_or_oversized_input",
                )
            stopped = self._prepare_retrieval(query, settings, trace)
            if stopped is not None:
                return stopped
            stopped = _prepare_evidence(query, settings, trace)
            if stopped is not None:
                return stopped
            return self._generate_answer(query, settings.output_chars, trace)
        finally:
            trace.timings_ms["total"] = (perf_counter() - started) * 1000
