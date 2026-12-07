"""Top level entry point for the Keep library."""

from collections.abc import Sequence
from pathlib import Path

from keep.capabilities.doctor import doctor
from keep.capabilities.frames import frames
from keep.capabilities.index import index
from keep.capabilities.init import init as init_capability
from keep.capabilities.intelligence_models import intelligence_models
from keep.capabilities.items import items
from keep.capabilities.save import save
from keep.capabilities.search import search
from keep.capabilities.storage import storage
from keep.capabilities.watch import watch
from keep.capabilities.yt_search import yt_search
from keep.core import manifest
from keep.core import skill as skill_module
from keep.index.cache import SortOrder
from keep.schemas import (
    DoctorReport,
    FramesResult,
    ImageFormat,
    IndexResult,
    InitResult,
    IntelligenceModels,
    ItemListResult,
    ItemSliceResult,
    Manifest,
    SaveResult,
    SearchResult,
    StorageStatus,
    WatchCheckResult,
    WatchRecord,
    YouTubeSearchResult,
)


def init_library(library: str | Path | None = None, create_parents: bool = True) -> InitResult:
    """Initialize a fresh library, or return its existing identity."""
    return init_capability.init_library(library, create_parents)


def storage_status(library: str | Path | None = None) -> StorageStatus:
    """Inspect storage reachability and library identity."""
    return storage.storage_status(library)


def storage_auth(
    library: str | Path | None = None,
    username: str | None = None,
    password: str | None = None,
    domain: str | None = None,
) -> StorageStatus:
    """Store SMB credentials in the native keyring and test access."""
    return storage.storage_auth(library, username, password, domain)


def storage_clear(library: str | Path | None = None) -> StorageStatus:
    """Remove saved native-keyring credentials, without changing environment secrets."""
    return storage.storage_clear(library)


async def run_doctor(library: str | Path | None = None) -> DoctorReport:
    """Inspect required library health and optional acquisition/intelligence dependencies."""
    return await doctor.run_doctor(library)


async def save_source(
    target: str | Path | None = None,
    library: str | Path | None = None,
    refresh: bool = False,
    from_file: str | Path | None = None,
    source: str | None = None,
    title: str | None = None,
    author: str | None = None,
    capture: bytes | str | None = None,
    format: str | None = None,
    enrich: bool = False,
    image_format: ImageFormat = "jpg",
    chapter_offset: float = 0.0,
    include_chapters: bool = True,
    keep_video: bool = False,
    keep_audio: bool = False,
    cookies_file: str | Path | None = None,
    languages: list[str] | None = None,
) -> SaveResult:
    """Save a direct URL or caller capture without overwriting an existing source by default."""
    return await save.save_source(
        target,
        library,
        refresh,
        from_file,
        source,
        title,
        author,
        capture,
        format,
        enrich,
        image_format=image_format,
        chapter_offset=chapter_offset,
        include_chapters=include_chapters,
        keep_video=keep_video,
        keep_audio=keep_audio,
        cookies_file=cookies_file,
        languages=languages,
    )


def extract_frames(
    item_id: str,
    at: Sequence[str | float | int] | str | float | int | None = None,
    time_range: str | tuple[str | float, str | float] | None = None,
    every_seconds: str | float | None = None,
    matching: str | None = None,
    image_format: ImageFormat = "jpg",
    force: bool = False,
    cookies_file: str | Path | None = None,
    library: str | Path | None = None,
) -> FramesResult:
    """Save selected frames, preferring local media and reusing nearby moments."""
    return frames.extract_frames(
        item_id=item_id,
        at=at,
        time_range=time_range,
        every_seconds=every_seconds,
        matching=matching,
        image_format=image_format,
        force=force,
        cookies_file=cookies_file,
        library=library,
    )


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
    """Search YouTube without credentials, or use API filters when configured."""
    return yt_search.youtube_search(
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


def watch_add(
    name: str,
    url: str,
    kind: watch.WatchKind | None = None,
    author: str | None = None,
    library: str | Path | None = None,
) -> WatchRecord:
    """Track a named feed, channel or site with per-source watermarks."""
    return watch.watch_add(name=name, url=url, kind=kind, author=author, library=library)


def watch_list(library: str | Path | None = None) -> list[WatchRecord]:
    """List tracked source records."""
    return watch.watch_list(library=library)


def watch_remove(watch_id: str, library: str | Path | None = None) -> bool:
    """Remove one tracked source; return whether it existed."""
    return watch.watch_remove(watch_id=watch_id, library=library)


async def watch_check(
    watch_id: str | None = None, limit: int | None = None, library: str | Path | None = None
) -> WatchCheckResult:
    """Save unseen structured-source items and advance only confirmed watermarks."""
    return await watch.watch_check(watch_id=watch_id, limit=limit, library=library)


def search_library(
    query: str | None = None,
    library: str | Path | None = None,
    url: str | None = None,
    tag: str | None = None,
    author: str | None = None,
    site: str | None = None,
    source_type: str | None = None,
    since: str | None = None,
    until: str | None = None,
    has_images: bool | None = None,
    sort: SortOrder = "relevance",
    limit: int = 20,
) -> SearchResult:
    """Search local FTS5/BM25 with metadata filters or canonical URL existence checks."""
    return search.search_library(
        query, library, url, tag, author, site, source_type, since, until, has_images, sort, limit
    )


def list_items(library: str | Path | None = None, limit: int = 20, sort: SortOrder = "chronological") -> ItemListResult:
    """List saved metadata, synced from durable library files."""
    return items.list_items(library, limit, sort)


def get_item(
    item_id: str, library: str | Path | None = None, offset: int = 0, limit: int = 8000, section: str | None = None
) -> ItemSliceResult:
    """Read a bounded character slice, optionally within one Markdown section."""
    return items.get_item(item_id, library, offset, limit, section)


def sync_index(library: str | Path | None = None, rebuild: bool = False) -> IndexResult:
    """Sync or rebuild this machine's disposable cache."""
    return index.sync_index(library, rebuild)


def list_intelligence_models() -> IntelligenceModels:
    """The models of the installed agent providers, each with its reasoning efforts, and what runs when given none."""
    return intelligence_models.list_intelligence_models()


def load_manifest() -> Manifest:
    """The tool's manifest as structured data, read from the SMART_TOOL.md shipped inside the package."""
    return manifest.load_manifest()


def skill(capability: str | None = None) -> str:
    """The tool's skill, or the named capability's own skill, wrapped so a reader knows where the tool's files are."""
    return skill_module.skill(capability)


def version() -> str:
    """The installed package's version, from its metadata."""
    return skill_module.version()
