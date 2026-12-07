"""Plain-file local and SMB storage backends."""

from collections.abc import Callable
from dataclasses import dataclass
import errno
from functools import wraps
import ntpath
from pathlib import Path, PurePosixPath
import stat
from typing import Literal, Protocol
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import smbclient
import smbclient.path
from smbprotocol.exceptions import SMBException

from keep.schemas import KeepError
from keep.storage.config import atomic_write, resolve_library
from keep.storage.credentials import AUTH_REMEDY, load_smb_credentials, normalize_smb_location


@dataclass(frozen=True)
class FileStat:
    size: int
    mtime: float
    is_dir: bool


class StorageBackend(Protocol):
    backend_kind: Literal["local", "smb"]
    location: str

    def exists(self, rel_path: str) -> bool: ...
    def is_dir(self, rel_path: str) -> bool: ...
    def read_bytes(self, rel_path: str) -> bytes: ...
    def write_bytes_atomic(self, rel_path: str, data: bytes) -> None: ...
    def list_dir(self, rel_path: str) -> list[str]: ...
    def stat(self, rel_path: str) -> FileStat | None: ...
    def mkdir(self, rel_path: str, exist_ok: bool = True) -> None: ...
    def delete(self, rel_path: str) -> None: ...
    def resolve_local_path(self, rel_path: str) -> Path | None: ...


def safe_relative(rel_path: str) -> PurePosixPath:
    path = PurePosixPath(rel_path)
    if path.is_absolute() or ".." in path.parts or "\\" in rel_path or ":" in rel_path:
        raise KeepError("storage-path-invalid", "Storage paths must remain inside the library.", "Use a relative path.")
    return path


