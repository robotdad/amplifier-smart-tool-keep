"""Structured RSS, Atom and JSON Feed acquisition, including private feeds."""

import json

import feedparser
import httpx
from pydantic import BaseModel

from keep.schemas import KeepError


class FeedEntry(BaseModel):
    url: str
    title: str
    author: str | None = None
    published: str | None = None
    content_html: str | None = None


def parse_feed(data: bytes | str) -> list[FeedEntry]:
    try:
        raw = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        raw = None
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        entries = []
        for entry in raw["items"]:
            authors = entry.get("authors") or [entry.get("author") or {}]
            if url := entry.get("url") or entry.get("external_url"):
                entries.append(
                    FeedEntry(
                        url=url,
                        title=entry.get("title") or url,
                        author=", ".join(author["name"] for author in authors if author.get("name")) or None,
                        published=entry.get("date_published"),
                        content_html=entry.get("content_html") or entry.get("content_text"),
                    )
                )
        return entries
    parsed = feedparser.parse(data)
    if not parsed.version or (parsed.bozo and not parsed.entries):
        raise KeepError("feed-invalid", "The source is not a readable feed.", "Supply a valid RSS, Atom or JSON Feed.")
    return [
        FeedEntry(
            url=entry.link,
            title=entry.get("title") or entry.link,
            author=entry.get("author"),
            published=entry.get("published") or entry.get("updated"),
            content_html=entry.content[0].value if entry.get("content") else entry.get("summary"),
        )
        for entry in parsed.entries
        if entry.get("link")
    ]


async def fetch_feed(url: str) -> list[FeedEntry]:
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            response = await client.get(url)
            response.raise_for_status()
            return parse_feed(response.content)
    except httpx.HTTPError:
        raise KeepError(
            "feed-fetch-failed",
            "The feed could not be fetched.",
            "Check network access and the private member feed URL or its authentication.",
        ) from None


def read_feed(url: str) -> list[FeedEntry]:
    """Read structured sources for synchronous channel and watch discovery."""
    try:
        response = httpx.get(url, follow_redirects=True, timeout=30)
        response.raise_for_status()
        return parse_feed(response.content)
    except httpx.HTTPError:
        raise KeepError(
            "feed-fetch-failed", "The feed could not be fetched.", "Check feed URL, network and access."
        ) from None
