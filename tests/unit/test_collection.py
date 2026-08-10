"""Data collection tests cover the reusable form of ``scrape_info.ipynb``."""

from __future__ import annotations

import csv
import sys
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nanographrag import collection
from nanographrag.collection import (
    CollectionError,
    CollectionPipeline,
    ContentResult,
    SearchHit,
    SerpApiSearchProvider,
    TrafilaturaArticleFetcher,
    YouTubeTranscriptFetcher,
    extract_youtube_id,
    write_dataset,
)
from nanographrag.ingestion.loader import CsvDocumentLoader


class FakeSearchRequest:
    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = payload
        self.params: Mapping[str, Any] | None = None

    def __call__(self, params: Mapping[str, Any]) -> Mapping[str, Any]:
        self.params = params
        return self.payload


def test_serpapi_provider_maps_articles_and_videos() -> None:
    request = FakeSearchRequest(
        {
            "organic_results": [
                {
                    "title": "Article",
                    "snippet": "Snippet",
                    "source": "Publisher",
                    "date": "2026-01-01",
                    "link": "https://article.test",
                },
                {"title": "Ignored by limit", "link": "https://ignored.test"},
            ],
            "inline_videos": [
                {
                    "title": "Video",
                    "channel": "Channel",
                    "link": "https://youtu.be/abcdefghijk",
                }
            ],
        }
    )
    provider = SerpApiSearchProvider("api-key", request=request)

    hits = provider.search("AI copyright", limit=1)

    assert [(hit.title, hit.kind) for hit in hits] == [
        ("Article", "article"),
        ("Video", "video"),
    ]
    assert request.params is not None
    assert request.params["api_key"] == "api-key"
    assert request.params["q"] == "AI copyright"


class StubProvider:
    def search(self, query: str, limit: int) -> list[SearchHit]:
        del limit
        return [
            SearchHit(query, "Article", "https://article.test", "article"),
            SearchHit(query, "Duplicate", "https://article.test", "article"),
            SearchHit(query, "Video", "https://youtu.be/abcdefghijk", "video"),
        ]


class StubFetcher:
    def __init__(self, prefix: str, fail: bool = False) -> None:
        self.prefix = prefix
        self.fail = fail

    def fetch(self, url: str) -> ContentResult:
        if self.fail:
            raise RuntimeError("unavailable")
        return ContentResult(text=f"{self.prefix}:{url}", status="success")


def test_collection_pipeline_deduplicates_and_isolates_fetch_errors() -> None:
    pipeline = CollectionPipeline(
        search_provider=StubProvider(),
        article_fetcher=StubFetcher("article"),
        video_fetcher=StubFetcher("video", fail=True),
        max_workers=2,
    )

    items = pipeline.collect(["first", "second"], results_per_query=3)

    assert len(items) == 2
    assert items[0].status == "success"
    assert items[1].status == "error:RuntimeError"
    assert items[1].full_text == ""


def test_write_dataset_is_compatible_with_csv_loader(tmp_path: Path) -> None:
    pipeline = CollectionPipeline(
        StubProvider(), StubFetcher("article"), StubFetcher("video"), max_workers=1
    )
    items = pipeline.collect(["AI"], results_per_query=2)
    output = write_dataset(items, tmp_path / "nested" / "dataset.csv")

    documents = CsvDocumentLoader(output).load()
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 2
    assert len(documents) == 2
    assert rows[0]["text_length"] == str(len(rows[0]["full_text"]))


