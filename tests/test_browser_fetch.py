"""Real local HTTP/WebSocket fixtures, browser protocol doubles and polite discovery."""

import asyncio
import base64
from importlib import util
from io import StringIO
import json
from pathlib import Path
import stat
from types import SimpleNamespace
from typing import Any

from conftest import HttpFixture, png_bytes
from fake_intelligence import FakeIntelligence
import pytest
from typer.testing import CliRunner
from websockets.asyncio.server import ServerConnection, serve

from keep import lib
from keep.acquisition import browser
from keep.acquisition.browser import (
    BrowserBridgeTransport,
    BrowserPageResult,
    PlaywrightProfileTransport,
    PolitePacer,
    acquire_browser,
    select_browser_transport,
)
from keep.cli import app, auth_command
from keep.media import cookies, youtube
from keep.schemas import KeepError
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore

pytestmark = pytest.mark.usefixtures("hermetic")

ARTICLE = (
    "<html><title>Member lighting</title><article><h1>Member lighting</h1><p>"
    + ("Lighting uses a soft key and a white bounce card. " * 12)
    + "</p><img src='/image.png'></article></html>"
)


def feed(web_server: HttpFixture) -> str:
    site = web_server.url + "/archive"
    web_server.routes["/archive"] = (
        200,
        "text/html",
        b'<link rel="alternate" type="application/rss+xml" href="/feed.xml">',
    )
    entries = "".join(
        f"<item><title>Lighting {number}</title><link>{web_server.url}/post-{number}.html</link>"
        f"<author>fixture-author</author><pubDate>2026-12-0{number}T00:00:00Z</pubDate></item>"
        for number in (1, 2, 3)
    )
    web_server.routes["/feed.xml"] = (
        200,
        "application/rss+xml",
        f"<rss version='2.0'><channel><title>Fixture</title>{entries}</channel></rss>".encode(),
    )
    for number in (1, 2, 3):
        web_server.routes[f"/post-{number}.html"] = (
            200,
            "text/html",
            ARTICLE.replace("Member lighting", f"Lighting {number}").encode(),
        )
    web_server.routes["/image.png"] = (200, "image/png", png_bytes())
    return site


async def test_pacer_serializes_and_delays() -> None:
    pacer = PolitePacer(0.02, 0.02)
    events: list[tuple[str, float]] = []
    active = 0

    async def navigation() -> None:
        nonlocal active
        async with pacer:
            assert active == 0
            active += 1
            events.append(("start", asyncio.get_running_loop().time()))
            await asyncio.sleep(0.01)
            events.append(("end", asyncio.get_running_loop().time()))
            active -= 1

    await asyncio.gather(navigation(), navigation(), navigation())
    assert [event[0] for event in events] == ["start", "end"] * 3
    assert events[2][1] - events[1][1] >= 0.018
    assert events[4][1] - events[3][1] >= 0.018


async def test_pacer_cancellation_releases_lock() -> None:
    pacer = PolitePacer(1, 1)
    async with pacer:
        pass
    entered = asyncio.Event()

    async def waiting() -> None:
        entered.set()
        async with pacer:
            pytest.fail("Should be cancelled during delay")

    task = asyncio.create_task(waiting())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pacer.min_delay_seconds = pacer.max_delay_seconds = 0
    async with pacer:
        pass


@pytest.mark.parametrize(("minimum", "maximum"), [(-1, 2), (3, 1), (0, float("nan"))])
def test_invalid_pacing(minimum: float, maximum: float) -> None:
    with pytest.raises(KeepError, match="delay"):
        PolitePacer(minimum, maximum)


def test_auto_selection_and_explicit_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AMPLIFIER_BROWSER_BRIDGE_HUB_URL", "ws://127.0.0.1:1/agent")
    monkeypatch.setenv("AMPLIFIER_BROWSER_BRIDGE_TOKEN", "fixture-token")
    monkeypatch.setattr(BrowserBridgeTransport, "is_available", lambda self: (True, "live"))
    monkeypatch.setattr(PlaywrightProfileTransport, "is_available", lambda self: (True, "installed"))
    assert isinstance(select_browser_transport(), BrowserBridgeTransport)
    assert isinstance(select_browser_transport("browser-profile"), PlaywrightProfileTransport)
    monkeypatch.setattr(BrowserBridgeTransport, "is_available", lambda self: (False, "disconnected"))
    assert isinstance(select_browser_transport(), PlaywrightProfileTransport)
    with pytest.raises(KeepError, match="disconnected"):
        select_browser_transport("browser-bridge")


