"""Inspect browser readiness or open an explicit interactive sign-in session."""

from urllib.parse import urlsplit

from keep.acquisition.browser import BrowserBridgeTransport, PlaywrightProfileTransport, run_sync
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
        detail=f"Readiness only; authentication for {site or 'individual sites'} is not verified.",
    )


def auth_site(site_url: str) -> AuthStatus:
    if urlsplit(site_url).scheme not in ("http", "https"):
        raise KeepError("auth-site-invalid", "Sign-in needs an HTTP site URL.", "Pass https://<site> to keep auth.")
    run_sync(PlaywrightProfileTransport().open_auth_session(site_url))
    return auth_status(site_url)
