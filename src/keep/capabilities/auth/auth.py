"""Inspect browser readiness or open an explicit interactive sign-in session."""

from pathlib import Path
from urllib.parse import urlsplit

from keep.acquisition.browser import BrowserBridgeTransport, PlaywrightProfileTransport, run_sync
from keep.media import cookies
from keep.schemas import AuthStatus, KeepError


def auth_status(site: str | None = None) -> AuthStatus:
    bridge = BrowserBridgeTransport()
    reachable, detail = bridge.is_available() if bridge.configured else (False, "No live bridge or CDP configured.")
    profile = PlaywrightProfileTransport()
    return AuthStatus(
        bridge_configured=bridge.configured,
        bridge_reachable=reachable,
        bridge_detail=detail,
        profile_dir=str(profile.profile_dir),
        profile_exists=profile.profile_dir.is_dir(),
        playwright_installed=profile.is_available()[0],
        youtube_cookies_path=str(cookies.youtube_cookies_path()),
        youtube_cookies_saved=cookies.youtube_cookies_path().is_file(),
        detail=f"Readiness only; authentication for {site or 'individual sites'} is not verified.",
    )


def auth_site(site_url: str) -> AuthStatus:
    if urlsplit(site_url).scheme not in ("http", "https"):
        raise KeepError("auth-site-invalid", "Sign-in needs an HTTP site URL.", "Pass https://<site> to keep auth.")
    run_sync(PlaywrightProfileTransport().open_auth_session(site_url))
    return auth_status(site_url)


def import_youtube_cookies(raw: str | None = None, from_file: str | Path | None = None) -> AuthStatus:
    cookies.import_youtube_cookies(raw, from_file)
    return auth_status("https://www.youtube.com")


def clear_youtube_cookies() -> AuthStatus:
    cookies.clear_youtube_cookies()
    return auth_status("https://www.youtube.com")