def test_bare_install_status_and_noninteractive_auth(monkeypatch: pytest.MonkeyPatch, hermetic: Path) -> None:
    original = util.find_spec
    monkeypatch.setattr(browser.util, "find_spec", lambda name: None if name == "playwright" else original(name))
    status = lib.auth_status("https://example.test")
    assert not status.playwright_installed
    assert not status.bridge_configured
    assert not Path(status.profile_dir).is_relative_to(hermetic)
    assert status.site_authenticated is None
    monkeypatch.setattr(browser.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    result = CliRunner().invoke(app, ["auth", "https://example.test", "--json"])
    assert result.exit_code == 1
    assert "caller-supplied capture" in result.stderr


async def test_unreachable_bridge_and_remote_cdp_fail_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEEP_BROWSER_CDP_URL", "http://example.test:9222")
    with pytest.raises(KeepError, match="local endpoint"):
        await BrowserBridgeTransport().fetch_page("https://example.test")
    monkeypatch.delenv("KEEP_BROWSER_CDP_URL")
    monkeypatch.setenv("AMPLIFIER_BROWSER_BRIDGE_HUB_URL", "ws://127.0.0.1:1/agent")
    monkeypatch.setenv("AMPLIFIER_BROWSER_BRIDGE_TOKEN", "fixture-token")
    available, detail = await asyncio.to_thread(BrowserBridgeTransport().is_available)
    assert not available
    assert "caller-supplied capture" not in detail
    assert "keep save --from-file" in detail


async def test_bridge_wire_page_dom_images_and_owned_tab_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[str] = []

    async def handler(socket: ServerConnection) -> None:
        request = json.loads(await socket.recv())
        assert request["token"] == "fixture-token"
        response: dict[str, Any] = {"v": 1, "id": request["id"], "type": "result", "ok": True}
        if request["type"] == "list_devices":
            response["devices"] = [{"device_id": "fixture-browser", "tier": "live"}]
        else:
            command = request["command"]
            commands.append(command)
            assert request["target"]["device_id"] == "fixture-browser"
            if command == "tab_open":
                assert request["args"]["active"] is False
                response["result"] = {"tab_id": 7, "window_id": 1}
            elif command == "page_state":
                response["result"] = {
                    "url": "https://example.test/article",
                    "title": "Member lighting",
                    "outer_html": ARTICLE,
                    "outer_html_truncated": False,
                }
            elif command == "grab_image":
                assert request["target"]["tab_id"] == 7
                response["result"] = {"base64": base64.b64encode(png_bytes()).decode(), "content_type": "image/png"}
            else:
                response["result"] = {}
        await socket.send(json.dumps(response))

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("AMPLIFIER_BROWSER_BRIDGE_HUB_URL", f"ws://127.0.0.1:{port}/agent")
        monkeypatch.setenv("AMPLIFIER_BROWSER_BRIDGE_TOKEN", "fixture-token")
        transport = BrowserBridgeTransport(PolitePacer(0, 0))
        available, _ = await asyncio.to_thread(transport.is_available)
        assert available
        content = await acquire_browser("https://example.test/article", transport)
        assert content.transport == "browser-bridge"
        assert content.assets
        assert "assets/" in content.body
    assert commands == ["tab_open", "wait_for", "page_state", "grab_image", "tab_close"]


async def test_cdp_version_websocket_dom_and_referer_images(
    web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    methods: list[str] = []

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            method = request["method"]
            methods.append(method)
            result: dict[str, Any] = {}
            if method == "Target.createTarget":
                result = {"targetId": "owned-target"}
            elif method == "Target.attachToTarget":
                assert request["params"]["targetId"] == "owned-target"
                result = {"sessionId": "fixture-session"}
            elif method == "Runtime.evaluate":
                assert request["sessionId"] == "fixture-session"
                expression = request["params"]["expression"]
                value: Any = True
                if expression == browser.DOM_SCRIPT:
                    value = json.dumps(
                        {
                            "html": ARTICLE,
                            "final_url": web_server.url + "/member",
                            "title": "Lighting",
                            "status_code": 200,
                        }
                    )
                elif "FileReader" in expression:
                    assert "credentials: 'include'" in expression
                    value = {"base64": base64.b64encode(png_bytes()).decode(), "content_type": "image/png"}
                result = {"result": {"value": value}}
            await socket.send(json.dumps({"id": request["id"], "result": result}))

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        web_server.routes["/json/version"] = (
            200,
            "application/json",
            json.dumps({"webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/browser/fixture"}).encode(),
        )
        monkeypatch.setenv("KEEP_BROWSER_CDP_URL", web_server.url)
        transport = BrowserBridgeTransport(PolitePacer(0, 0))
        content = await acquire_browser(web_server.url + "/member", transport)
        assert content.assets
        assert content.transport == "browser-bridge"
    assert "Browser.getVersion" in methods
    assert "Page.navigate" in methods
    assert methods[-1] == "Target.closeTarget"


async def test_independent_pacers_share_sequential_lane() -> None:
    active = 0

    async def navigation(pacer: PolitePacer) -> None:
        nonlocal active
        async with pacer:
            active += 1
            assert active == 1
            await asyncio.sleep(0.01)
            active -= 1

    await asyncio.gather(navigation(PolitePacer(0, 0)), navigation(PolitePacer(0, 0)))


async def test_profile_paywall_refused_and_no_assets_written(hermetic: Path) -> None:
    class Page:
        url = "https://example.test/member"

        async def goto(self, *args: Any, **kwargs: Any) -> Any:
            return SimpleNamespace(status=200)

        async def title(self) -> str:
            return "Article"

        async def content(self) -> str:
            return "<article><h1>Subscribe to continue reading</h1></article>"

    transport = PlaywrightProfileTransport(PolitePacer(0, 0))
    transport._context = object()
    transport._page = Page()
    with pytest.raises(KeepError, match="incomplete content"):
        await transport.fetch_page("https://example.test/member")
    assert not hermetic.exists()


class FixtureBrowser:
    name = "browser-profile"
    profile_dir: Path | None = None

    def __init__(self, site: str, pacer: PolitePacer) -> None:
        self.site = site
        self.pacer = pacer
        self.pages: list[str] = []

    def is_available(self) -> tuple[bool, str]:
        return True, "fixture"

    async def fetch_page(self, url: str) -> BrowserPageResult:
        async with self.pacer:
            self.pages.append(url)
            html = (
                ARTICLE
                if "post-" in url
                else f'<a href="{self.site}/post-1.html">Lighting</a><a href="{self.site}/page2">Next</a>'
            )
            return browser._page(url, url, html, "Fixture", 200, self.name)

    async def fetch_image_bytes(self, url: str, referer: str) -> tuple[bytes, str] | None:
        return png_bytes(), "image/png"


async def test_feed_first_dry_run_cap_dedup_and_confirmed_watermark(
    web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib.init_library()
    site = feed(web_server)
    watch = lib.watch_add("Fixture", site, kind="site")
    intelligence = FakeIntelligence()

    def no_browser(*args: Any, **kwargs: Any) -> None:
        pytest.fail("A structured feed must not navigate a browser")

    monkeypatch.setattr(lib.fetch, "select_browser_transport", no_browser)
    dry = await lib.fetch_from_site(
        site, query="Lighting", dry_run=True, watch_id=watch.id, limit=1, intelligence=intelligence
    )
    assert len(dry.candidates) == 1
    assert dry.capped
    assert dry.remaining_candidates == 2
    assert not lib.list_items().items
    assert not LibraryStore(open_backend()).read_watch(watch.id).seen_urls
    first = await lib.fetch_from_site(site, watch_id=watch.id, limit=1, intelligence=intelligence)
    assert len(first.saved) == 1
    assert first.watermark_updated
    assert first.capped
    assert LibraryStore(open_backend()).read_watch(watch.id).last_checked_at is None
    second = await lib.fetch_from_site(site, since_last=True, watch_id=watch.id, intelligence=intelligence)
    assert len(second.saved) == 2
    assert any(candidate.already_saved for candidate in second.candidates)
    checked = LibraryStore(open_backend()).read_watch(watch.id)
    assert len(checked.seen_urls) == 3
    assert checked.last_checked_at
    third = await lib.fetch_from_site(site, since_last=True, watch_id=watch.id, intelligence=intelligence)
    assert not third.saved
    assert not intelligence.requests


async def test_feed_failure_advances_only_successful_seen_urls(web_server: HttpFixture) -> None:
    lib.init_library()
    site = feed(web_server)
    watch = lib.watch_add("Fixture", site, kind="site")
    web_server.routes["/post-2.html"] = (403, "text/html", b"Forbidden")
    with pytest.raises(KeepError):
        await lib.fetch_from_site(site, watch_id=watch.id, intelligence=FakeIntelligence())
    record = LibraryStore(open_backend()).read_watch(watch.id)
    assert record.seen_urls == [web_server.url + "/post-1.html"]
    assert record.last_checked_at is None


async def test_feed_filters_author_and_since(web_server: HttpFixture) -> None:
    lib.init_library()
    site = feed(web_server)
    result = await lib.fetch_from_site(
        site, author="fixture-author", since="2026-12-03", dry_run=True, intelligence=FakeIntelligence()
    )
    assert [candidate.url for candidate in result.candidates] == [web_server.url + "/post-3.html"]
    empty = await lib.fetch_from_site(site, author="unknown-author", dry_run=True, intelligence=FakeIntelligence())
    assert not empty.candidates


async def test_partial_query_does_not_advance_broader_watch_date(web_server: HttpFixture) -> None:
    lib.init_library()
    site = feed(web_server)
    watch = lib.watch_add("Fixture", site, kind="site")
    result = await lib.fetch_from_site(site, query="Lighting 1", watch_id=watch.id, intelligence=FakeIntelligence())
    assert len(result.saved) == 1
    store = LibraryStore(open_backend())
    assert store.read_watch(watch.id).last_checked_at is None
    remaining = await lib.fetch_from_site(site, since_last=True, watch_id=watch.id, intelligence=FakeIntelligence())
    assert len(remaining.saved) == 2


async def test_browser_discovery_save_pacing_and_pagination_cap(
    web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib.init_library()
    instance = FixtureBrowser(web_server.url, PolitePacer(0, 0))
    monkeypatch.setattr(lib.fetch, "select_browser_transport", lambda preferred, pacer: instance)
    monkeypatch.setattr(lib.save, "select_browser_transport", lambda preferred, pacer: instance)
    intelligence = FakeIntelligence(
        {
            "candidates": [{"url": web_server.url + "/post-1.html", "title": "Lighting", "published": "2026-12-01"}],
            "next_page_url": web_server.url + "/page2",
        }
    )
    result = await lib.fetch_from_site(
        web_server.url, query="lighting", limit=1, min_delay=0, max_delay=0, intelligence=intelligence
    )
    assert result.capped
    assert len(result.saved) == 1
    assert result.saved[0].transport == "browser-profile"
    assert instance.pages == [web_server.url, web_server.url + "/post-1.html"]
    assert lib.get_item(result.saved[0].item_id).assets


async def test_browser_discovery_rejects_invented_links(
    web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib.init_library()
    instance = FixtureBrowser(web_server.url, PolitePacer(0, 0))
    monkeypatch.setattr(lib.fetch, "select_browser_transport", lambda preferred, pacer: instance)
    intelligence = FakeIntelligence(
        {"candidates": [{"url": "https://invented.test/no", "title": "No", "published": None}]}
    )
    with pytest.raises(KeepError, match="absent from the page"):
        await lib.fetch_from_site(web_server.url, dry_run=True, intelligence=intelligence)
    assert not lib.list_items().items


async def test_browser_profile_cannot_be_inside_library(monkeypatch: pytest.MonkeyPatch, hermetic: Path) -> None:
    lib.init_library()
    instance = FixtureBrowser("https://example.test", PolitePacer(0, 0))
    instance.profile_dir = hermetic / "browser-profile"
    monkeypatch.setattr(lib.save, "select_browser_transport", lambda preferred, pacer: instance)
    with pytest.raises(KeepError, match="inside the library"):
        await lib.save_source("https://example.test/member", transport="browser-profile")


async def test_direct_never_navigates_browser(web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    lib.init_library()
    web_server.routes["/article.html"] = (403, "text/html", b"Forbidden")
    monkeypatch.setattr(lib.save, "select_browser_transport", lambda *args: pytest.fail("Browser forbidden for direct"))
    with pytest.raises(KeepError) as error:
        await lib.save_source(web_server.url + "/article.html", transport="direct")
    assert error.value.code == "access-blocked"


@pytest.mark.parametrize(
    "raw",
    [
        "SID=fixture-secret; SECOND=value=with=equals",
        "cookie: SID=fixture-secret; SECOND=value=with=equals",
        "Cookie: SID=fixture-secret; SECOND=value=with=equals",
        "curl 'https://www.youtube.com/watch?v=fixture' -H 'cookie: SID=fixture-secret; SECOND=value=with=equals'",
        'curl "https://www.youtube.com/" -H "Cookie: SID=fixture-secret; SECOND=value=with=equals"',
        "curl 'https://www.youtube.com/' -b 'SID=fixture-secret; SECOND=value=with=equals'",
        "curl 'https://www.youtube.com/' --cookie 'SID=fixture-secret; SECOND=value=with=equals'",
    ],
)
def test_parse_cookie_header_and_curl_shapes(raw: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cookies.time, "time", lambda: 1000)
    result = cookies.parse_cookie_input(raw)
    expiry = str(1000 + 10 * 365 * 24 * 3600)
    assert result == (
        "# Netscape HTTP Cookie File\n\n"
        f".youtube.com\tTRUE\t/\tTRUE\t{expiry}\tSID\tfixture-secret\n"
        f".youtube.com\tTRUE\t/\tTRUE\t{expiry}\tSECOND\tvalue=with=equals\n"
    )


def test_parse_netscape_preserves_valid_rows_and_httponly() -> None:
    rows = (
        ".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tfixture-secret\n"
        "#HttpOnly_.google.com\tTRUE\t/\tFALSE\t0\tAUTH\tvalue\n"
        "www.youtube.com\tFALSE\t/\tTRUE\t0\tEMPTY\t\n"
    )
    assert cookies.parse_cookie_input("# Netscape HTTP Cookie File\n# discard comment\n\n" + rows) == (
        "# Netscape HTTP Cookie File\n\n" + rows
    )
    assert cookies.parse_cookie_input(rows) == "# Netscape HTTP Cookie File\n\n" + rows


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "  \n",
        "not cookies",
        "cookie:",
        "=secret",
        "SID=value; invalid",
        "curl 'https://www.youtube.com/?a=b'",
        "curl -b 'unclosed",
        "curl -b cookie-file.txt",
        "# Netscape HTTP Cookie File\n# no rows",
        ".youtube.com\tTRUE\t/\tTRUE\tbad\tSID\tsecret",
        ".youtube.com\tINVALID\t/\tTRUE\t0\tSID\tsecret",
        ".youtube.com\tTRUE\tnot-path\tTRUE\t0\tSID\tsecret",
        ".youtube.com\tTRUE\t/\tTRUE\t0\tSID",
        "SID=secret\ninjected:value",
    ],
)
def test_invalid_cookie_input_is_loud_and_secret_safe(raw: str) -> None:
    with pytest.raises(KeepError) as failure:
        cookies.parse_cookie_input(raw)
    assert failure.value.code == "cookies-invalid"
    assert "secret" not in str(failure.value)


def test_cookie_import_permissions_atomicity_and_library_guard(
    hermetic: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = cookies.import_youtube_cookies(raw="SID=before")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    before = path.read_bytes()
    original_replace = Path.replace

    def fail(temporary: Path, destination: Path) -> Path:
        assert destination == path
        assert path.read_bytes() == before
        assert stat.S_IMODE(temporary.stat().st_mode) == 0o600
        raise OSError("fixture-private-cookie")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(KeepError) as failure:
        cookies.import_youtube_cookies(raw="SID=after")
    assert "fixture-private-cookie" not in str(failure.value)
    assert path.read_bytes() == before
    assert list(path.parents[0].iterdir()) == [path]
    monkeypatch.setattr(Path, "replace", original_replace)
    monkeypatch.setenv("KEEP_STATE_DIR", str(hermetic / "state"))
    with pytest.raises(KeepError) as failure:
        cookies.import_youtube_cookies(raw="SID=secret", library_root=hermetic)
    assert failure.value.code == "cookies-inside-library"
    assert not hermetic.exists()


@pytest.mark.parametrize("from_file", [False, True])
def test_auth_youtube_cli_import_status_and_clear(tmp_path: Path, from_file: bool) -> None:
    runner = CliRunner()
    source = tmp_path / "export.txt"
    source.write_text("cookie: SID=fixture-secret")
    arguments = ["auth", "youtube", "--import-cookies", "--json"]
    if from_file:
        arguments += ["--from-file", str(source)]
    result = runner.invoke(app, arguments, input=None if from_file else "cookie: SID=fixture-secret\n")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    path = cookies.youtube_cookies_path()
    assert payload["youtube_cookies_path"] == str(path)
    assert payload["youtube_cookies_saved"]
    assert payload["site_authenticated"] is None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "fixture-secret" not in result.output
    status = runner.invoke(app, ["auth", "status", "--json"])
    assert status.exit_code == 0, status.output
    assert json.loads(status.stdout)["youtube_cookies_saved"]
    assert "fixture-secret" not in status.output
    cleared = runner.invoke(app, ["auth", "youtube", "--clear-cookies", "--json"])
    assert cleared.exit_code == 0, cleared.output
    assert not json.loads(cleared.stdout)["youtube_cookies_saved"]
    assert not path.exists()
    assert not cookies.clear_youtube_cookies()


def test_auth_empty_stdin_fails_without_writing() -> None:
    result = CliRunner().invoke(app, ["auth", "youtube", "--import-cookies"], input="")
    assert result.exit_code == 1
    assert "No valid cookie input" in result.stderr
    assert not result.stdout
    assert not cookies.youtube_cookies_path().exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["youtube"],
        ["youtube", "--import-cookies", "--clear-cookies"],
        ["youtube", "--clear-cookies", "--from-file", "export.txt"],
        ["status", "--import-cookies"],
        ["youtube", "--from-file", "export.txt"],
    ],
)
def test_auth_cookie_invalid_flag_combinations(arguments: list[str]) -> None:
    result = CliRunner().invoke(app, ["auth", *arguments])
    assert result.exit_code == 1
    assert "Invalid YouTube cookie action" in result.stderr


def test_cookie_resolution_precedence_direct_and_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hermetic: Path,
) -> None:
    url = "https://www.youtube.com/watch?v=fixture"
    explicit = tmp_path / "explicit.txt"
    explicit.write_text(cookies.parse_cookie_input("SID=explicit"))
    environment = tmp_path / "environment.txt"
    environment.write_text(cookies.parse_cookie_input("SID=environment"))
    monkeypatch.setenv("KEEP_YOUTUBE_COOKIES_FILE", str(environment))
    assert cookies.resolve_media_cookies(url) == (environment, "env_cookies", None)
    saved = cookies.import_youtube_cookies(raw="SID=saved")
    assert cookies.resolve_media_cookies(url) == (saved, "saved_cookies", None)
    assert cookies.resolve_media_cookies(url, transport="direct") == (None, "anonymous", None)
    for transport in ("auto", "direct", "browser-profile", "browser-bridge"):
        assert cookies.resolve_media_cookies(url, explicit, transport) == (explicit, "cookies_file", None)
    assert cookies.resolve_media_cookies("https://media.test/video.mp4") == (None, "anonymous", None)
    with pytest.raises(KeepError) as failure:
        cookies.resolve_media_cookies(url, tmp_path / "missing")
    assert failure.value.code == "cookies-file-missing"
    saved.unlink()
    environment.unlink()
    with pytest.raises(KeepError) as failure:
        cookies.resolve_media_cookies(url)
    assert failure.value.code == "cookies-file-missing"
    monkeypatch.delenv("KEEP_YOUTUBE_COOKIES_FILE")
    assert cookies.resolve_media_cookies(url) == (None, "anonymous", None)
    monkeypatch.setenv("KEEP_STATE_DIR", str(hermetic / "state"))
    unsafe = cookies.youtube_cookies_path()
    unsafe.parents[0].mkdir(parents=True)
    unsafe.write_text(cookies.parse_cookie_input("SID=unsafe"))
    with pytest.raises(KeepError) as failure:
        cookies.resolve_media_cookies(url, library_root=hermetic)
    assert failure.value.code == "cookies-inside-library"


@pytest.mark.parametrize("problem", ["missing-profile", "missing-playwright", "empty-cookies", "launch-failure"])
def test_profile_media_resolution_never_downgrades_anonymously(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    profile = tmp_path / "profile"
    if problem != "missing-profile":
        profile.mkdir()
    monkeypatch.setattr(cookies.util, "find_spec", lambda name: None if problem == "missing-playwright" else object())

    async def read(profile_dir: Path) -> list[dict[str, Any]]:
        if problem == "launch-failure":
            raise RuntimeError("fixture-cookie-secret")
        return [{"name": "SID", "value": "secret", "domain": ".notyoutube.com"}]

    monkeypatch.setattr(cookies, "_read_profile_cookies", read)
    with pytest.raises(KeepError) as failure:
        cookies.resolve_media_cookies(
            "https://www.youtube.com/watch?v=fixture", transport="browser-profile", profile_dir=profile
        )
    assert failure.value.code == "media-auth-required"
    assert "--import-cookies" in failure.value.remedy
    assert "fixture-cookie-secret" not in str(failure.value)


def test_profile_export_filters_cookie_domains_and_preserves_attributes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(cookies.util, "find_spec", lambda name: object())

    async def read(profile_dir: Path) -> list[dict[str, Any]]:
        assert profile_dir == profile
        return [
            {
                "name": "SID",
                "value": "youtube-secret",
                "domain": ".youtube.com",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
            },
            {"name": "AUTH", "value": "google-secret", "domain": "accounts.google.com", "expires": 2000000000},
            {"name": "OTHER", "value": "excluded", "domain": ".notyoutube.com"},
        ]

    monkeypatch.setattr(cookies, "_read_profile_cookies", read)
    effective, mode, ephemeral = cookies.resolve_media_cookies(
        "https://www.youtube.com/watch?v=fixture",
        transport="browser-profile",
        profile_dir=profile,
    )
    assert mode == "browser_profile"
    assert ephemeral == effective
    assert effective is not None
    try:
        assert stat.S_IMODE(effective.stat().st_mode) == 0o600
        text = effective.read_text()
        assert "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tyoutube-secret" in text
        assert "accounts.google.com\tFALSE\t/\tFALSE\t2000000000\tAUTH\tgoogle-secret" in text
        assert "excluded" not in text
    finally:
        effective.unlink()


async def test_profile_reader_uses_headless_persistent_context_and_closes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    events = []

    class Context:
        async def cookies(self) -> list[dict]:
            return [{"name": "SID", "value": "fixture", "domain": ".youtube.com"}]

        async def close(self) -> None:
            events.append("close")

    class Runtime:
        chromium: Any

        def __init__(self) -> None:
            self.chromium = self

        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *args: Any) -> None:
            events.append("stop")

        async def launch_persistent_context(self, profile_dir: str, headless: bool) -> Context:
            assert profile_dir == str(tmp_path)
            assert headless
            return Context()

    monkeypatch.setattr(cookies, "import_module", lambda name: SimpleNamespace(async_playwright=Runtime))
    result = await cookies._read_profile_cookies(tmp_path)
    assert result[0]["name"] == "SID"
    assert events == ["close", "stop"]


@pytest.mark.parametrize("action", ["initial", "refresh", "video", "audio"])
@pytest.mark.parametrize("failure", [False, True])
async def test_media_profile_exports_always_deleted_in_save_finally(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    failure: bool,
) -> None:
    lib.init_library()
    url = "https://www.youtube.com/watch?v=fixture"
    initial = youtube.MediaContent("## Transcript\n\nText.\n", "Fixture", url, "yt-dlp", source_type="video")
    initial.video_fields = {"video_id": "fixture"}
    monkeypatch.setattr(youtube, "acquire_media", lambda *args, **kwargs: initial)
    saved = await lib.save_source(url) if action != "initial" else None
    profile = cookies.profile_directory()
    profile.mkdir(parents=True)
    monkeypatch.setattr(cookies.util, "find_spec", lambda name: object())

    async def read(profile_dir: Path) -> list[dict[str, Any]]:
        return [{"name": "SID", "value": "fixture-secret", "domain": ".youtube.com"}]

    monkeypatch.setattr(cookies, "_read_profile_cookies", read)
    exported: list[Path] = []

    def check(path: Path, auth_mode: str) -> None:
        assert auth_mode == "browser_profile"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        exported.append(path)
        if failure:
            raise youtube._classify_media_error(Exception("HTTP Error 403"), "captions", auth_mode)

    def acquire(*args: Any, **kwargs: Any) -> youtube.MediaContent:
        check(kwargs["cookies_file"], kwargs["auth_mode"])
        return initial

    def assets(url: str, video: bool, audio: bool, cookies_file: Path, auth_mode: str) -> tuple[dict, list, None]:
        check(cookies_file, auth_mode)
        return {}, [], None

    monkeypatch.setattr(youtube, "acquire_media", acquire)
    monkeypatch.setattr(youtube, "media_assets", assets)

    async def save() -> None:
        await lib.save_source(
            saved.item_id if saved else url,
            transport="browser-profile",
            refresh=action == "refresh",
            keep_video=action == "video",
            keep_audio=action == "audio",
        )

    if failure:
        with pytest.raises(KeepError) as error:
            await save()
        assert error.value.code == "media-auth-required"
    else:
        await save()
    assert len(exported) == 1
    assert not exported[0].exists()


async def test_media_browser_bridge_fails_loudly_before_network(monkeypatch: pytest.MonkeyPatch) -> None:
    lib.init_library()
    monkeypatch.setattr(youtube, "acquire_media", lambda *args, **kwargs: pytest.fail("No anonymous media fallback"))
    with pytest.raises(KeepError) as failure:
        await lib.save_source("https://www.youtube.com/watch?v=fixture", transport="browser-bridge")
    assert failure.value.code == "media-transport-unsupported"
    assert "--cookies-file" in failure.value.remedy
    assert "--transport browser-profile" in failure.value.remedy


def test_cookie_auth_tty_instructions_go_to_stderr_only(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class TtyInput(StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(browser.sys, "stdin", TtyInput("SID=fixture-private-cookie"))
    auth_command("youtube", import_cookies=True, json=True)
    captured = capsys.readouterr()
    assert "DevTools" in captured.err
    assert "without logging out" in captured.err
    assert "fixture-private-cookie" not in captured.err + captured.out
    assert json.loads(captured.out)["youtube_cookies_saved"]


def test_cookie_import_refuses_symlink_destination_into_library(hermetic: Path) -> None:
    lib.init_library()
    destination = cookies.youtube_cookies_path()
    destination.parents[0].mkdir(parents=True)
    destination.symlink_to(hermetic / "secret.txt")
    with pytest.raises(KeepError) as failure:
        cookies.import_youtube_cookies(raw="SID=fixture-private-cookie")
    assert failure.value.code == "cookies-inside-library"
    assert not (hermetic / "secret.txt").exists()


def test_google_only_profile_is_not_youtube_auth_and_export_is_deleted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(cookies.util, "find_spec", lambda name: object())

    async def read(profile_dir: Path) -> list[dict[str, Any]]:
        return [{"name": "AUTH", "value": "fixture-private-cookie", "domain": ".google.com"}]

    monkeypatch.setattr(cookies, "_read_profile_cookies", read)
    exported: list[Path] = []
    original = cookies._write_secret

    def write(text: str, directory: Path | None = None) -> Path:
        path = original(text, tmp_path)
        exported.append(path)
        return path

    monkeypatch.setattr(cookies, "_write_secret", write)
    with pytest.raises(KeepError) as failure:
        cookies.resolve_media_cookies(
            "https://www.youtube.com/watch?v=fixture",
            transport="browser-profile",
            profile_dir=profile,
        )
    assert failure.value.code == "media-auth-required"
    assert "No YouTube cookies" in str(failure.value)
    assert len(exported) == 1
    assert not exported[0].exists()