def storage_io[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """Do not expose exception strings that may contain credentialed URLs."""

    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return function(*args, **kwargs)
        except (OSError, SMBException) as error:
            if isinstance(error, OSError) and error.errno == errno.EEXIST:
                raise KeepError(
                    "storage-path-exists", "The storage path already exists.", "Choose another item ID."
                ) from None
            raise KeepError(
                "storage-unreachable",
                "Storage access failed; the library may be disconnected or inaccessible.",
                f"Check the mount, network and permissions. For SMB: {AUTH_REMEDY}",
            ) from None

    return wrapped


class LocalStorageBackend:
    backend_kind: Literal["local", "smb"] = "local"

    def __init__(self, location: str | Path) -> None:
        raw = str(location)
        if raw.lower().startswith("file:"):
            uri = urlsplit(raw)
            raw = unquote(uri.path)
            if uri.netloc and uri.netloc != "localhost":
                raw = f"//{uri.netloc}{raw}"
        self.root = Path(raw).expanduser().resolve()
        self.location = str(self.root)

    def resolve_local_path(self, rel_path: str) -> Path:
        path = self.root / safe_relative(rel_path)
        if not path.resolve().is_relative_to(self.root):
            raise KeepError("storage-path-invalid", "A symlink escapes the library.", "Use paths inside the library.")
        return path

    @storage_io
    def exists(self, rel_path: str) -> bool:
        return self.resolve_local_path(rel_path).exists()

    @storage_io
    def is_dir(self, rel_path: str) -> bool:
        return self.resolve_local_path(rel_path).is_dir()

    @storage_io
    def read_bytes(self, rel_path: str) -> bytes:
        return self.resolve_local_path(rel_path).read_bytes()

    @storage_io
    def write_bytes_atomic(self, rel_path: str, data: bytes) -> None:
        atomic_write(self.resolve_local_path(rel_path), data)

    @storage_io
    def list_dir(self, rel_path: str) -> list[str]:
        return sorted(path.name for path in self.resolve_local_path(rel_path).iterdir())

    @storage_io
    def stat(self, rel_path: str) -> FileStat | None:
        try:
            result = self.resolve_local_path(rel_path).stat()
        except FileNotFoundError:
            return None
        return FileStat(result.st_size, result.st_mtime, stat.S_ISDIR(result.st_mode))

    @storage_io
    def mkdir(self, rel_path: str, exist_ok: bool = True) -> None:
        self.resolve_local_path(rel_path).mkdir(parents=True, exist_ok=exist_ok)

    @storage_io
    def delete(self, rel_path: str) -> None:
        self.resolve_local_path(rel_path).unlink(missing_ok=True)


class SmbStorageBackend:
    backend_kind: Literal["local", "smb"] = "smb"

    def __init__(self, location: str) -> None:
        normalize_smb_location(location)
        parsed = urlsplit(location)
        self.host = parsed.hostname or ""
        self.root = ntpath.join(f"\\\\{self.host}", *unquote(parsed.path).strip("/").split("/"))
        authority = f"{self.host}:{parsed.port}" if parsed.port else self.host
        self.location = f"smb://{authority}{parsed.path}"
        self.port = parsed.port or 445
        self.username = unquote(parsed.username) if parsed.username else None

    def _connect(self) -> None:
        credentials = load_smb_credentials(self.location)
        if credentials is None:
            raise KeepError("storage-auth-required", "SMB credentials are not available.", AUTH_REMEDY)
        username = credentials.username
        if credentials.domain:
            username = f"{credentials.domain}\\{username}"
        try:
            smbclient.register_session(self.host, username=username, password=credentials.password, port=self.port)
        except Exception:
            raise KeepError("storage-auth-failed", "SMB authentication or connection failed.", AUTH_REMEDY) from None

    def _path(self, rel_path: str) -> str:
        relative = safe_relative(rel_path)
        self._connect()
        return ntpath.join(self.root, *relative.parts)

    @storage_io
    def exists(self, rel_path: str) -> bool:
        return smbclient.path.exists(self._path(rel_path))

    @storage_io
    def is_dir(self, rel_path: str) -> bool:
        return smbclient.path.isdir(self._path(rel_path))

    @storage_io
    def read_bytes(self, rel_path: str) -> bytes:
        with smbclient.open_file(self._path(rel_path), mode="rb") as stream:
            return stream.read()

    @storage_io
    def write_bytes_atomic(self, rel_path: str, data: bytes) -> None:
        path = self._path(rel_path)
        smbclient.makedirs(ntpath.dirname(path), exist_ok=True)
        temporary = f"{path}.tmp.{uuid4().hex}"
        backup = f"{path}.bak.{uuid4().hex}"
        try:
            with smbclient.open_file(temporary, mode="xb") as stream:
                stream.write(data)
            try:
                smbclient.replace(temporary, path)
            except OSError:
                # Samba rejects SMB2 ReplaceIfExists overwrites with STATUS_ACCESS_DENIED;
                # fall back to a backup-rename swap so the destination is never truncated.
                if not smbclient.path.exists(path):
                    raise
                smbclient.rename(path, backup)
                try:
                    smbclient.rename(temporary, path)
                except Exception:
                    if smbclient.path.exists(backup) and not smbclient.path.exists(path):
                        smbclient.rename(backup, path)
                    raise
                if smbclient.path.exists(backup):
                    smbclient.remove(backup)
        finally:
            if smbclient.path.exists(temporary):
                smbclient.remove(temporary)

    @storage_io
    def list_dir(self, rel_path: str) -> list[str]:
        return sorted(smbclient.listdir(self._path(rel_path)))

    @storage_io
    def stat(self, rel_path: str) -> FileStat | None:
        try:
            result = smbclient.stat(self._path(rel_path))
        except FileNotFoundError:
            return None
        return FileStat(result.st_size, result.st_mtime, stat.S_ISDIR(result.st_mode))

    @storage_io
    def mkdir(self, rel_path: str, exist_ok: bool = True) -> None:
        smbclient.makedirs(self._path(rel_path), exist_ok=exist_ok)

    @storage_io
    def delete(self, rel_path: str) -> None:
        path = self._path(rel_path)
        if smbclient.path.exists(path):
            smbclient.remove(path)

    def resolve_local_path(self, rel_path: str) -> None:
        safe_relative(rel_path)
        return None


def open_backend(library: str | Path | None = None) -> StorageBackend:
    location = resolve_library(library)
    if location.lower().startswith("smb:"):
        return SmbStorageBackend(location)
    if "://" in location and not location.lower().startswith("file:"):
        raise KeepError(
            "storage-scheme-unsupported", "Unsupported library URI.", "Use a local path, file:// or smb://."
        )
    return LocalStorageBackend(location)
