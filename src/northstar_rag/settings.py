"""Validate and identify the provisional local answering configuration."""

import json
import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path

from .ingestion import TOKEN_LIMIT

MAX_QUESTION_CHARS = 2048
BASELINE_MODE = "local_extractive"
LIVE_MODE = "openai_chat_completions"
SOL_CONNECTION_CHECK_MODEL = "gpt-6.2-sol"
MINI_COMPARISON_MODEL = "gpt-5.4-mini"
APPROVED_OPENAI_ALIASES = (SOL_CONNECTION_CHECK_MODEL, MINI_COMPARISON_MODEL)


@dataclass(frozen=True)
class OpenAISettings:
    model: str
    max_completion_tokens: int
    timeout_seconds: int
    max_requests: int
    budget_microusd: int
    input_microusd_per_million_tokens: int
    output_microusd_per_million_tokens: int

    def __post_init__(self) -> None:
        """Validate the model identifier and positive, bounded provider limits."""
        if self.model not in APPROVED_OPENAI_ALIASES and (
            not isinstance(self.model, str)
            or not re.fullmatch(
                r"[a-z0-9][a-z0-9._-]{0,88}-[0-9]{4}-[0-9]{2}-[0-9]{2}",
                self.model,
            )
        ):
            raise ValueError("Select a dated OpenAI model snapshot ID")
        for name, upper in (
            ("max_completion_tokens", 2048),
            ("timeout_seconds", 30),
            ("max_requests", 64),
            ("budget_microusd", 100_000_000),
            ("input_microusd_per_million_tokens", 1_000_000_000),
            ("output_microusd_per_million_tokens", 1_000_000_000),
        ):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError(f"{name} must be an integer from 1 to {upper}")

    @classmethod
    def load(cls, path: Path) -> "OpenAISettings":
        """Read provider settings from JSON, raising ValueError for invalid settings."""
        try:
            return cls(**json.loads(path.read_text(encoding="utf-8")))
        except (TypeError, ValueError):
            raise ValueError("Invalid OpenAI comparison settings") from None


@dataclass(frozen=True)
class AnswerSettings:
    top_k: int
    similarity_threshold: float
    min_term_coverage: float
    context_chars: int
    output_chars: int

    def __post_init__(self) -> None:
        """Validate budgets and normalize accepted similarity and coverage values."""
        for name, upper in (
            ("top_k", 100),
            ("context_chars", 32768),
            ("output_chars", 8192),
        ):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError(f"{name} must be an integer from 1 to {upper}")
        if self.output_chars >= self.context_chars:
            raise ValueError("output_chars must be less than context_chars")
        for name, lower, closed in (
            ("similarity_threshold", -1, True),
            ("min_term_coverage", 0, False),
        ):
            value = getattr(self, name)
            if (
                type(value) not in (int, float)
                or not lower <= value <= 1
                or (not closed and value == lower)
            ):
                raise ValueError(f"{name} is outside its supported range")
            object.__setattr__(self, name, float(value))

    @classmethod
    def load(cls, path: Path) -> "AnswerSettings":
        """Read validated answering settings from JSON without modifying the file."""
        data = json.loads(path.read_text(encoding="utf-8"))
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError("Unexpected or missing answering settings") from error


@dataclass(frozen=True)
class Configuration:
    settings: AnswerSettings
    index_fingerprint: str
    mode: str = BASELINE_MODE
    applicability_version: int = 2
    safety_version: int = 1
    packing_version: int = 1
    template_version: int = 1
    max_question_chars: int = MAX_QUESTION_CHARS
    encoder_token_limit: int = TOKEN_LIMIT
    openai: OpenAISettings | None = field(
        default=None, metadata={"exclude_if": lambda value: value is None}
    )

    def __post_init__(self) -> None:
        """Reject a generation mode that disagrees with the provider settings."""
        expected_mode = BASELINE_MODE if self.openai is None else LIVE_MODE
        if self.mode != expected_mode:
            raise ValueError("Generation mode disagrees with provider settings")

    @property
    def configuration_id(self) -> str:
        """The deterministic configuration digest, preserving legacy local identities."""
        data = asdict(self)
        if self.openai is None:
            # Preserve the identity of configurations recorded before live mode.
            del data["openai"]
        return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
