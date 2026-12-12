from pathlib import Path

import pytest

from northstar_rag.ingestion import Document, chunk_document, load_documents


@pytest.mark.unit
@pytest.mark.parametrize(
    "source", ["Missing heading\n\nText", "# \n\nText", "# Title\n\n", b"\xff"]
)
def test_rejects_malformed_sources(tmp_path, source):
    path = tmp_path / "source.md"
    path.write_bytes(source.encode() if isinstance(source, str) else source)
    with pytest.raises(ValueError, match=r"source\.md"):
        load_documents(tmp_path)


@pytest.mark.unit
def test_current_corpus_preserves_paragraph_boundaries_and_metadata():
    corpus = Path(__file__).resolve().parents[2] / "data/knowledge_base"
    documents = load_documents(corpus)
    chunks = [
        chunk
        for document in documents
        for chunk in chunk_document(document, len, limit=1_000)
    ]
    assert len(documents) == 10
    assert len(chunks) == 22
    first = next(
        chunk for chunk in chunks if chunk.document_id == "billing-refunds"
    )
    assert (first.title, first.position, first.paragraph, first.part) == (
        "Refunds And Duplicate Payments",
        1,
        1,
        1,
    )
    assert "30 calendar days" in first.text
    assert first.encoder_input.endswith(first.text)


@pytest.mark.unit
def test_split_prefers_sentence_and_falls_back_to_words_with_title_budget():
    text = "This is short. A very long sentence must split."
    document = Document("source", "Title", (text,), "hash")

    def count(value):
        return len(value.split()) + 2

    chunks = list(chunk_document(document, count, limit=7))
    assert [chunk.text for chunk in chunks] == [
        "This is short.",
        "A very long sentence",
        "must split.",
    ]
    assert [chunk.part for chunk in chunks] == [1, 2, 3]
    assert all(count(chunk.encoder_input) <= 7 for chunk in chunks)
    assert " ".join(chunk.text for chunk in chunks) == text


@pytest.mark.unit
def test_long_unbroken_span_keeps_every_character():
    document = Document("source", "Title", ("abcdefghijkl",), "hash")
    chunks = list(chunk_document(document, len, limit=12))
    assert "".join(chunk.text for chunk in chunks) == document.paragraphs[0]
    assert [chunk.text for chunk in chunks] == ["abcde", "fghij", "kl"]
