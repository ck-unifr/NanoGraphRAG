"""Document loader tests mirror the scraping notebook's CSV contract."""

from __future__ import annotations

from pathlib import Path

import pytest

from nanographrag.ingestion.loader import CsvDocumentLoader, TextDocumentLoader


def test_csv_loader_filters_status_empty_text_and_duplicate_urls(tmp_path: Path) -> None:
    source = tmp_path / "dataset.csv"
    source.write_text(
        "title,url,status,full_text,type\n"
        "A,https://a.test,success, First article ,article\n"
        "duplicate,https://a.test,success,Duplicate,article\n"
        "failed,https://b.test,failed_download,Ignored,article\n"
        "empty,https://c.test,success,   ,article\n"
        "No URL,,ok,Video transcript,video\n",
        encoding="utf-8",
    )

    documents = CsvDocumentLoader(source).load()

    assert [document.text for document in documents] == [
        "First article",
        "Video transcript",
    ]
    assert documents[0].metadata["title"] == "A"
    assert "full_text" not in documents[0].metadata


def test_csv_loader_accepts_files_without_status_column(tmp_path: Path) -> None:
    source = tmp_path / "dataset.csv"
    source.write_text("full_text,title\nContent,Title\n", encoding="utf-8")

    assert len(CsvDocumentLoader(source).load()) == 1


def test_csv_loader_validates_required_text_column(tmp_path: Path) -> None:
    source = tmp_path / "dataset.csv"
    source.write_text("title,url\nA,https://a.test\n", encoding="utf-8")

    with pytest.raises(ValueError, match="full_text"):
        CsvDocumentLoader(source).load()


def test_csv_loader_applies_limit_after_cleaning(tmp_path: Path) -> None:
    source = tmp_path / "dataset.csv"
    source.write_text(
        "full_text,status\nIgnored,failed\nOne,success\nTwo,success\n",
        encoding="utf-8",
    )

    documents = CsvDocumentLoader(source, limit=1).load()

    assert [document.text for document in documents] == ["One"]


def test_text_loader_reads_supported_files_in_stable_order(tmp_path: Path) -> None:
    (tmp_path / "b.md").write_text("B", encoding="utf-8")
    (tmp_path / "a.txt").write_text("A", encoding="utf-8")
    (tmp_path / "skip.json").write_text("{}", encoding="utf-8")

    documents = TextDocumentLoader(tmp_path).load()

    assert [document.text for document in documents] == ["A", "B"]
    assert [document.metadata["path"] for document in documents] == [
        str(tmp_path / "a.txt"),
        str(tmp_path / "b.md"),
    ]


def test_text_loader_rejects_missing_path(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        TextDocumentLoader(tmp_path / "missing").load()
