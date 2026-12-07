"""List item metadata and return bounded content slices."""

from pathlib import Path

from keep.index.cache import IndexCache, SortOrder, read_slice
from keep.schemas import ItemListEntry, ItemListResult, ItemSliceResult
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore


def list_items(library: str | Path | None = None, limit: int = 20, sort: SortOrder = "chronological") -> ItemListResult:
    store = LibraryStore(open_backend(library))
    result = IndexCache(store.require_sentinel().library_id).search(store, sort=sort, limit=limit)
    entries = []
    for hit in result.hits:
        _, metadata, _ = store.read_item(hit.item_id)
        entries.append(
            ItemListEntry.model_validate(
                {**hit.model_dump(), "assets_count": sum(asset.status == "saved" for asset in metadata.assets)}
            )
        )
    return ItemListResult(total=result.total, items=entries)


def get_item(
    item_id: str, library: str | Path | None = None, offset: int = 0, limit: int = 8000, section: str | None = None
) -> ItemSliceResult:
    return read_slice(LibraryStore(open_backend(library)), item_id, offset, limit, section)
