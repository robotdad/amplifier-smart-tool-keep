"""Deterministic acquisition orchestration with durable deduplication."""

import hashlib
from pathlib import Path
from urllib.parse import urlsplit

from keep.acquisition.capture import ingest_capture
from keep.acquisition.web import AcquiredContent, fetch_web
from keep.index.cache import IndexCache
from keep.schemas import ItemFrontmatter, ItemMetadata, KeepError, SaveResult
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, canonicalize_url, now_iso, slugify_item_id


async def acquire_url(url: str) -> AcquiredContent:
    """Single dispatch point for future media and authenticated transports."""
    host = (urlsplit(url).hostname or "").lower()
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
        raise KeepError(
            "media-not-available",
            "YouTube acquisition is not implemented in Phase 1.",
            "Supply a transcript capture; native media acquisition follows in Phase 2.",
        )
    return await fetch_web(url)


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
) -> SaveResult:
    store = LibraryStore(open_backend(library))
    marker = store.require_sentinel()
    if target is None and from_file is None and capture is None:
        raise KeepError(
            "save-input-required", "No source was supplied.", "Pass a URL, file path or caller-supplied capture."
        )
    index = IndexCache(marker.library_id)
    index.sync(store)
    remote_target = (
        str(target) if target is not None and str(target).lower().startswith(("http://", "https://")) else None
    )
    local = Path(from_file) if from_file is not None else None
    if local is None and target is not None and remote_target is None:
        local = Path(target)
    raw_capture = capture.encode("utf-8") if isinstance(capture, str) else capture or b""
    source_url = (
        source
        or remote_target
        or (local.resolve().as_uri() if local else f"capture:sha256:{hashlib.sha256(raw_capture).hexdigest()}")
    )
    canonical = canonicalize_url(source_url)
    existing = index.find_by_canonical_url(canonical)
    if existing and not refresh:
        front, metadata, _ = store.read_item(existing)
        result = SaveResult(
            item_id=front.id,
            status="already_saved",
            title=front.title,
            source=front.source,
            source_type=front.source_type,
            markdown_path=store.markdown_path(front.id),
            transport=metadata.transport,
            assets_saved=sum(asset.status == "saved" for asset in metadata.assets),
            assets_failed=sum(asset.status == "failed" for asset in metadata.assets),
            media_file=front.media_file,
        )
    else:
        if local is not None or capture is not None:
            content = await ingest_capture(
                local if local is not None else capture or "",
                source_url if source or remote_target else None,
                title,
                author,
                format,
            )
            if not (source or remote_target) and (
                local is not None or content.source.startswith(("http://", "https://"))
            ):
                source_url = content.source
                canonical = canonicalize_url(source_url)
        elif target is not None:
            content = await acquire_url(str(target))
        else:
            raise KeepError(
                "save-input-required", "No source was supplied.", "Pass a URL, file path or caller-supplied capture."
            )
        content.title = title or content.title
        content.author = author or content.author
        collected = now_iso()
        digest = hashlib.sha256(content.body.encode("utf-8")).hexdigest()
        item_id = slugify_item_id(content.title, source_url, content.published or collected)
        front = ItemFrontmatter(
            id=item_id,
            title=content.title,
            source=canonical,
            source_type=content.source_type,
            site=urlsplit(source_url).hostname,
            author=content.author,
            published=content.published,
            collected=collected,
            content_hash=digest,
        )
        metadata = ItemMetadata(
            id=item_id,
            canonical_url=canonical,
            original_url=source_url,
            transport=content.transport,
            content_hash=digest,
            collected_at=collected,
            updated_at=collected,
            assets=content.asset_records,
        )
        result = store.save_item(front, metadata, content.body, content.assets, refresh)
        index.sync(store)
    if enrich:
        result.enrichment_skipped_reason = (
            "Enrichment is not available in Phase 1. Configure an amplifier-agent provider "
            "(for example OPENAI_API_KEY) and run keep enrich " + result.item_id + " when Phase 4 is installed."
        )
    return result
