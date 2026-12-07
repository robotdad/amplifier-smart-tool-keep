"""Per-machine directories and atomic user configuration."""

import json
import os
from pathlib import Path
from uuid import uuid4

from platformdirs import user_cache_dir, user_config_dir, user_data_dir, user_state_dir

from keep.schemas import KeepError


def config_dir() -> Path:
    return Path(os.environ.get("KEEP_CONFIG_DIR") or user_config_dir("keep")).expanduser()


def cache_dir() -> Path:
    return Path(os.environ.get("KEEP_CACHE_DIR") or user_cache_dir("keep")).expanduser()


def state_dir() -> Path:
    return Path(os.environ.get("KEEP_STATE_DIR") or user_state_dir("keep")).expanduser()


def atomic_write(path: Path, data: bytes) -> None:
    """Replace a file without exposing partial bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp.{uuid4().hex}")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_user_config() -> dict[str, object]:
    path = config_dir() / "config.json"
    try:
        with path.open(encoding="utf-8") as stream:
            result = json.load(stream)
        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")
        return result
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise KeepError("config-invalid", "Cannot read Keep user configuration.", f"Repair {path}.") from None


def save_user_config(config: dict[str, object]) -> None:
    atomic_write(config_dir() / "config.json", json.dumps(config, indent=2).encode())


def resolve_library(library: str | Path | None = None) -> str:
    if library is not None:
        return str(library)
    if configured := os.environ.get("KEEP_LIBRARY"):
        return configured
    if (default := load_user_config().get("default_library")) and isinstance(default, str):
        return default
    return str(Path(user_data_dir("keep")) / "library")
