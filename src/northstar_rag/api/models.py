"""Request and response contracts for the local inspection API."""

from pathlib import Path
from typing import Literal

from pydantic import ConfigDict, Field, field_validator

from ..evaluation.models import EvaluationCase as EvaluationCase
from ..evaluation.models import (
    Digest,
    QuestionText,
    RunId,
    StrictModel,
)
from ..evaluation.models import RandomQuestion as RandomQuestion
from ..ingestion import NORTHSTAR_SOURCE_IDS
from ..pipeline import AnswerStatus, AnswerTrace

Mode = Literal["local_extractive"]
CaseSet = Literal["calibration", "supplemental", "final"]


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
    frozen_dir: Path = Path("config/frozen")
    run_dir: Path = Path("storage/reports/evaluations")
    evaluation_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    ask_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    openai_browser_config: Path | None = None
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
        """Reject whitespace-only questions while preserving accepted input text."""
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


class CasesResponse(StrictModel):
    case_set: CaseSet
    cases: tuple[EvaluationCase, ...]


class OpenAIConfirmation(StrictModel):
    confirmation_id: Digest
    confirmed: bool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        """Reject a request unless its confirmation flag is explicitly true."""
        if not value:
            raise ValueError("Confirm the OpenAI attempt")
        return value


class OpenAIAskRequest(OpenAIConfirmation, AskRequest):
    pass


class OpenAIBrowserStatus(StrictModel):
    state: Literal["unavailable", "available", "claimed"]
    ask_available: bool = False
    case_id: Literal["cal01"] = "cal01"
    question: QuestionText | None = None
    model: str | None = None
    budget_microusd: int | None = None
    confirmation_id: Digest | None = None
    claimed_by: Literal["ask", "evaluation"] | None = None
    run_id: RunId | None = None


class ErrorDetail(StrictModel):
    code: str
    message: str


class ErrorResponse(StrictModel):
    error: ErrorDetail
