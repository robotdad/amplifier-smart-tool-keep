"""Authenticated, sequential browser acquisition without credential collection."""

from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module, util
import json
import os
from pathlib import Path
import random
import sys
from typing import Any, Literal, Protocol
from urllib.parse import urljoin, urlsplit
from uuid import uuid4
from weakref import WeakKeyDictionary

from bs4 import BeautifulSoup
import httpx
from pydantic import BaseModel
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from keep.acquisition.web import AcquiredContent, extract_html, localize_images, require_access
from keep.schemas import KeepError
from keep.storage.config import load_user_config, resolve_library, state_dir

REMEDY = (
    "Connect a live browser bridge using AMPLIFIER_BROWSER_BRIDGE_HUB_URL and "
    "AMPLIFIER_BROWSER_BRIDGE_TOKEN, set KEEP_BROWSER_CDP_URL to a local Chrome debugging endpoint, "
    "sign in with keep auth <site-url>, or supply keep save --from-file <capture> --source <url>."
)
DOM_SCRIPT = """JSON.stringify({
    final_url: location.href, html: document.documentElement.outerHTML,
    title: document.title, status_code: performance.getEntriesByType('navigation')[0]?.responseStatus || 200
})"""
_PACERS: WeakKeyDictionary[asyncio.AbstractEventLoop, PolitePacer] = WeakKeyDictionary()
_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()
_LAST_FINISHED: WeakKeyDictionary[asyncio.AbstractEventLoop, float] = WeakKeyDictionary()


class BrowserPageResult(BaseModel):
    """A rendered page, with its acquisition transport."""

    url: str
    final_url: str
    html: str
    title: str
    status_code: int
    links: list[dict[str, str]]
    transport: Literal["browser-bridge", "browser-profile"]


class BrowserTransport(Protocol):
    """Authenticated page and page-context image acquisition."""

    name: str

    def is_available(self) -> tuple[bool, str]: ...

    async def fetch_page(self, url: str) -> BrowserPageResult: ...

    async def fetch_image_bytes(self, url: str, referer: str) -> tuple[bytes, str] | None: ...


class PolitePacer:
    """Hold the session lock through navigation, spacing navigation completions."""

    def __init__(self, min_delay_seconds: float = 2.0, max_delay_seconds: float = 4.0) -> None:
        if not 0 <= min_delay_seconds <= max_delay_seconds < float("inf"):
            raise KeepError("pacing-invalid", "Invalid browser delay range.", "Use 0 <= min-delay <= max-delay.")
        self.min_delay_seconds = min_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self._lock = asyncio.Lock()
        self._last_finished: float | None = None

    async def __aenter__(self) -> PolitePacer:
        loop = asyncio.get_running_loop()
        if loop not in _LOCKS:
            _LOCKS[loop] = asyncio.Lock()
        self._lock = _LOCKS[loop]
        await self._lock.acquire()
        try:
            self._last_finished = _LAST_FINISHED.get(loop)
            if self._last_finished is not None:
                delay = random.uniform(self.min_delay_seconds, self.max_delay_seconds)
                await asyncio.sleep(max(0, delay - (asyncio.get_running_loop().time() - self._last_finished)))
        except BaseException:
            self._lock.release()
            raise
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self._last_finished = asyncio.get_running_loop().time()
        _LAST_FINISHED[asyncio.get_running_loop()] = self._last_finished
        self._lock.release()


def shared_pacer() -> PolitePacer:
    """Share one navigation lane among transports in the same event loop."""
    loop = asyncio.get_running_loop()
    if loop not in _PACERS:
        config = load_user_config()
        _PACERS[loop] = PolitePacer(
            float(str(config.get("browser_min_delay_seconds", 2.0))),
            float(str(config.get("browser_max_delay_seconds", 4.0))),
        )
    return _PACERS[loop]


def run_sync(awaitable: Any) -> Any:
    """Run synchronous status/auth APIs safely even when the caller has a loop."""
    loop = asyncio.new_event_loop()

    def drive() -> Any:
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(awaitable)
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(drive)
        try:
            return future.result()
        except KeyboardInterrupt:

            def cancel() -> None:
                for task in asyncio.all_tasks(loop):
                    task.cancel()

            if not loop.is_closed():
                loop.call_soon_threadsafe(cancel)
            raise


def profile_directory() -> Path:
    return state_dir() / "browser-profile"


