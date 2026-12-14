"""Validated inputs and saved records for offline evaluation."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from ..pipeline import Answer
from ..settings import MAX_QUESTION_CHARS, Configuration

QuestionText = Annotated[str, Field(min_length=1, max_length=MAX_QUESTION_CHARS)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
RunId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
RunSet = Literal["calibration", "final"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RandomQuestion(StrictModel):
    id: str
    question: QuestionText


class EvaluationCase(RandomQuestion):
    expected_sources: list[str]
    required_terms: list[str]
    should_abstain: bool


class EvaluationRequest(StrictModel):
    case_set: RunSet
    configuration_id: Literal["draft"] | Digest

    @model_validator(mode="after")
    def validate_selection(self):
        """Require draft calibration or a frozen final ID and return this request."""
        if (self.configuration_id == "draft") != (self.case_set == "calibration"):
            raise ValueError(
                "Calibration requires draft and final requires a frozen ID"
            )
        return self


class Snapshot(StrictModel):
    configuration: Configuration
    index: dict[str, JsonValue]
    model: str
    index_contents_sha256: Digest
    template_sha256: Digest
    answering_source_sha256: Digest
    retrieval_version: Literal[1] = 1
    generation_version: Literal[1] = 1

    @model_serializer(mode="wrap")
    def omit_legacy_provider_field(self, serialize: SerializerFunctionWrapHandler):
        """Serialize local snapshots without an absent provider field to preserve identity."""
        data = serialize(self)
        if self.configuration.openai is None:
            data["configuration"].pop("openai", None)
        return data


class Provenance(StrictModel):
    git_revision: str | None
    git_dirty: bool | None
    source_sha256: Digest
    cases_sha256: Digest


class CaseScores(StrictModel):
    recall_at_k: float | None
    mrr_at_k: float | None
    relevance: float | None
    faithfulness: bool | None
    decision_correct: bool


class CaseResult(StrictModel):
    expected: EvaluationCase
    actual: Answer
    scores: CaseScores


class Metric(StrictModel):
    numerator: float
    denominator: int
    value: float | None


class Metrics(StrictModel):
    recall_at_k: Metric
    mrr_at_k: Metric
    relevance: Metric
    faithfulness: Metric
    faithfulness_coverage: Metric
    decision_accuracy: Metric


class EvaluationRun(StrictModel):
    run_id: RunId
    case_set: RunSet
    configuration_id: Digest | None
    first_final_run_id: RunId | None
    exploratory: bool
    status: Literal["completed", "failed", "incomplete"]
    reason: str | None
    selected_count: int
    snapshot: Snapshot | None
    provenance: Provenance | None
    cases: list[CaseResult]
    metrics: Metrics
    report_markdown: str
    live_requests: int | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    live_response_model: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    live_reserved_microusd: int | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
