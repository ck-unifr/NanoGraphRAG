"""Reusable web collection pipeline extracted from ``scrape_info.ipynb``.

Third-party scraping libraries are imported only by their concrete adapters. The
orchestrator itself uses small protocols, so unit tests and custom data sources do
not need SerpAPI, Trafilatura, or YouTube packages installed.
"""

from __future__ import annotations

import csv
import re
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast


class CollectionError(RuntimeError):
    """Raised for provider-level collection failures."""


@dataclass(frozen=True)
class SearchHit:
    query: str
    title: str
    url: str
    kind: str
    snippet: str = ""
    source: str = ""
    date: str = ""

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise ValueError("search query must not be empty")
        if not self.url.strip():
            raise ValueError("search result URL must not be empty")
        if self.kind not in {"article", "video"}:
            raise ValueError("search result kind must be article or video")


@dataclass(frozen=True)
class ContentResult:
    text: str
    status: str
    video_id: str = ""


@dataclass(frozen=True)
class CollectedItem:
    hit: SearchHit
    full_text: str
    status: str
    video_id: str = ""

    def to_row(self) -> dict[str, Any]:
        return {
            "query": self.hit.query,
            "title": self.hit.title,
            "snippet": self.hit.snippet,
            "source": self.hit.source,
            "date": self.hit.date,
            "url": self.hit.url,
            "type": self.hit.kind,
            "full_text": self.full_text,
            "video_id": self.video_id,
            "status": self.status,
            "text_length": len(self.full_text),
        }


class SearchProvider(Protocol):
    def search(self, query: str, limit: int) -> list[SearchHit]:
        """Return normalized article and video search hits."""


class ContentFetcher(Protocol):
    def fetch(self, url: str) -> ContentResult:
        """Fetch clean text for one URL."""


SearchRequest = Callable[[Mapping[str, Any]], Mapping[str, Any]]