def test_extract_youtube_id_supports_common_urls() -> None:
    assert extract_youtube_id("https://www.youtube.com/watch?v=abcdefghijk") == "abcdefghijk"
    assert extract_youtube_id("https://youtu.be/abcdefghijk?t=1") == "abcdefghijk"
    assert extract_youtube_id("https://example.test/video") is None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("", "Title", "https://a.test", "article"), "query"),
        (("query", "Title", "", "article"), "URL"),
        (("query", "Title", "https://a.test", "podcast"), "kind"),
    ],
)
def test_search_hit_validates_required_fields(arguments, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        SearchHit(*arguments)


def test_serpapi_provider_validates_key_query_limit_and_provider_error() -> None:
    with pytest.raises(ValueError, match="key"):
        SerpApiSearchProvider(" ")

    provider = SerpApiSearchProvider("key", request=lambda params: {"error": "quota"})
    assert provider.search(" ", 1) == []
    with pytest.raises(ValueError, match="limit"):
        provider.search("query", 0)
    with pytest.raises(CollectionError, match="quota"):
        provider.search("query", 1)


def test_serpapi_provider_ignores_results_without_urls() -> None:
    provider = SerpApiSearchProvider(
        "key",
        request=lambda params: {
            "organic_results": [{"title": "No link"}],
            "inline_videos": [{"title": "No link"}],
        },
    )

    assert provider.search("query", 2) == []


def test_serpapi_default_request_uses_lazy_optional_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class GoogleSearch:
        def __init__(self, params: Mapping[str, Any]) -> None:
            assert params["q"] == "query"

        def get_dict(self) -> Mapping[str, Any]:
            return {"organic_results": []}

    monkeypatch.setitem(sys.modules, "serpapi", SimpleNamespace(GoogleSearch=GoogleSearch))

    assert SerpApiSearchProvider("key").search("query", 1) == []


def test_article_fetcher_maps_download_and_extraction_states(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    downloaded: list[str | None] = [None, "html", "html"]
    extracted: list[str | None] = [None, "  Article text  "]
    fake_module = SimpleNamespace(
        fetch_url=lambda url: downloaded.pop(0),
        extract=lambda html, **kwargs: extracted.pop(0),
    )
    sleeps: list[float] = []
    monkeypatch.setitem(sys.modules, "trafilatura", fake_module)
    monkeypatch.setattr(collection.time, "sleep", sleeps.append)
    fetcher = TrafilaturaArticleFetcher(delay_seconds=0.25)

    assert fetcher.fetch("https://a.test").status == "failed_download"
    assert fetcher.fetch("https://a.test").status == "failed_extraction"
    assert fetcher.fetch("https://a.test").text == "Article text"
    assert sleeps == [0.25, 0.25, 0.25]


def test_article_fetcher_rejects_negative_delay() -> None:
    with pytest.raises(ValueError, match="delay"):
        TrafilaturaArticleFetcher(-1)


def test_youtube_fetcher_maps_invalid_success_and_empty_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcripts = [
        [SimpleNamespace(text="First"), SimpleNamespace(text="Second")],
        [],
    ]

    class YouTubeTranscriptApi:
        def fetch(self, video_id: str, languages: list[str]):
            assert video_id == "abcdefghijk"
            assert languages[0] == "en"
            return transcripts.pop(0)

    monkeypatch.setitem(
        sys.modules,
        "youtube_transcript_api",
        SimpleNamespace(YouTubeTranscriptApi=YouTubeTranscriptApi),
    )
    fetcher = YouTubeTranscriptFetcher()

    assert fetcher.fetch("https://example.test").status == "invalid_video_url"
    success = fetcher.fetch("https://youtu.be/abcdefghijk")
    empty = fetcher.fetch("https://youtu.be/abcdefghijk")

    assert success.text == "First Second"
    assert success.video_id == "abcdefghijk"
    assert empty.status == "empty_transcript"


def test_collection_pipeline_validates_limits_and_ignores_blank_queries() -> None:
    with pytest.raises(ValueError, match="max_workers"):
        CollectionPipeline(StubProvider(), StubFetcher("a"), StubFetcher("v"), 0)
    pipeline = CollectionPipeline(StubProvider(), StubFetcher("a"), StubFetcher("v"), max_workers=1)

    assert pipeline.collect([" "]) == []
    with pytest.raises(ValueError, match="results_per_query"):
        pipeline.collect(["query"], results_per_query=0)
