"""FTS and structured search of a verified library."""

from pathlib import Path

from keep.index.cache import IndexCache, SortOrder
from keep.schemas import SearchResult
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, canonicalize_url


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
    store = LibraryStore(open_backend(library))
    index = IndexCache(store.require_sentinel().library_id)
    return index.search(
        store,
        query,
        tag,
        author,
        site,
        source_type,
        since,
        until,
        has_images,
        sort,
        limit,
        canonicalize_url(url) if url else None,
    )
