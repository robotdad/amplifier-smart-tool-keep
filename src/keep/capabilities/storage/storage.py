"""Inspect storage and manage local native-keyring credentials."""

import os
from pathlib import Path

from keep.schemas import KeepError, StorageStatus
from keep.storage.backend import open_backend
from keep.storage.credentials import AUTH_REMEDY, clear_smb_credentials, load_smb_credentials, store_smb_credentials
from keep.storage.library import LibraryStore


def storage_status(library: str | Path | None = None) -> StorageStatus:
    backend = open_backend(library)
    credential_source = None
    if backend.backend_kind == "smb":
        credentials = load_smb_credentials(backend.location)
        credential_source = credentials.source if credentials else None
    reachable = backend.is_dir("")
    initialized = reachable and backend.exists(".keep-library.json")
    marker = LibraryStore(backend).require_sentinel() if initialized else None
    return StorageStatus(
        library=backend.location,
        backend=backend.backend_kind,
        reachable=reachable,
        initialized=initialized,
        library_id=marker.library_id if marker else None,
        credential_source=credential_source,
        detail="Library ready."
        if initialized
        else "Library missing or disconnected; check the mount before keep init.",
    )


def storage_auth(
    library: str | Path | None = None,
    username: str | None = None,
    password: str | None = None,
    domain: str | None = None,
) -> StorageStatus:
    backend = open_backend(library)
    if backend.backend_kind != "smb":
        raise KeepError(
            "storage-not-smb",
            "Local or mounted storage uses OS authentication.",
            "Use storage auth only for smb:// locations.",
        )
    username = username if username is not None else os.environ.get("KEEP_STORAGE_USERNAME")
    password = password if password is not None else os.environ.get("KEEP_STORAGE_PASSWORD")
    domain = domain if domain is not None else os.environ.get("KEEP_STORAGE_DOMAIN")
    if username is None or password is None:
        raise KeepError("storage-auth-required", "SMB credentials were not supplied.", AUTH_REMEDY)
    store_smb_credentials(backend.location, username, password, domain)
    return storage_status(library)


def storage_clear(library: str | Path | None = None) -> StorageStatus:
    backend = open_backend(library)
    if backend.backend_kind == "smb":
        clear_smb_credentials(backend.location)
    return StorageStatus(
        library=backend.location,
        backend=backend.backend_kind,
        reachable=False,
        initialized=False,
        detail="Saved keyring credentials cleared. Environment credentials, if any, remain active; reachability not probed.",
    )
