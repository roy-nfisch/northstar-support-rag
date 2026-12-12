"""Request and response contracts for the local inspection API."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..ingestion import NORTHSTAR_SOURCE_IDS
from ..pipeline import AnswerStatus, AnswerTrace
from ..settings import MAX_QUESTION_CHARS

Mode = Literal["local_extractive"]
CaseSet = Literal["calibration", "supplemental", "final"]
QuestionText = Annotated[str, Field(min_length=1, max_length=MAX_QUESTION_CHARS)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ServerSettings(StrictModel):
    model_config = ConfigDict(frozen=True)

    host: Literal["127.0.0.1", "::1", "localhost", "0.0.0.0"] = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    corpus: Path = Path("data/knowledge_base")
    required_sources: frozenset[str] = NORTHSTAR_SOURCE_IDS
    manifest: Path = Path("config/minilm.json")
    model_cache: Path = Path("storage/models/minilm")
    index: Path = Path("storage/index")
    answer_settings: Path = Path("config/calibration.json")
    case_dir: Path = Path("data/evaluation")
    ask_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    mode: Mode = "local_extractive"


class HealthResponse(StrictModel):
    status: Literal["ready"] = "ready"
    mode: Mode = "local_extractive"


class IndexSample(StrictModel):
    document_id: str
    title: str
    position: int
    paragraph: int
    part: int
    text: str


class IndexResponse(StrictModel):
    document_count: int
    chunk_count: int
    sample: IndexSample | None


class AskRequest(StrictModel):
    question: QuestionText

    @field_validator("question")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a support question")
        return value


class AnswerResponse(StrictModel):
    question: str
    status: AnswerStatus
    reason: str | None
    answer: str | None
    citations: tuple[str, ...]
    trace: AnswerTrace
    server_elapsed_ms: float


class RandomQuestion(StrictModel):
    id: str
    question: QuestionText


class EvaluationCase(RandomQuestion):
    expected_sources: list[str]
    required_terms: list[str]
    should_abstain: bool


class CasesResponse(StrictModel):
    case_set: CaseSet
    cases: tuple[EvaluationCase, ...]


class ErrorDetail(StrictModel):
    code: str
    message: str


class ErrorResponse(StrictModel):
    error: ErrorDetail
