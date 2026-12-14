"""Rebuild, validate and open a project-owned local Qdrant index."""

import fcntl
import json
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from .embedding import MiniLM, encoder_runtime
from .ingestion import (
    CHUNK_VERSION,
    TOKEN_LIMIT,
    Chunk,
    Document,
    chunk_document,
    load_documents,
)
from .model_snapshot import DIMENSION
from .retrieval import SearchHit as SearchHit

COLLECTION = "northstar"
DISTANCE = Distance.COSINE
INDEX_SCHEMA = 2


@contextmanager
def _owner(root: Path) -> Iterator[None]:
    # This file stays at the same path even when the Qdrant directory changes.
    """Hold the nonblocking exclusive index lock for the context lifetime."""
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
    """Provide a local Qdrant client and close it when the context exits."""
    client = QdrantClient(path=str(directory))
    try:
        yield client
    finally:
        client.close()


def _inputs(documents: list[Document], embedder: MiniLM) -> dict:
    """Describe corpus, encoder and chunking inputs for compatibility checks."""
    return {
        "index_schema": INDEX_SCHEMA,
        "documents": {doc.document_id: doc.source_hash for doc in documents},
        "model_revision": embedder.revision,
        "model_manifest_sha256": embedder.fingerprint,
        "encoder_runtime": encoder_runtime(),
        "dimension": DIMENSION,
        "distance": DISTANCE.value,
        "normalized": True,
        "chunk_version": CHUNK_VERSION,
        "token_limit": TOKEN_LIMIT,
        "overlap": 0,
    }


class LocalIndex:
    def __init__(
        self,
        client: QdrantClient,
        embedder: MiniLM,
        metadata: dict,
        corpus: Path,
        documents: list[Document],
        required_sources: frozenset[str],
    ):
        """Wrap an owned Qdrant client with its encoder and source metadata."""
        self._client = client
        self._embedder = embedder
        self._metadata = metadata
        self._corpus = corpus
        self._paragraphs = {
            doc.document_id: doc.paragraphs for doc in documents
        }
        self._required_sources = required_sources

    @property
    def chunk_count(self) -> int:
        """The number of chunks recorded in the index manifest."""
        return self._metadata["chunk_count"]

    def validate_current(self) -> str:
        """Return the manifest fingerprint or raise ValueError for stale inputs."""
        self._embedder.validate_manifest()
        documents = load_documents(
            self._corpus, required_sources=self._required_sources
        )
        if self._metadata["inputs"] != _inputs(documents, self._embedder):
            raise ValueError(
                "Index is stale for the current inputs. Rebuild the index."
            )
        return sha256(
            json.dumps(self._metadata, sort_keys=True).encode()
        ).hexdigest()

    def token_count(self, text: str) -> int:
        """Count query WordPieces using the pinned encoder, including special tokens."""
        return self._embedder.token_count(text)

    def evaluation_identity(self) -> tuple[str, dict, str]:
        """Validate the collection and return its evaluation identity.

        Returns:
            A tuple containing the manifest fingerprint, metadata and digest of
            the stored point IDs, payloads and vectors.

        Raises:
            ValueError: The inputs, collection shape or point count are incompatible.
        """
        fingerprint = self.validate_current()
        _validate_database(self._client, self._metadata)
        digest = sha256()
        offset = None
        while True:
            points, offset = self._client.scroll(
                COLLECTION,
                limit=64,
                offset=offset,
                with_payload=True,
                with_vectors=True,
            )
            for point in points:
                record = [point.id, point.payload, point.vector]
                digest.update(json.dumps(record, sort_keys=True).encode() + b"\n")
            if offset is None:
                break
        return fingerprint, self._metadata, digest.hexdigest()

    def inspect(self) -> dict:
        """Return document and chunk counts plus one stored sample payload."""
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
        """Rank raw chunks by cosine similarity without applying answer gates.

        Args:
            query: Nonblank text that fits the encoder token limit.
            top_k: Positive maximum number of returned chunks.

        Returns:
            Ranked SearchHit records with paragraph-completeness flags. Chunks
            from the same document may occupy multiple positions.

        Raises:
            ValueError: The query or limit is invalid, or the encoder rejects the input.
        """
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
        hits = []
        for point in response.points:
            chunk = Chunk(**point.payload)
            paragraph = self._paragraphs[chunk.document_id][
                chunk.paragraph - 1
            ]
            hits.append(SearchHit(chunk, point.score, chunk.text == paragraph))
        return hits


