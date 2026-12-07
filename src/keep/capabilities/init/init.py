"""Initialize an explicitly requested fresh library."""

from pathlib import Path

from keep.schemas import InitResult
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore


def init_library(library: str | Path | None = None, create_parents: bool = True) -> InitResult:
    return LibraryStore(open_backend(library)).init_library(create_parents)