def _page(url: str, final_url: str, html: str, title: str, status: int, transport: Any) -> BrowserPageResult:
    require_access(html, status, final_url)
    if status >= 400:
        raise KeepError("browser-http-error", f"Browser navigation returned HTTP {status}.", REMEDY)
    soup = BeautifulSoup(html, "html.parser")
    return BrowserPageResult(
        url=url,
        final_url=final_url,
        html=html,
        title=title,
        status_code=status,
        links=[
            {"url": urljoin(final_url, str(link["href"])), "title": link.get_text(" ", strip=True)}
            for link in soup.find_all("a", href=True)
        ],
        transport=transport,
    )


class BrowserBridgeTransport:
    """Use the bridge v1 wire protocol or a local Chrome DevTools connection."""

    name = "browser-bridge"

    def __init__(self, pacer: PolitePacer | None = None) -> None:
        self.pacer = pacer
        self.hub_url = os.environ.get("AMPLIFIER_BROWSER_BRIDGE_HUB_URL")
        self.token = os.environ.get("AMPLIFIER_BROWSER_BRIDGE_TOKEN")
        self.cdp_url = os.environ.get("KEEP_BROWSER_CDP_URL")
        self._device: str | None = None
        self._tab: int | str | None = None
        self._referer: str | None = None

    @property
    def configured(self) -> bool:
        return bool((self.hub_url and self.token) or self.cdp_url)

    async def _wire(self, message: dict[str, Any]) -> dict[str, Any]:
        try:
            async with connect(str(self.hub_url), open_timeout=5, max_size=None, ping_interval=None) as socket:
                request_id = uuid4().hex
                await socket.send(json.dumps({"v": 1, "id": request_id, "token": self.token, **message}))
                async with asyncio.timeout(40):
                    while True:
                        response = json.loads(await socket.recv())
                        if response.get("id") == request_id:
                            break
            if response.get("type") == "error" or response.get("ok") is False:
                raise KeepError(
                    "browser-bridge-failed", str(response.get("error", "Bridge refused the request.")), REMEDY
                )
            if response.get("status") in ("queued", "pending", "needs_confirmation"):
                raise KeepError(
                    "browser-bridge-not-live", "Browser command was not completed; do not replay it.", REMEDY
                )
            return response
        except (OSError, TimeoutError, WebSocketException, ValueError):
            raise KeepError(
                "browser-bridge-unreachable", "Cannot reach the configured browser bridge.", REMEDY
            ) from None

    async def _live_device(self) -> str:
        devices = (await self._wire({"type": "list_devices"})).get("devices", [])
        live = [device for device in devices if device.get("tier") == "live"]
        if not live:
            raise KeepError("browser-bridge-not-live", "No live browser is connected to the bridge.", REMEDY)
        if len(live) != 1:
            raise KeepError(
                "browser-bridge-ambiguous",
                "More than one live browser is connected.",
                "Connect only the intended browser, or use KEEP_BROWSER_CDP_URL.",
            )
        return str(live[0]["device_id"])

    async def _command(self, command: str, args: dict[str, Any] | None = None, tab: bool = True) -> Any:
        if self._device is None:
            self._device = await self._live_device()
        target: dict[str, Any] = {"device_id": self._device}
        if tab:
            target["tab_id"] = self._tab
        response = await self._wire({"type": "command", "command": command, "target": target, "args": args or {}})
        return response.get("result")

    async def _cdp(self, method: str, params: dict[str, Any] | None = None, target: bool = False) -> Any:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.get(str(self.cdp_url).rstrip("/") + "/json/version")
                response.raise_for_status()
            endpoint = response.json()["webSocketDebuggerUrl"]
            async with connect(endpoint, open_timeout=5, max_size=None) as socket:
                counter = 0

                async def call(name: str, values: dict[str, Any], session: str | None = None) -> Any:
                    nonlocal counter
                    counter += 1
                    request: dict[str, Any] = {"id": counter, "method": name, "params": values}
                    if session:
                        request["sessionId"] = session
                    await socket.send(json.dumps(request))
                    async with asyncio.timeout(40):
                        while True:
                            data = json.loads(await socket.recv())
                            if data.get("id") == counter:
                                if data.get("error"):
                                    raise KeepError("browser-cdp-failed", "Chrome refused the CDP operation.", REMEDY)
                                return data.get("result", {})

                session = None
                if target:
                    session = (await call("Target.attachToTarget", {"targetId": self._tab, "flatten": True}))[
                        "sessionId"
                    ]
                return await call(method, params or {}, session)
        except (OSError, TimeoutError, WebSocketException, httpx.HTTPError, ValueError, KeyError):
            raise KeepError(
                "browser-cdp-unreachable", "Cannot use the configured Chrome CDP endpoint.", REMEDY
            ) from None

    async def _probe(self) -> None:
        if self.cdp_url:
            if urlsplit(self.cdp_url).hostname not in ("localhost", "127.0.0.1", "::1"):
                raise KeepError(
                    "browser-cdp-not-local",
                    "Chrome CDP must use a local endpoint.",
                    "Use a loopback KEEP_BROWSER_CDP_URL or the authenticated browser bridge.",
                )
            await self._cdp("Browser.getVersion")
        elif self.hub_url and self.token:
            self._device = await self._live_device()
        else:
            raise KeepError("browser-bridge-unconfigured", "No authenticated browser bridge is configured.", REMEDY)

    def is_available(self) -> tuple[bool, str]:
        try:
            run_sync(self._probe())
            return True, "A live browser transport is reachable."
        except KeepError as error:
            return False, str(error)

    async def fetch_page(self, url: str) -> BrowserPageResult:
        async with self.pacer or shared_pacer():
            await self._probe()
            await self.aclose()
            if self.cdp_url:
                self._tab = (await self._cdp("Target.createTarget", {"url": "about:blank"}))["targetId"]
                navigation = await self._cdp("Page.navigate", {"url": url}, True)
                if navigation.get("errorText"):
                    raise KeepError("browser-navigation-failed", "Chrome could not navigate to the source.", REMEDY)
                script = """new Promise((resolve, reject) => {
                    const end = Date.now() + 30000;
                    const check = () => {
                        if (document.readyState === 'complete' && location.href !== 'about:blank') resolve(true);
                        else if (Date.now() > end) reject('Navigation timed out');
                        else setTimeout(check, 100);
                    }; check();
                })"""
                await self._evaluate(script)
                data: dict[str, Any] = json.loads(await self._evaluate(DOM_SCRIPT))
            else:
                opened = await self._command("tab_open", {"url": url, "active": False}, False)
                self._tab = opened["tab_id"]
                await self._command("wait_for", {"selector": "body", "timeout_ms": 30000})
                data = await self._command("page_state")
                if data.get("outer_html_truncated"):
                    raise KeepError(
                        "browser-page-truncated",
                        "The bridge returned truncated HTML.",
                        "Use a complete caller capture or the local CDP transport.",
                    )
                data = {
                    "html": data["outer_html"],
                    "final_url": data["url"],
                    "title": data["title"],
                    "status_code": 200,
                }
            page = _page(
                url, str(data["final_url"]), str(data["html"]), str(data["title"]), int(data["status_code"]), self.name
            )
            self._referer = page.final_url
            return page

    async def _evaluate(self, expression: str) -> Any:
        result = await self._cdp(
            "Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True}, True
        )
        if result.get("exceptionDetails"):
            raise KeepError("browser-script-failed", "Page rendering or image capture failed.", REMEDY)
        return result["result"].get("value")

    async def fetch_image_bytes(self, url: str, referer: str) -> tuple[bytes, str] | None:
        if self._tab is None or self._referer != referer:
            raise KeepError(
                "browser-referer-mismatch",
                "The source page is no longer open.",
                "Fetch the source page before its images.",
            )
        if self.cdp_url:
            expression = """(async () => {
                const r = await fetch(KEEP_IMAGE_URL, {credentials: 'include'});
                if (!r.ok) return null;
                const blob = await r.blob();
                const data = await new Promise(resolve => {const f = new FileReader();
                    f.onload = () => resolve(f.result.split(',')[1]); f.readAsDataURL(blob);});
                return {base64: data, content_type: blob.type};
            })()""".replace("KEEP_IMAGE_URL", json.dumps(url))
            data = await self._evaluate(expression)
        else:
            data = await self._command("grab_image", {"url": url})
        return (base64.b64decode(data["base64"]), data.get("content_type") or "image/jpeg") if data else None

    async def aclose(self) -> None:
        if self._tab is not None:
            if self.cdp_url:
                await self._cdp("Target.closeTarget", {"targetId": self._tab})
            else:
                await self._command("tab_close")
            self._tab = None


