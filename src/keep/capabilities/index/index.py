"""Sync or reconstruct the disposable per-machine search cache."""

from pathlib import Path

from keep.index.cache import sync
from keep.schemas import IndexResult
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore


def sync_index(library: str | Path | None = None, rebuild: bool = False) -> IndexResult:
    return sync(LibraryStore(open_backend(library)), rebuild)
