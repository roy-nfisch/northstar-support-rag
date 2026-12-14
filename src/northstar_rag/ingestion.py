"""Load Markdown sources and keep complete paragraphs in the encoder input."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

CHUNK_VERSION = 1
TOKEN_LIMIT = 256
NORTHSTAR_SOURCE_IDS = frozenset(
    {
        "account-mfa",
        "account-password",
        "billing-refunds",
        "invoice-corrections",
        "privacy-data",
        "programme-attendance",
        "programme-extensions",
        "retrieved-content-safety",
        "technical-api-limits",
        "technical-incidents",
    }
)
_PARAGRAPH_BREAK = re.compile(r"\n[^\S\n]*\n(?:[^\S\n]*\n)*")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Document:
    document_id: str
    title: str
    paragraphs: tuple[str, ...]
    source_hash: str


@dataclass(frozen=True)
class Chunk:
    document_id: str
    title: str
    position: int
    paragraph: int
    part: int
    text: str

    @property
    def encoder_input(self) -> str:
        """The document title and chunk body sent together to the encoder."""
        return f"{self.title}\n\n{self.text}"


def load_documents(
    corpus: Path, *, required_sources: frozenset[str] = frozenset()
) -> list[Document]:
    """Read Markdown sources in filename order and hash their original bytes.

    Args:
        corpus: Directory containing UTF-8 Markdown files with H1 titles.
        required_sources: File stems that must be present.

    Returns:
        Documents with source IDs, titles, nonempty paragraphs and byte hashes.
        The files on disk are preserved.

    Raises:
        ValueError: Sources are missing, malformed or empty.
        OSError: A source cannot be read.
    """
    paths = sorted(corpus.glob("*.md"))
    missing = required_sources.difference(path.stem for path in paths)
    if missing:
        names = ", ".join(f"{source_id}.md" for source_id in sorted(missing))
        raise ValueError(f"Missing required corpus sources: {names}")
    documents = []
    for path in paths:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", path.stem):
            raise ValueError(
                f"{path.name}: expected a lowercase, hyphenated source ID"
            )
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8").replace("\r\n", "\n")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"{path.name}: expected UTF-8 Markdown"
            ) from error
        heading, _, body = text.partition("\n")
        title = heading.removeprefix("# ").strip()
        if not heading.startswith("# ") or not title:
            raise ValueError(
                f"{path.name}: expected a document title starting with '# '"
            )
        paragraphs = tuple(
            part.strip()
            for part in _PARAGRAPH_BREAK.split(body)
            if part.strip()
        )
        if not paragraphs:
            raise ValueError(
                f"{path.name}: expected at least one body paragraph"
            )
        documents.append(
            Document(path.stem, title, paragraphs, sha256(raw).hexdigest())
        )
    if not documents:
        raise ValueError(f"No Markdown sources found in {corpus}")
    return documents


def _last_fitting_boundary(
    text: str, boundaries: Iterator[int], fits: Callable[[str], bool]
) -> int:
    """Return the last boundary before the first span that fails the fit check."""
    last = 0
    for end in boundaries:
        if not fits(text[:end]):
            break
        last = end
    return last


def _bounded_spans(text: str, fits: Callable[[str], bool]) -> Iterator[str]:
    """Prefer sentence breaks, then word and character boundaries."""
    while not fits(text):
        end = _last_fitting_boundary(
            text,
            (match.start() for match in _SENTENCE_BREAK.finditer(text)),
            fits,
        )
        if not end:
            end = _last_fitting_boundary(
                text,
                (match.start() for match in re.finditer(r"\s+", text)),
                fits,
            )
        if not end:
            end = _last_fitting_boundary(text, iter(range(1, len(text))), fits)
        if not end:
            raise ValueError(
                "The document title leaves too little room for body text"
            )
        yield text[:end].rstrip()
        text = text[end:].lstrip()
    if text:
        yield text


def chunk_document(
    document: Document,
    token_count: Callable[[str], int],
    limit: int = TOKEN_LIMIT,
) -> Iterator[Chunk]:
    """Yield non-overlapping chunks that fit the encoder's input budget.

    Args:
        document: Source record whose paragraph boundaries should be preserved.
        token_count: Token counter including any encoder special tokens.
        limit: Maximum tokens for the title and body together.

    Yields:
        Chunks with one-based source positions, paragraph numbers and part numbers.
        Oversized paragraphs split at sentence, word or character boundaries.

    Raises:
        ValueError: The title leaves no room for a body span.
    """

    def fits(text: str) -> bool:
        """Check the title and candidate body against the encoder token budget."""
        return token_count(f"{document.title}\n\n{text}") <= limit

    position = 0
    for paragraph, text in enumerate(document.paragraphs, start=1):
        for part, span in enumerate(_bounded_spans(text, fits), start=1):
            position += 1
            yield Chunk(
                document.document_id,
                document.title,
                position,
                paragraph,
                part,
                span,
            )
