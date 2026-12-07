"""Deterministic YouTube search with explicit backend provenance."""

from keep.media import youtube
from keep.schemas import YouTubeSearchResult


def youtube_search(
    query: str,
    max_results: int = 10,
    order: str = "relevance",
    duration: str | None = None,
    published_after: str | None = None,
    published_before: str | None = None,
    channel_id: str | None = None,
    region_code: str | None = None,
    hd_only: bool = False,
    video_caption: str | None = None,
    resource_type: str = "video",
    page_token: str | None = None,
    api_key: str | None = None,
    force_backend: str | None = None,
) -> YouTubeSearchResult:
    return youtube.youtube_search(
        query=query,
        max_results=max_results,
        order=order,
        duration=duration,
        published_after=published_after,
        published_before=published_before,
        channel_id=channel_id,
        region_code=region_code,
        hd_only=hd_only,
        video_caption=video_caption,
        resource_type=resource_type,
        page_token=page_token,
        api_key=api_key,
        force_backend=force_backend,
    )
