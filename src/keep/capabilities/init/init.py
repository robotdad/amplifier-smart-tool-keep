"""Initialize a fresh library or connect to an existing one explicitly."""

from pathlib import Path

from keep.schemas import InitResult
from keep.storage.backend import open_backend
from keep.storage.config import load_user_config, save_user_config
from keep.storage.library import LibraryStore


def init_library(
    library: str | Path | None = None,
    create_parents: bool = True,
    set_default: bool = False,
) -> InitResult:
    result = LibraryStore(open_backend(library)).init_library(create_parents)
    if set_default:
        config = load_user_config()
        config["default_library"] = result.library
        save_user_config(config)
        result = result.model_copy(update={"default_saved": True})
    return result
