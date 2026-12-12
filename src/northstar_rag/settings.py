"""Validate and identify the provisional local answering configuration."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from .ingestion import TOKEN_LIMIT

MAX_QUESTION_CHARS = 2048


@dataclass(frozen=True)
class AnswerSettings:
    top_k: int
    similarity_threshold: float
    min_term_coverage: float
    context_chars: int
    output_chars: int

    def __post_init__(self) -> None:
        for name, upper in (
            ("top_k", 100),
            ("context_chars", 32768),
            ("output_chars", 8192),
        ):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError(
                    f"{name} must be an integer from 1 to {upper}"
                )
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
        data = json.loads(path.read_text(encoding="utf-8"))
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError(
                "Unexpected or missing answering settings"
            ) from error


@dataclass(frozen=True)
class Configuration:
    settings: AnswerSettings
    index_fingerprint: str
    mode: str = "local_extractive"
    applicability_version: int = 1
    safety_version: int = 1
    packing_version: int = 1
    template_version: int = 1
    max_question_chars: int = MAX_QUESTION_CHARS
    encoder_token_limit: int = TOKEN_LIMIT

    @property
    def configuration_id(self) -> str:
        return sha256(
            json.dumps(asdict(self), sort_keys=True).encode()
        ).hexdigest()
