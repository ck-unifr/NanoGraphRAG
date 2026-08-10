"""Text splitting behavior is deterministic and preserves provenance."""

from __future__ import annotations

import pytest

from nanographrag.ingestion.splitter import SlidingWindowTextSplitter
from nanographrag.models import Document


@pytest.mark.parametrize(
    ("chunk_size", "overlap"),
    [(0, 0), (-1, 0), (10, -1), (10, 10), (10, 11)],
)
def test_splitter_validates_window(chunk_size: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        SlidingWindowTextSplitter(chunk_size=chunk_size, chunk_overlap=overlap)


def test_short_document_produces_one_chunk_with_metadata() -> None:
    document = Document(text="Short text", metadata={"title": "A"})
    splitter = SlidingWindowTextSplitter(chunk_size=100, chunk_overlap=10)

    chunks = splitter.split(document)

    assert len(chunks) == 1
    assert chunks[0].text == "Short text"
    assert chunks[0].document_id == document.id
    assert chunks[0].metadata == {"title": "A"}


def test_splitter_prefers_paragraph_boundary_and_applies_overlap() -> None:
    document = Document(text="First paragraph.\n\nSecond paragraph is longer.")
    splitter = SlidingWindowTextSplitter(chunk_size=25, chunk_overlap=5)

    chunks = splitter.split(document)

    assert chunks[0].text == "First paragraph."
    assert "paragraph" in chunks[1].text
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert all(len(chunk.text) <= 25 for chunk in chunks)


def test_split_many_keeps_document_order() -> None:
    documents = [Document(text="A"), Document(text="B")]
    splitter = SlidingWindowTextSplitter(chunk_size=10, chunk_overlap=0)

    chunks = splitter.split_many(documents)

    assert [chunk.text for chunk in chunks] == ["A", "B"]