def _validate_database(client: QdrantClient, metadata: dict) -> None:
    """Reject a collection whose vector shape, distance or count differs."""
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


def _write_staged_database(
    directory: Path, chunks: list[Chunk], vectors: list[list[float]]
) -> None:
    """Write chunk payloads and vectors to a new staged Qdrant collection."""
    with _database(directory) as client:
        client.create_collection(
            COLLECTION,
            vectors_config=VectorParams(size=DIMENSION, distance=DISTANCE),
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


def _verify_staged_database(
    client: QdrantClient, metadata: dict, chunks: list[Chunk]
) -> None:
    """Verify collection shape and exact preservation of staged chunk payloads."""
    _validate_database(client, metadata)
    rows, next_page = client.scroll(
        COLLECTION, limit=len(chunks), with_payload=True, with_vectors=False
    )
    stored = Counter(Chunk(**row.payload) for row in rows)
    if next_page is not None or stored != Counter(chunks):
        raise ValueError("Staged index did not preserve the source chunks")


def _publish_staged_index(stage: Path, pending: Path, metadata: dict) -> None:
    """Write metadata and atomically replace the active index pointer."""
    (stage / "manifest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    pending.write_text(stage.name + "\n", encoding="utf-8")
    pending.replace(pending.with_name("active"))


def rebuild_index(
    root: Path,
    corpus: Path,
    embedder: MiniLM,
    *,
    required_sources: frozenset[str] = frozenset(),
) -> dict:
    """Build, verify and activate a replacement index under an exclusive lock.

    Args:
        root: Directory holding versioned builds and the active pointer.
        corpus: Markdown source directory.
        embedder: Pinned local encoder used for token bounds and vectors.
        required_sources: Source IDs that must be present in the corpus.

    Returns:
        Document and chunk counts with a sample from the replacement index.

    Raises:
        RuntimeError: Another process owns the index.
        ValueError: Sources, vectors or staged payloads fail validation.
        OSError: Local inputs or index files cannot be accessed.

    Failed staging is removed before activation. Existing builds are retained.
    """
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
            _write_staged_database(stage / "qdrant", chunks, vectors)
            with _database(stage / "qdrant") as client:
                _verify_staged_database(client, metadata, chunks)
                summary = LocalIndex(
                    client,
                    embedder,
                    metadata,
                    corpus,
                    documents,
                    required_sources,
                ).inspect()
            current_documents = load_documents(
                corpus, required_sources=required_sources
            )
            embedder.validate_manifest()
            if _inputs(current_documents, embedder) != metadata["inputs"]:
                raise ValueError(
                    "Sources changed during rebuild. Run the rebuild again."
                )
            _publish_staged_index(stage, pending, metadata)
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
    """Provide exclusive access to a compatible, previously built local index.

    Args:
        root: Directory containing the active build pointer.
        corpus: Current source directory used for compatibility checks.
        embedder: Encoder whose manifest and runtime must match the build.
        required_sources: Source IDs required when loading the corpus.

    Returns:
        A context manager providing a LocalIndex. Its Qdrant client closes
        on context exit.

    Raises:
        RuntimeError: Another process holds the ownership lock.
        ValueError: The active pointer is missing or invalid, Qdrant data is
            missing, or the build inputs or collection are incompatible.
        KeyError: The stored manifest lacks required metadata fields.
        OSError: The manifest, corpus or index files are missing or unreadable.
    """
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
            yield LocalIndex(
                client, embedder, metadata, corpus, documents, required_sources
            )
