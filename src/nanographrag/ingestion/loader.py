"""Document-loading contracts and dependency-free implementations."""

from __future__ import annotations

import csv
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol

from nanographrag.models import Document


class DocumentLoader(Protocol):
    """Port implemented by every source-specific loader."""

    def load(self) -> list[Document]:
        """Load and validate source documents."""


class CsvDocumentLoader:
    """Load the dataset emitted by ``scrape_info.ipynb`` or ``collect_data.py``.

    Rows with failed statuses, empty text, or a repeated non-empty URL are removed.
    The limit is applied after cleaning so it consistently means usable documents.
    """

    def __init__(
        self,
        path: Path,
        text_column: str = "full_text",
        status_column: str = "status",
        success_statuses: Sequence[str] = ("success", "ok"),
        dedupe_column: str = "url",
        metadata_columns: Sequence[str] | None = None,
        limit: int | None = None,
        encoding: str = "utf-8-sig",
    ) -> None:
        if limit is not None and limit < 1:
            raise ValueError("limit must be greater than zero")
        self.path = Path(path)
        self.text_column = text_column
        self.status_column = status_column
        self.success_statuses = {item.strip().casefold() for item in success_statuses}
        self.dedupe_column = dedupe_column
        self.metadata_columns = tuple(metadata_columns) if metadata_columns else None
        self.limit = limit
        self.encoding = encoding

    def load(self) -> list[Document]:
        if not self.path.is_file():
            raise FileNotFoundError(f"CSV data file does not exist: {self.path}")

        with self.path.open(encoding=self.encoding, newline="") as handle:
            reader = csv.DictReader(handle)
            columns = tuple(reader.fieldnames or ())
            if self.text_column not in columns:
                raise ValueError(f"CSV data is missing required column: {self.text_column}")
            rows = list(reader)

        selected_metadata = (
            self.metadata_columns
            if self.metadata_columns is not None
            else tuple(column for column in columns if column != self.text_column)
        )
        documents: list[Document] = []
        seen_values: set[str] = set()
        has_status = self.status_column in columns
        has_dedupe = self.dedupe_column in columns

        for row in rows:
            if has_status:
                status = str(row.get(self.status_column) or "").strip().casefold()
                if status not in self.success_statuses:
                    continue
            text = str(row.get(self.text_column) or "").strip()
            if not text:
                continue
            if has_dedupe:
                dedupe_value = str(row.get(self.dedupe_column) or "").strip()
                if dedupe_value and dedupe_value in seen_values:
                    continue
                if dedupe_value:
                    seen_values.add(dedupe_value)
            metadata = {
                column: str(row.get(column) or "").strip()
                for column in selected_metadata
                if column in columns
            }
            documents.append(Document(text=text, metadata=metadata))
            if self.limit is not None and len(documents) >= self.limit:
                break
        return documents


class TextDocumentLoader:
    """Load one text file or a directory of UTF-8 text/Markdown files."""

    def __init__(
        self,
        path: Path,
        extensions: Sequence[str] = (".txt", ".md"),
        recursive: bool = True,
        encoding: str = "utf-8",
    ) -> None:
        self.path = Path(path)
        self.extensions = tuple(
            extension.casefold() if extension.startswith(".") else f".{extension.casefold()}"
            for extension in extensions
        )
        self.recursive = recursive
        self.encoding = encoding

    def _files(self) -> Iterable[Path]:
        if not self.path.exists():
            raise FileNotFoundError(f"document path does not exist: {self.path}")
        if self.path.is_file():
            if self.path.suffix.casefold() not in self.extensions:
                raise ValueError(f"unsupported text file extension: {self.path.suffix}")
            return (self.path,)
        iterator = self.path.rglob("*") if self.recursive else self.path.glob("*")
        return sorted(
            path
            for path in iterator
            if path.is_file() and path.suffix.casefold() in self.extensions
        )

    def load(self) -> list[Document]:
        documents: list[Document] = []
        for path in self._files():
            text = path.read_text(encoding=self.encoding).strip()
            if not text:
                continue
            documents.append(
                Document(
                    text=text,
                    metadata={"path": str(path.resolve()), "title": path.stem},
                )
            )
        return documents