class SerpApiSearchProvider:
    """Small adapter around ``google-search-results``."""

    def __init__(self, api_key: str, request: SearchRequest | None = None) -> None:
        if not api_key.strip():
            raise ValueError("SerpAPI key must not be empty")
        self.api_key = api_key.strip()
        self._request = request or self._default_request

    @staticmethod
    def _default_request(params: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            from serpapi import GoogleSearch  # type: ignore[import-untyped]
        except ImportError as error:
            raise CollectionError(
                "web collection requires the 'collection' optional dependencies"
            ) from error
        return cast(Mapping[str, Any], GoogleSearch(dict(params)).get_dict())

    def search(self, query: str, limit: int) -> list[SearchHit]:
        query = query.strip()
        if not query:
            return []
        if limit < 1:
            raise ValueError("search result limit must be greater than zero")
        payload = self._request(
            {
                "engine": "google",
                "q": query,
                "google_domain": "google.com",
                "hl": "en",
                "gl": "us",
                "api_key": self.api_key,
            }
        )
        if payload.get("error"):
            raise CollectionError(f"SerpAPI request failed: {payload['error']}")

        hits: list[SearchHit] = []
        for item in list(payload.get("organic_results") or [])[:limit]:
            url = str(item.get("link") or "").strip()
            if not url:
                continue
            hits.append(
                SearchHit(
                    query=query,
                    title=str(item.get("title") or "").strip(),
                    url=url,
                    kind="article",
                    snippet=str(item.get("snippet") or "").strip(),
                    source=str(item.get("source") or "").strip(),
                    date=str(item.get("date") or "").strip(),
                )
            )
        for item in list(payload.get("inline_videos") or []):
            url = str(item.get("link") or "").strip()
            if not url:
                continue
            hits.append(
                SearchHit(
                    query=query,
                    title=str(item.get("title") or "").strip(),
                    url=url,
                    kind="video",
                    source=str(item.get("channel") or "").strip(),
                )
            )
        return hits


class TrafilaturaArticleFetcher:
    """Extract article text with the settings validated in the notebook."""

    def __init__(self, delay_seconds: float = 0.0) -> None:
        if delay_seconds < 0:
            raise ValueError("delay_seconds must not be negative")
        self.delay_seconds = delay_seconds

    def fetch(self, url: str) -> ContentResult:
        try:
            import trafilatura
        except ImportError as error:
            raise CollectionError(
                "article extraction requires the 'collection' optional dependencies"
            ) from error
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return ContentResult(text="", status="failed_download")
        text = trafilatura.extract(
            downloaded,
            include_comments=False,
            include_tables=True,
            no_fallback=False,
            favor_precision=False,
            deduplicate=True,
        )
        cleaned = str(text or "").strip()
        return ContentResult(
            text=cleaned,
            status="success" if cleaned else "failed_extraction",
        )


_YOUTUBE_PATTERNS = (
    re.compile(r"youtube\.com/watch\?[^#]*\bv=([a-zA-Z0-9_-]{11})"),
    re.compile(r"youtube\.com/(?:shorts|embed)/([a-zA-Z0-9_-]{11})"),
    re.compile(r"youtu\.be/([a-zA-Z0-9_-]{11})"),
)


def extract_youtube_id(url: str) -> str | None:
    for pattern in _YOUTUBE_PATTERNS:
        match = pattern.search(url)
        if match:
            return match.group(1)
    return None


class YouTubeTranscriptFetcher:
    """Fetch and join an English YouTube transcript."""

    def fetch(self, url: str) -> ContentResult:
        video_id = extract_youtube_id(url)
        if not video_id:
            return ContentResult(text="", status="invalid_video_url")
        try:
            from youtube_transcript_api import YouTubeTranscriptApi
        except ImportError as error:
            raise CollectionError(
                "video transcripts require the 'collection' optional dependencies"
            ) from error
        transcript = YouTubeTranscriptApi().fetch(video_id, languages=["en", "en-US", "en-GB"])
        text = " ".join(str(item.text) for item in transcript).strip()
        return ContentResult(
            text=text,
            status="success" if text else "empty_transcript",
            video_id=video_id,
        )


class CollectionPipeline:
    """Search, deduplicate, and enrich results while preserving failures."""

    def __init__(
        self,
        search_provider: SearchProvider,
        article_fetcher: ContentFetcher,
        video_fetcher: ContentFetcher,
        max_workers: int = 5,
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be greater than zero")
        self.search_provider = search_provider
        self.article_fetcher = article_fetcher
        self.video_fetcher = video_fetcher
        self.max_workers = max_workers

    def collect(self, queries: Sequence[str], results_per_query: int = 10) -> list[CollectedItem]:
        if results_per_query < 1:
            raise ValueError("results_per_query must be greater than zero")
        hits: list[SearchHit] = []
        seen_urls: set[str] = set()
        for raw_query in queries:
            query = raw_query.strip()
            if not query:
                continue
            for hit in self.search_provider.search(query, results_per_query):
                if hit.url in seen_urls:
                    continue
                seen_urls.add(hit.url)
                hits.append(hit)

        items: list[CollectedItem | None] = [None] * len(hits)
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self._fetch, hit): index for index, hit in enumerate(hits)}
            for future in as_completed(futures):
                index = futures[future]
                items[index] = future.result()
        return [item for item in items if item is not None]

    def _fetch(self, hit: SearchHit) -> CollectedItem:
        fetcher = self.video_fetcher if hit.kind == "video" else self.article_fetcher
        try:
            result = fetcher.fetch(hit.url)
        except Exception as error:  # Each URL is an independent collection unit.
            return CollectedItem(
                hit=hit,
                full_text="",
                status=f"error:{type(error).__name__}",
                video_id=extract_youtube_id(hit.url) or "",
            )
        return CollectedItem(
            hit=hit,
            full_text=result.text.strip(),
            status=result.status,
            video_id=result.video_id or (extract_youtube_id(hit.url) or ""),
        )


_DATASET_COLUMNS = (
    "query",
    "title",
    "snippet",
    "source",
    "date",
    "url",
    "type",
    "full_text",
    "video_id",
    "status",
    "text_length",
)


def write_dataset(items: Sequence[CollectedItem], output_file: Path) -> Path:
    """Write a loader-compatible UTF-8 CSV, including failed row diagnostics."""

    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_DATASET_COLUMNS)
        writer.writeheader()
        writer.writerows(item.to_row() for item in items)
    return output_file
