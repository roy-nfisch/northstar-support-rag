"""Rebuild, validate and open a project-owned local Qdrant index."""

import fcntl
import json
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from .embedding import MiniLM
from .ingestion import (
    CHUNK_VERSION,
    TOKEN_LIMIT,
    Chunk,
    Document,
    chunk_document,
    load_documents,
)
from .model_snapshot import DIMENSION

COLLECTION = "northstar"
DISTANCE = Distance.COSINE
INDEX_SCHEMA = 1


@contextmanager
def _owner(root: Path) -> Iterator[None]:
    # This file stays at the same path even when the Qdrant directory changes.
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".owner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(
                "Index already has an owner. Stop the other process first."
            ) from error
        yield


@contextmanager
def _database(directory: Path) -> Iterator[QdrantClient]:
    client = QdrantClient(path=str(directory))
    try:
        yield client
    finally:
        client.close()


def _inputs(documents: list[Document], embedder: MiniLM) -> dict:
    return {
        "index_schema": INDEX_SCHEMA,
        "documents": {doc.document_id: doc.source_hash for doc in documents},
        "model_revision": embedder.revision,
        "model_manifest_sha256": embedder.fingerprint,
        "dimension": DIMENSION,
        "distance": DISTANCE.value,
        "normalized": True,
        "chunk_version": CHUNK_VERSION,
        "token_limit": TOKEN_LIMIT,
        "overlap": 0,
    }


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    score: float


class LocalIndex:
    def __init__(self, client: QdrantClient, embedder: MiniLM, metadata: dict):
        self._client = client
        self._embedder = embedder
        self._metadata = metadata

    def inspect(self) -> dict:
        points, _ = self._client.scroll(
            COLLECTION, limit=1, with_payload=True, with_vectors=False
        )
        if not points or points[0].payload is None:
            raise ValueError(
                "Index contains no sample chunk. Rebuild the index."
            )
        return {
            "document_count": len(self._metadata["inputs"]["documents"]),
            "chunk_count": self._metadata["chunk_count"],
            "sample": asdict(Chunk(**points[0].payload)),
        }

    def search(self, query: str, top_k: int = 3) -> list[SearchHit]:
        if not query.strip() or top_k < 1:
            raise ValueError(
                "Search requires nonempty text and a positive result limit"
            )
        (vector,) = self._embedder.encode([query])
        response = self._client.query_points(
            COLLECTION,
            query=vector,
            limit=top_k,
            with_payload=True,
            with_vectors=False,
        )
        return [
            SearchHit(Chunk(**point.payload), point.score)
            for point in response.points
        ]


def _validate_database(client: QdrantClient, metadata: dict) -> None:
    vectors = client.get_collection(COLLECTION).config.params.vectors
    count = client.count(COLLECTION, exact=True).count
    if (
        not isinstance(vectors, VectorParams)
        or vectors.size != DIMENSION
        or vectors.distance != DISTANCE
        or count != metadata["chunk_count"]
    ):
        raise ValueError(
            "Index shape or count differs from the manifest. Rebuild it."
        )


def rebuild_index(
    root: Path,
    corpus: Path,
    embedder: MiniLM,
    *,
    required_sources: frozenset[str] = frozenset(),
) -> dict:
    """Build and validate a replacement index under an exclusive lock."""
    with _owner(root):
        documents = load_documents(corpus, required_sources=required_sources)
        chunks = [
            chunk
            for doc in documents
            for chunk in chunk_document(doc, embedder.token_count)
        ]
        metadata = {
            "inputs": _inputs(documents, embedder),
            "chunk_count": len(chunks),
        }
        vectors = embedder.encode([chunk.encoder_input for chunk in chunks])
        stage = Path(tempfile.mkdtemp(prefix="build-", dir=root))
        pending = root / ".active.pending"
        try:
            with _database(stage / "qdrant") as client:
                client.create_collection(
                    COLLECTION,
                    vectors_config=VectorParams(
                        size=DIMENSION, distance=DISTANCE
                    ),
                )
                client.upsert(
                    COLLECTION,
                    points=[
                        PointStruct(
                            id=str(
                                uuid5(
                                    NAMESPACE_URL,
                                    f"northstar:{chunk.document_id}:{chunk.position}",
                                )
                            ),
                            vector=vector,
                            payload=asdict(chunk),
                        )
                        for chunk, vector in zip(chunks, vectors, strict=True)
                    ],
                )
            with _database(stage / "qdrant") as client:
                _validate_database(client, metadata)
                rows, next_page = client.scroll(
                    COLLECTION,
                    limit=len(chunks),
                    with_payload=True,
                    with_vectors=False,
                )
                stored = Counter(Chunk(**row.payload) for row in rows)
                if next_page is not None or stored != Counter(chunks):
                    raise ValueError(
                        "Staged index did not preserve the source chunks"
                    )
                summary = LocalIndex(client, embedder, metadata).inspect()
            current_documents = load_documents(
                corpus, required_sources=required_sources
            )
            if _inputs(current_documents, embedder) != metadata["inputs"]:
                raise ValueError(
                    "Sources changed during rebuild. Run the rebuild again."
                )
            (stage / "manifest.json").write_text(
                json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
            )
            pending.write_text(stage.name + "\n", encoding="utf-8")
            pending.replace(root / "active")
        except Exception:
            pending.unlink(missing_ok=True)
            shutil.rmtree(stage)
            raise
        return summary


@contextmanager
def open_index(
    root: Path,
    corpus: Path,
    embedder: MiniLM,
    *,
    required_sources: frozenset[str] = frozenset(),
) -> Iterator[LocalIndex]:
    with _owner(root):
        pointer = root / "active"
        if not pointer.is_file():
            raise ValueError("No active index. Run the rebuild command first.")
        name = pointer.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"build-[a-z0-9_]+", name):
            raise ValueError(
                "Invalid active index pointer. Rebuild the index."
            )
        directory = root / name
        metadata = json.loads(
            (directory / "manifest.json").read_text(encoding="utf-8")
        )
        documents = load_documents(corpus, required_sources=required_sources)
        if metadata["inputs"] != _inputs(documents, embedder):
            raise ValueError(
                "Index is stale for the current inputs. Rebuild the index."
            )
        if not (directory / "qdrant").is_dir():
            raise ValueError("Index data is missing. Rebuild the index.")
        with _database(directory / "qdrant") as client:
            _validate_database(client, metadata)
            yield LocalIndex(client, embedder, metadata)