class PlaywrightProfileTransport:
    """An optional, per-user persistent Chromium profile, never the library."""

    name = "browser-profile"

    def __init__(self, pacer: PolitePacer | None = None) -> None:
        self.pacer = pacer
        self.profile_dir = profile_directory()
        self._runtime: Any = None
        self._context: Any = None
        self._page: Any = None

    def is_available(self) -> tuple[bool, str]:
        available = util.find_spec("playwright") is not None
        return (
            available,
            "Playwright is installed; sign-in is not verified."
            if available
            else "Install keep[browser] and run playwright install chromium, or use a live bridge/caller capture.",
        )

    async def _launch(self, headed: bool = False) -> None:
        configured = resolve_library()
        library_root = Path(configured).expanduser().resolve() if not urlsplit(configured).scheme else None
        profile = self.profile_dir.resolve()
        if (library_root is not None and profile.is_relative_to(library_root)) or any(
            (ancestor / ".keep-library.json").is_file() for ancestor in [profile, *profile.parents]
        ):
            raise KeepError(
                "profile-inside-library",
                "Browser profile cannot be inside the library.",
                "Set KEEP_STATE_DIR outside the library.",
            )
        if not self.is_available()[0]:
            raise KeepError("missing-playwright", "Playwright is not installed.", self.is_available()[1])
        try:
            module = import_module("playwright.async_api")
            self._runtime = await module.async_playwright().start()
            self._context = await self._runtime.chromium.launch_persistent_context(
                str(self.profile_dir), headless=not headed
            )
            self._page = await self._context.new_page()
        except Exception:
            await self.aclose()
            raise KeepError(
                "browser-profile-unavailable",
                "Cannot launch Keep's Chromium profile.",
                "Run playwright install chromium; close other Keep profile windows. " + REMEDY,
            ) from None

    async def open_auth_session(self, site_url: str) -> None:
        if not sys.stdin.isatty() or (
            sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        ):
            raise KeepError(
                "auth-interactive-required",
                "Interactive auth requires a terminal and a headed display.",
                "Use a live browser-bridge or caller-supplied capture instead.",
            )
        await self._launch(True)
        try:
            await self._page.goto(site_url, wait_until="domcontentloaded")
            print("Sign in directly in Chromium, then close the browser window when finished.", file=sys.stderr)
            await self._context.wait_for_event("close", timeout=0)
        finally:
            await self.aclose()

    async def fetch_page(self, url: str) -> BrowserPageResult:
        async with self.pacer or shared_pacer():
            if self._context is None:
                await self._launch()
            try:
                response = await self._page.goto(url, wait_until="networkidle", timeout=30000)
                return _page(
                    url,
                    self._page.url,
                    await self._page.content(),
                    await self._page.title(),
                    response.status if response else 200,
                    self.name,
                )
            except KeepError:
                raise
            except Exception:
                raise KeepError(
                    "browser-navigation-failed", "Chromium could not render the source page.", REMEDY
                ) from None

    async def fetch_image_bytes(self, url: str, referer: str) -> tuple[bytes, str] | None:
        if self._context is None:
            raise KeepError("browser-session-required", "No profile page is open.", "Fetch the page before its images.")
        response = await self._context.request.get(url, headers={"Referer": referer})
        return (await response.body(), response.headers.get("content-type", "image/jpeg")) if response.ok else None

    async def aclose(self) -> None:
        try:
            if self._context is not None:
                await self._context.close()
        finally:
            self._context = None
            if self._runtime is not None:
                await self._runtime.stop()
                self._runtime = None


