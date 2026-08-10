"""Deterministic text splitting with source provenance."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from nanographrag.models import Document, TextChunk


class TextSplitter(Protocol):
    def split(self, document: Document) -> list[TextChunk]:
        """Split one document into ordered chunks."""


class SlidingWindowTextSplitter:
    """Split text near natural boundaries with a character overlap.

    Character windows avoid tokenizer dependencies and behave consistently for
    Chinese and English input. Boundaries are preferred only in the latter half of
    a window, preventing very small chunks when punctuation occurs near its start.
    """

    def __init__(
        self,
        chunk_size: int = 1200,
        chunk_overlap: int = 200,
        separators: Sequence[str] = ("\n\n", "\n", "。", ". ", "；", "; ", " "),
    ) -> None:
        if chunk_size < 1:
            raise ValueError("chunk_size must be greater than zero")
        if chunk_overlap < 0:
            raise ValueError("chunk_overlap must not be negative")
        if chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        if not separators or any(not separator for separator in separators):
            raise ValueError("separators must contain non-empty strings")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.separators = tuple(separators)

    def _boundary(self, text: str, start: int, hard_end: int) -> int:
        if hard_end >= len(text):
            return len(text)
        minimum = start + max(1, self.chunk_size // 2)
        for separator in self.separators:
            position = text.rfind(separator, minimum, hard_end)
            if position >= 0:
                return position + len(separator)
        return hard_end

    def split(self, document: Document) -> list[TextChunk]:
        text = document.text
        chunks: list[TextChunk] = []
        start = 0
        while start < len(text):
            hard_end = min(len(text), start + self.chunk_size)
            end = self._boundary(text, start, hard_end)
            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append(
                    TextChunk(
                        text=chunk_text,
                        document_id=document.id,
                        index=len(chunks),
                        metadata=document.metadata,
                    )
                )
            if end >= len(text):
                break
            next_start = max(0, end - self.chunk_overlap)
            # Whitespace at a boundary has no semantic value and can create a
            # repeated empty window when the overlap is zero.
            while next_start < end and text[next_start].isspace():
                next_start += 1
            start = next_start if next_start > start else end
        return chunks

    def split_many(self, documents: Sequence[Document]) -> list[TextChunk]:
        return [chunk for document in documents for chunk in self.split(document)]
