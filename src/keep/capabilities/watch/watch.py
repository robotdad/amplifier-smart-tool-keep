"""Incremental structured-source watching with confirmation-only watermarks."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from keep.acquisition.feeds import read_feed
from keep.media.youtube import is_youtube_url, list_channel_videos
from keep.schemas import KeepError, WatchCheckItem, WatchCheckResult, WatchRecord
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, canonicalize_url, now_iso

WatchKind = Literal["feed", "youtube_channel", "site_author", "site"]


def watch_add(
    name: str,
    url: str,
    kind: WatchKind | None = None,
    author: str | None = None,
    library: str | Path | None = None,
) -> WatchRecord:
    store = LibraryStore(open_backend(library))
    store.require_sentinel()
    if not name.strip() or urlsplit(url).scheme not in ("http", "https"):
        raise KeepError(
            "watch-invalid", "A watch needs a name and HTTP URL.", "Provide a descriptive name and source URL."
        )
    if kind is None:
        if is_youtube_url(url):
            kind = "youtube_channel"
        else:
            try:
                read_feed(url)
                kind = "feed"
            except KeepError:
                kind = "site_author" if author else "site"
    watch = WatchRecord(id=f"watch-{uuid4().hex}", name=name, url=url, kind=kind, author=author, created_at=now_iso())
    store.write_watch(watch)
    return watch


def watch_list(library: str | Path | None = None) -> list[WatchRecord]:
    return LibraryStore(open_backend(library)).list_watches()


def watch_remove(watch_id: str, library: str | Path | None = None) -> bool:
    store = LibraryStore(open_backend(library))
    watches = store.list_watches()
    if watch_id not in {watch.id for watch in watches}:
        return False
    store.delete_watch(watch_id)
    return True


async def watch_check(
    watch_id: str | None = None, limit: int | None = None, library: str | Path | None = None
) -> WatchCheckResult:
    # The facade is the only importer of capability modules, including composition.
    from keep import lib

    if limit is not None and limit < 1:
        raise KeepError("watch-limit-invalid", "Watch limit must be positive.", "Omit limit or supply at least 1.")
    store = LibraryStore(open_backend(library))
    watches = [store.read_watch(watch_id)] if watch_id else store.list_watches()
    existing = {store.read_item(item_id)[1].canonical_url for item_id in store.list_item_ids()}
    results: list[WatchCheckItem] = []
    attempted = 0
    for watch in watches:
        result = WatchCheckItem(watch_id=watch.id, name=watch.name)
        results.append(result)
        if watch.kind not in ("feed", "youtube_channel"):
            result.errors.append("Unstructured source: use model-backed fetch when available; no watermark advanced.")
            continue
        try:
            entries = list_channel_videos(watch.url) if watch.kind == "youtube_channel" else read_feed(watch.url)
        except KeepError as error:
            result.errors.append(str(error))
            continue
        candidates = list(dict.fromkeys(canonicalize_url(entry.url) for entry in entries))
        result.discovered = len(candidates)
        unseen = [url for url in candidates if url not in watch.seen_urls and url not in existing]
        result.skipped = len(candidates) - len(unseen)
        for index, url in enumerate(unseen):
            if limit is not None and attempted >= limit:
                result.capped = True
                result.remaining_candidates = len(unseen) - index
                break
            attempted += 1
            try:
                saved = await lib.save_source(url, library=library)
                if not saved.saved:
                    raise KeepError("watch-save-unconfirmed", "Item was not confirmed saved.", "Retry the source.")
            except KeepError as error:
                result.failed += 1
                result.errors.append(str(error))
                continue
            result.saved += 1
            result.saved_item_ids.append(saved.item_id)
            canonical = canonicalize_url(saved.source)
            watch.seen_urls = list(dict.fromkeys([*watch.seen_urls, url, canonical]))
            watch.last_checked_at = now_iso()
            existing.add(canonical)
            store.write_watch(watch)
    return WatchCheckResult(checked=len(results), results=results)