def select_browser_transport(preferred: str | None = None, pacer: PolitePacer | None = None) -> BrowserTransport:
    if preferred not in (None, "auto", "browser-bridge", "browser-profile"):
        raise KeepError(
            "browser-transport-invalid", "Unknown browser transport.", "Use auto, browser-bridge or browser-profile."
        )
    bridge = BrowserBridgeTransport(pacer)
    if preferred == "browser-bridge":
        available, detail = bridge.is_available()
        if not available:
            raise KeepError("browser-bridge-unavailable", detail, REMEDY)
        return bridge
    if preferred in (None, "auto") and bridge.configured and bridge.is_available()[0]:
        return bridge
    profile = PlaywrightProfileTransport(pacer)
    available, detail = profile.is_available()
    if not available:
        raise KeepError("browser-profile-unavailable", detail, REMEDY)
    return profile


async def acquire_browser(url: str, transport: BrowserTransport) -> AcquiredContent:
    """Localize images in the same authenticated context as the rendered page."""
    try:
        page = await transport.fetch_page(url)
        content = extract_html(page.html, page.final_url, page.title)
        content.transport = page.transport

        async def image_response(request: httpx.Request) -> httpx.Response:
            image = await transport.fetch_image_bytes(str(request.url), page.final_url)
            return (
                httpx.Response(200, content=image[0], headers={"content-type": image[1]})
                if image
                else httpx.Response(404)
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(image_response)) as client:
            return await localize_images(content, client)
    finally:
        close = getattr(transport, "aclose", None)
        if close is not None:
            await close()
