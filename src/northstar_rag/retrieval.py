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
        """The source ID and one-based chunk position joined by a colon."""
        return f"{self.chunk.document_id}:{self.chunk.position}"


class Retriever(Protocol):
    @property
    def chunk_count(self) -> int:
        """The number of searchable chunks in the open index."""
        ...

    def validate_current(self) -> str:
        """Validate the active inputs and return the index fingerprint."""
        ...

    def token_count(self, text: str) -> int:
        """Count encoder tokens, including special tokens, without truncation."""
        ...

    def search(self, query: str, top_k: int = 3) -> list[SearchHit]:
        """Return up to top_k raw hits in descending similarity order."""
        ...
