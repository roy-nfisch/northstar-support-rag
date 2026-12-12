"""The retrieval records and operations used by local answering."""

from dataclasses import dataclass
from typing import Protocol

from .ingestion import Chunk


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    score: float
    complete_paragraph: bool = True

    @property
    def chunk_id(self) -> str:
        return f"{self.chunk.document_id}:{self.chunk.position}"


class Retriever(Protocol):
    @property
    def chunk_count(self) -> int: ...

    def validate_current(self) -> str: ...

    def token_count(self, text: str) -> int: ...

    def search(self, query: str, top_k: int = 3) -> list[SearchHit]: ...
