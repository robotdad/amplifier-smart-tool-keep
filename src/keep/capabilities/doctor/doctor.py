"""Report required library health and optional runtime capabilities."""

from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import socket
from urllib.parse import urlsplit

from keep.schemas import DoctorCheck, DoctorReport, KeepError
from keep.storage.backend import open_backend
from keep.storage.credentials import load_smb_credentials
from keep.storage.library import LibraryStore


async def provider_status() -> tuple[bool, str]:
    if find_spec("amplifier_agent") is None:
        return False, "amplifier-agent is not installed; install keep[amplifier-agent]."
    try:
        from amplifier_agent import list_providers

        providers = await list_providers()
        ready = [entry.provider for entry in providers if entry.credentials in ("found", "not_required")]
        return bool(ready), "Providers with detected credentials: " + (
            ", ".join(ready) or "none (other auth may be configured)."
        )
    except Exception:
        return False, "amplifier-agent credential discovery failed; inspect the provider configuration."


async def run_doctor(library: str | Path | None = None) -> DoctorReport:
    checks = []
    location = str(library) if library is not None else None
    try:
        backend = open_backend(library)
        location = backend.location
        marker = LibraryStore(backend).require_sentinel()
        checks.append(
            DoctorCheck(name="library", ok=True, required=True, detail=f"Library {marker.library_id} is reachable.")
        )
        credentials = load_smb_credentials(backend.location) if backend.backend_kind == "smb" else None
        checks.append(
            DoctorCheck(
                name="storage-auth",
                ok=True,
                detail=f"Authenticated through {credentials.source}." if credentials else "OS-mounted/local storage.",
            )
        )
    except KeepError as error:
        checks.append(DoctorCheck(name="library", ok=False, required=True, detail=error.message, remedy=error.remedy))
        checks.append(
            DoctorCheck(
                name="storage-auth",
                ok=False,
                detail="Storage authentication/reachability not verified.",
                remedy=error.remedy,
            )
        )
    yt_dlp_path = shutil.which("yt-dlp")
    yt_dlp_ok = find_spec("yt_dlp") is not None or yt_dlp_path is not None
    checks.append(
        DoctorCheck(
            name="yt-dlp",
            ok=yt_dlp_ok,
            detail=yt_dlp_path or ("Python package installed." if yt_dlp_ok else "Not installed."),
            remedy=None if yt_dlp_ok else "Install yt-dlp for media operations.",
        )
    )
    ffmpeg_path = shutil.which("ffmpeg")
    checks.append(
        DoctorCheck(
            name="ffmpeg",
            ok=ffmpeg_path is not None,
            detail=ffmpeg_path or "Not installed.",
            remedy=None if ffmpeg_path else "Install ffmpeg for media operations.",
        )
    )
    playwright = find_spec("playwright") is not None
    checks.append(
        DoctorCheck(
            name="playwright",
            ok=playwright,
            detail="Installed; browser binaries not verified." if playwright else "Not installed.",
            remedy=None if playwright else "Install keep[browser] and Playwright Chromium.",
        )
    )
    bridge = os.environ.get("AMPLIFIER_BROWSER_BRIDGE_HUB_URL")
    token = os.environ.get("AMPLIFIER_BROWSER_BRIDGE_TOKEN")
    reachable = False
    if bridge and token:
        try:
            parsed = urlsplit(bridge)
            with socket.create_connection(
                (parsed.hostname or "127.0.0.1", parsed.port or (443 if parsed.scheme in ("wss", "https") else 80)),
                timeout=2,
            ):
                reachable = True
        except (OSError, ValueError):
            pass
    checks.append(
        DoctorCheck(
            name="browser-bridge",
            ok=reachable,
            detail="Hub TCP endpoint reachable; browser pairing/authentication not verified."
            if reachable
            else "Hub not configured or reachable.",
            remedy=None
            if reachable
            else "Configure AMPLIFIER_BROWSER_BRIDGE_HUB_URL and AMPLIFIER_BROWSER_BRIDGE_TOKEN.",
        )
    )
    youtube = bool(os.environ.get("YOUTUBE_API_KEY"))
    checks.append(
        DoctorCheck(
            name="YOUTUBE_API_KEY", ok=youtube, detail="Configured." if youtube else "Optional key not configured."
        )
    )
    available, detail = await provider_status()
    checks.append(
        DoctorCheck(
            name="amplifier-agent",
            ok=available,
            detail=detail,
            remedy=None
            if available
            else "Configure provider credentials (for example OPENAI_API_KEY); deterministic commands need none.",
        )
    )
    return DoctorReport(ok=all(check.ok for check in checks if check.required), library=location, checks=checks)
