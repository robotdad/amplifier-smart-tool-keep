"""Explicit media cookie imports and ephemeral exports of Keep's own profile."""

from importlib import import_module, util
import os
from pathlib import Path
import re
import shlex
from tempfile import NamedTemporaryFile
import time
from typing import Any

from keep.acquisition.browser import profile_directory, run_sync
from keep.media.youtube import is_media_url, is_youtube_url
from keep.schemas import KeepError
from keep.storage.backend import open_backend
from keep.storage.config import state_dir

HEADER = "# Netscape HTTP Cookie File"
AUTH_REMEDY = (
    "Run keep auth youtube --import-cookies, or sign in via keep auth https://www.youtube.com "
    "and use --transport browser-profile. Install keep[browser] and playwright install chromium "
    "for profile export; close other Keep profile windows first."
)


def youtube_cookies_path() -> Path:
    return state_dir() / "cookies" / "youtube.txt"


def _invalid_cookies() -> KeepError:
    return KeepError(
        "cookies-invalid",
        "No valid cookie input was supplied.",
        "Supply a DevTools cookie: header, Copy as cURL, raw name=value pairs, or a Netscape cookies.txt file.",
    )


def _validate_row(row: str) -> None:
    fields = row.removeprefix("#HttpOnly_").split("\t")
    if (
        len(fields) != 7
        or not re.fullmatch(r"\.?[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", fields[0])
        or fields[1] not in ("TRUE", "FALSE")
        or (fields[1] == "TRUE") != fields[0].startswith(".")
        or not fields[2].startswith("/")
        or fields[3] not in ("TRUE", "FALSE")
        or (fields[4] and not re.fullmatch(r"[0-9]+", fields[4]))
        or not re.fullmatch(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", fields[5])
        or any(ord(char) < 32 or ord(char) == 127 for field in fields for char in field)
    ):
        raise _invalid_cookies()


def parse_cookie_input(raw: str) -> str:
    """Normalize supported paste/export shapes without ever echoing input."""
    raw = raw.strip("\r\n ")
    if not raw:
        raise _invalid_cookies()
    if "\t" in raw or raw.startswith(HEADER):
        rows = [
            line
            for line in raw.splitlines()
            if line.strip() and (not line.startswith("#") or line.startswith("#HttpOnly_"))
        ]
        if not rows:
            raise _invalid_cookies()
        for row in rows:
            _validate_row(row)
        return HEADER + "\n\n" + "\n".join(rows) + "\n"
    if re.match(r"^curl(?:\.exe)?\s", raw, re.IGNORECASE):
        try:
            arguments = shlex.split(raw.replace("\\\n", " "))
        except ValueError:
            raise _invalid_cookies() from None
        value = None
        for index, argument in enumerate(arguments[:-1]):
            following = arguments[index + 1]
            if argument in ("-b", "--cookie"):
                value = following
                break
            if argument in ("-H", "--header") and following.lower().startswith("cookie:"):
                value = following.split(":", 1)[1]
                break
        if value is None:
            raise _invalid_cookies()
        raw = value.strip()
    raw = re.sub(r"^cookie:\s*", "", raw, flags=re.IGNORECASE)
    expiry = str(int(time.time()) + 10 * 365 * 24 * 3600)
    rows = []
    for chunk in raw.split(";"):
        if not chunk.strip():
            continue
        if "=" not in chunk:
            raise _invalid_cookies()
        name, value = (part.strip() for part in chunk.split("=", 1))
        row = "\t".join((".youtube.com", "TRUE", "/", "TRUE", expiry, name, value))
        _validate_row(row)
        if any(char.isspace() for char in value):
            raise _invalid_cookies()
        rows.append(row)
    if not rows:
        raise _invalid_cookies()
    return HEADER + "\n\n" + "\n".join(rows) + "\n"


def _guard_outside_library(path: Path, library_root: Path | None, kind: str = "cookies") -> None:
    resolved = path.expanduser().resolve()
    if library_root is None:
        library_root = open_backend().resolve_local_path("")
    if (library_root is not None and resolved.is_relative_to(library_root.resolve())) or any(
        (ancestor / ".keep-library.json").is_file() for ancestor in [resolved, *resolved.parents]
    ):
        raise KeepError(
            f"{kind}-inside-library",
            f"Media {kind} cannot be inside the library.",
            "Set KEEP_STATE_DIR outside the library and keep authentication files in per-user storage.",
        )


def _write_secret(text: str, directory: Path | None = None) -> Path:
    temporary = None
    try:
        with NamedTemporaryFile(prefix="keep-cookies-", suffix=".txt", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            temporary.chmod(0o600)
            stream.write(text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        return temporary
    except BaseException:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def import_youtube_cookies(
    raw: str | None = None, from_file: str | Path | None = None, library_root: Path | None = None
) -> Path:
    destination = youtube_cookies_path()
    _guard_outside_library(destination, library_root)
    if (raw is None) == (from_file is None):
        raise _invalid_cookies()
    try:
        text = parse_cookie_input(
            Path(from_file).expanduser().read_text(encoding="utf-8") if from_file is not None else raw or ""
        )
        destination.parents[0].mkdir(parents=True, exist_ok=True)
        temporary = _write_secret(text, destination.parents[0])
        try:
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    except (OSError, UnicodeError):
        raise KeepError(
            "cookies-invalid", "Cannot read or save the cookie input.", "Check the file and per-user state permissions."
        ) from None
    return destination


def clear_youtube_cookies() -> bool:
    path = youtube_cookies_path()
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        raise KeepError("cookies-invalid", "Cannot clear saved cookies.", "Check per-user state permissions.") from None
    return True


async def _read_profile_cookies(profile_dir: Path) -> list[dict[str, Any]]:
    module = import_module("playwright.async_api")
    async with module.async_playwright() as runtime:
        context = await runtime.chromium.launch_persistent_context(str(profile_dir), headless=True)
        try:
            return [dict(cookie) for cookie in await context.cookies()]
        finally:
            await context.close()


def export_playwright_profile_cookies(
    profile_dir: Path, domains: tuple[str, ...] = ("youtube.com", "google.com")
) -> Path | None:
    if not profile_dir.is_dir() or util.find_spec("playwright") is None:
        return None
    try:
        cookies = run_sync(_read_profile_cookies(profile_dir))
        rows = []
        for cookie in cookies:
            domain = cookie["domain"].lstrip(".").lower()
            if not any(domain == allowed or domain.endswith("." + allowed) for allowed in domains):
                continue
            row = "\t".join(
                (
                    ("#HttpOnly_" if cookie.get("httpOnly") else "") + cookie["domain"],
                    "TRUE" if cookie["domain"].startswith(".") else "FALSE",
                    cookie.get("path") or "/",
                    "TRUE" if cookie.get("secure") else "FALSE",
                    str(max(0, int(cookie.get("expires", 0)))),
                    cookie["name"],
                    cookie["value"],
                )
            )
            _validate_row(row)
            rows.append(row)
        return _write_secret(HEADER + "\n\n" + "\n".join(rows) + "\n") if rows else None
    except Exception:
        raise KeepError("media-auth-required", "Keep's profile cookies could not be exported.", AUTH_REMEDY) from None


def _existing_file(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_file():
        raise KeepError(
            "cookies-file-missing", "The selected cookies file is missing.", "Supply an existing Netscape cookies file."
        )
    return path


def resolve_media_cookies(
    url: str,
    cookies_file: str | Path | None = None,
    transport: str = "auto",
    profile_dir: Path | None = None,
    library_root: Path | None = None,
) -> tuple[Path | None, str, Path | None]:
    if cookies_file is not None:
        return _existing_file(cookies_file), "cookies_file", None
    if transport == "browser-profile":
        profile = profile_dir if profile_dir is not None else profile_directory()
        _guard_outside_library(profile, library_root, "profile")
        ephemeral = export_playwright_profile_cookies(profile)
        if ephemeral is None:
            raise KeepError("media-auth-required", "No matching media cookies in Keep's profile.", AUTH_REMEDY)
        try:
            domains = [
                row.removeprefix("#HttpOnly_").split("\t", 1)[0].lstrip(".")
                for row in ephemeral.read_text(encoding="utf-8").splitlines()
                if "\t" in row
            ]
            if is_youtube_url(url) and not any(is_youtube_url("https://" + domain) for domain in domains):
                raise KeepError("media-auth-required", "No YouTube cookies in Keep's profile.", AUTH_REMEDY)
        except BaseException:
            ephemeral.unlink(missing_ok=True)
            raise
        return ephemeral, "browser_profile", ephemeral
    if transport == "browser-bridge" and is_media_url(url):
        raise KeepError(
            "media-transport-unsupported",
            "yt-dlp media acquisition cannot use the live browser bridge.",
            "Use --cookies-file, keep auth youtube --import-cookies, or --transport browser-profile.",
        )
    if transport == "auto" and is_youtube_url(url):
        saved = youtube_cookies_path()
        if saved.is_file():
            _guard_outside_library(saved, library_root)
            return saved, "saved_cookies", None
        if environment := os.environ.get("KEEP_YOUTUBE_COOKIES_FILE"):
            return _existing_file(environment), "env_cookies", None
    return None, "anonymous", None
