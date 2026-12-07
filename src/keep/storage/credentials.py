"""SMB secrets stay in the native keyring or process environment."""

from dataclasses import dataclass, field
import json
import os
from urllib.parse import unquote, urlsplit

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from keep.schemas import KeepError

SERVICE = "keep-smb"
AUTH_REMEDY = (
    "Run keep storage auth for this library or set KEEP_STORAGE_USERNAME and "
    "KEEP_STORAGE_PASSWORD (optionally KEEP_STORAGE_DOMAIN)."
)


@dataclass
class SmbCredentials:
    username: str = field(repr=False)
    password: str = field(repr=False)
    domain: str | None = field(default=None, repr=False)
    source: str = "keyring"


def normalize_smb_location(location: str) -> str:
    parts = urlsplit(location)
    share = parts.path.strip("/").split("/")[0]
    if parts.scheme.lower() != "smb" or not parts.hostname or not share or parts.password:
        raise KeepError(
            "storage-location-invalid", "Invalid SMB location.", "Use smb://[user@]host/share without a password."
        )
    return f"smb://{parts.hostname.lower()}/{unquote(share).lower()}"


def store_smb_credentials(location: str, username: str, password: str, domain: str | None = None) -> None:
    target = normalize_smb_location(location)
    try:
        keyring.set_password(
            SERVICE, target, json.dumps({"username": username, "password": password, "domain": domain})
        )
    except KeyringError:
        raise KeepError("storage-auth-unavailable", "The native keyring is unavailable.", AUTH_REMEDY) from None


def load_smb_credentials(location: str) -> SmbCredentials | None:
    target = normalize_smb_location(location)
    username, password = os.environ.get("KEEP_STORAGE_USERNAME"), os.environ.get("KEEP_STORAGE_PASSWORD")
    if username is not None and password is not None:
        return SmbCredentials(username, password, os.environ.get("KEEP_STORAGE_DOMAIN"), "environment")
    try:
        raw = keyring.get_password(SERVICE, target)
        if raw:
            data = json.loads(raw)
            return SmbCredentials(data["username"], data["password"], data.get("domain"))
    except (KeyringError, ValueError, KeyError, TypeError):
        return None
    return None


def clear_smb_credentials(location: str) -> None:
    target = normalize_smb_location(location)
    try:
        keyring.delete_password(SERVICE, target)
    except PasswordDeleteError:
        return
    except KeyringError:
        raise KeepError("storage-auth-unavailable", "The native keyring is unavailable.", AUTH_REMEDY) from None
