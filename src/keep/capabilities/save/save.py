"""Deterministic acquisition orchestration with durable deduplication."""

import hashlib
from pathlib import Path
import sys
from urllib.parse import urlsplit

from keep.acquisition.browser import PolitePacer, acquire_browser, select_browser_transport
from keep.acquisition.capture import ingest_capture
from keep.acquisition.web import AcquiredContent, fetch_web
from keep.index.cache import IndexCache
from keep.intelligence.interface import Intelligence
from keep.media import youtube
from keep.schemas import (
    AgentProvider,
    ImageFormat,
    ItemFrontmatter,
    ItemMetadata,
    KeepError,
    ReasoningEffort,
    SaveResult,
)
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, canonicalize_url, now_iso, slugify_item_id


async def acquire_url(url: str) -> AcquiredContent:
    """Single dispatch point for direct acquisition."""
    if youtube.is_media_url(url):
        return youtube.acquire_media(url)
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
    image_format: ImageFormat = "jpg",
    chapter_offset: float = 0.0,
    include_chapters: bool = True,
    keep_video: bool = False,
    keep_audio: bool = False,
    cookies_file: str | Path | None = None,
    languages: list[str] | None = None,
    transport: str = "auto",
    pacer: PolitePacer | None = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    intelligence: Intelligence | None = None,
) -> SaveResult:
    from keep import lib

    if transport not in ("auto", "direct", "browser-bridge", "browser-profile"):
        raise KeepError(
            "transport-invalid", "Unknown save transport.", "Use auto, direct, browser-bridge or browser-profile."
        )
    store = LibraryStore(open_backend(library))
    marker = store.require_sentinel()
    if target is None and from_file is None and capture is None:
        raise KeepError(
            "save-input-required", "No source was supplied.", "Pass a URL, file path or caller-supplied capture."
        )
    index = IndexCache(marker.library_id)
    index.sync(store)
    target_id = str(target) if target is not None and str(target) in store.list_item_ids() else None
    if target_id:
        target = store.read_item(target_id)[0].source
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
    if existing and (not refresh or keep_video or keep_audio):
        front, metadata, body = store.read_item(existing)
        if keep_video or keep_audio:
            if front.source_type not in ("video", "podcast"):
                raise KeepError("media-item-required", "This item is not media.", "Select a saved video or podcast.")
            requested_video = keep_video and not any(
                asset.role == "video" and asset.status == "saved" for asset in metadata.assets
            )
            requested_audio = keep_audio and not any(
                asset.role == "audio" and asset.status == "saved" for asset in metadata.assets
            )
            assets, records, media_file = youtube.media_assets(
                front.source, requested_video, requested_audio, cookies_file
            )
            for path, data in assets.items():
                store.backend.write_bytes_atomic(f"items/{front.id}/{path}", data)
            if records:
                front.media_file = media_file if requested_video or not front.media_file else front.media_file
                metadata.assets.extend(records)
                metadata.extra["media_file"] = front.media_file
                metadata.updated_at = now_iso()
                store.write_item_update(front, metadata, body)
                index.sync(store)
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
            if youtube.is_media_url(str(target)):
                content = youtube.acquire_media(
                    str(target),
                    image_format=image_format,
                    chapter_offset=chapter_offset,
                    include_chapters=include_chapters,
                    keep_video=keep_video,
                    keep_audio=keep_audio,
                    cookies_file=cookies_file,
                    languages=languages,
                )
            else:
                if transport in ("auto", "direct"):
                    try:
                        content = await acquire_url(str(target))
                    except KeepError as error:
                        if transport == "direct" or error.code not in (
                            "access-blocked",
                            "fetch-failed",
                            "content-empty",
                        ):
                            raise
                        try:
                            browser = select_browser_transport("auto", pacer)
                        except KeepError:
                            raise error from None
                        profile = getattr(browser, "profile_dir", None)
                        if profile is not None and not profile.is_dir():
                            raise error from None
                        root = store.backend.resolve_local_path("")
                        if (
                            root is not None
                            and profile is not None
                            and profile.resolve().is_relative_to(root.resolve())
                        ):
                            raise KeepError(
                                "profile-inside-library",
                                "Browser profile cannot be inside the library.",
                                "Set KEEP_STATE_DIR outside the library.",
                            ) from None
                        content = await acquire_browser(str(target), browser)
                else:
                    browser = select_browser_transport(transport, pacer)
                    root = store.backend.resolve_local_path("")
                    profile = getattr(browser, "profile_dir", None)
                    if root is not None and profile is not None and profile.resolve().is_relative_to(root.resolve()):
                        raise KeepError(
                            "profile-inside-library",
                            "Browser profile cannot be inside the library.",
                            "Set KEEP_STATE_DIR outside the library.",
                        )
                    content = await acquire_browser(str(target), browser)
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
            **(content.video_fields if isinstance(content, youtube.MediaContent) else {}),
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
            chapters=content.chapters if isinstance(content, youtube.MediaContent) else [],
            extra=content.media_metadata if isinstance(content, youtube.MediaContent) else {},
        )
        files = dict(content.assets)
        if isinstance(content, youtube.MediaContent) and content.vtt is not None:
            files["source.vtt"] = content.vtt.encode("utf-8")
        result = store.save_item(front, metadata, content.body, files, refresh)
        if isinstance(content, youtube.MediaContent):
            result.warnings.extend(content.warnings)
        index.sync(store)
    if enrich:
        try:
            await lib.enrich_item(
                result.item_id,
                library=library,
                agent_provider=agent_provider,
                model=model,
                reasoning_effort=reasoning_effort,
                intelligence=intelligence,
            )
            result.enriched = True
            result.title = store.read_item(result.item_id)[0].title
        except KeepError as error:
            result.enrichment_skipped_reason = (
                f"Saved successfully; enrichment did not complete: {error} "
                f"Install keep[amplifier-agent], configure provider credentials (for example OPENAI_API_KEY), "
                f"then run keep enrich {result.item_id} --library {store.backend.location}."
            )
            print(result.enrichment_skipped_reason, file=sys.stderr)
    return result
