"""Hermetic structured-source watches, CLI dispatch and incremental watermarks."""

import json
from pathlib import Path
from typing import Any

from conftest import HttpFixture
import httpx
import pytest
from typer.testing import CliRunner

from keep import lib
from keep.cli import app
from keep.media.youtube import list_channel_videos
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore

pytestmark = pytest.mark.usefixtures("hermetic")


def feed_xml(base: str, paths: list[str], atom: bool = False) -> bytes:
    if atom:
        entries = "".join(
            f'<entry><id>{base}{path}</id><title>Entry {index}</title><link href="{base}{path}"/>'
            f"<published>2026-12-01T00:00:00Z</published></entry>"
            for index, path in enumerate(paths)
        )
        return f'<feed xmlns="http://www.w3.org/2005/Atom"><title>Fixture feed</title>{entries}</feed>'.encode()
    entries = "".join(
        f"<item><title>Entry {index}</title><link>{base}{path}</link>"
        "<pubDate>Tue, 01 Dec 2026 00:00:00 GMT</pubDate></item>"
        for index, path in enumerate(paths)
    )
    return f'<rss version="2.0"><channel><title>Fixture feed</title>{entries}</channel></rss>'.encode()


def populate(web_server: HttpFixture, atom: bool = False) -> str:
    for number in range(3):
        path = f"/post-{number}.md"
        body = (
            f"<html><body><article><h1>Entry {number}</h1><p>"
            + ("A durable reference explaining color and light with practical examples. " * 30)
            + "</p></article></body></html>"
        )
        web_server.routes[path] = (200, "text/html", body.encode())
    web_server.routes["/feed"] = (
        200,
        "application/atom+xml" if atom else "application/rss+xml",
        feed_xml(web_server.url, [f"/post-{index}.md" for index in range(3)], atom),
    )
    return web_server.url + "/feed"


@pytest.mark.parametrize("atom", [False, True])
async def test_feed_watch_incremental_limit_and_existing_canonical(
    web_server: HttpFixture,
    hermetic: Path,
    atom: bool,
) -> None:
    url = populate(web_server, atom)
    lib.init_library()
    await lib.save_source(web_server.url + "/post-0.md")
    watch = lib.watch_add("Fixture", url)
    assert watch.kind == "feed"
    assert (hermetic / "watches" / f"{watch.id}.json").is_file()
    assert lib.watch_list() == [watch]
    first = await lib.watch_check(watch.id, limit=1)
    result = first.results[0]
    assert result.discovered == 3
    assert result.saved == 1
    assert result.skipped == 1
    assert result.capped
    assert result.remaining_candidates == 1
    stored = lib.watch_list()[0]
    assert stored.last_checked_at
    assert stored.seen_urls == [web_server.url + "/post-1.md"]
    second = await lib.watch_check(watch.id)
    assert second.results[0].saved == 1
    last_successful_check = lib.watch_list()[0].last_checked_at
    third = await lib.watch_check(watch.id)
    assert third.results[0].saved == 0
    assert third.results[0].skipped == 3
    assert lib.watch_list()[0].last_checked_at == last_successful_check
    assert len(lib.watch_list()[0].seen_urls) == 2
    assert lib.watch_remove(watch.id)
    assert lib.watch_list() == []
    assert not lib.watch_remove(watch.id)


async def test_failed_save_does_not_advance_seen_or_watermark(web_server: HttpFixture) -> None:
    populate(web_server)
    web_server.routes["/feed"] = (200, "application/rss+xml", feed_xml(web_server.url, ["/failed.md"]))
    web_server.routes["/failed.md"] = (403, "text/html", b"<p>Sign in to read</p>")
    lib.init_library()
    watch = lib.watch_add("Retry fixture", web_server.url + "/feed")
    result = (await lib.watch_check(watch.id)).results[0]
    assert result.failed == 1
    assert result.saved == 0
    stored = lib.watch_list()[0]
    assert stored.seen_urls == []
    assert stored.last_checked_at is None
    web_server.routes["/failed.md"] = web_server.routes["/post-0.md"]
    retry = (await lib.watch_check(watch.id)).results[0]
    assert retry.saved == 1
    assert lib.watch_list()[0].seen_urls == [web_server.url + "/failed.md"]


def test_watch_cli_add_list_check_remove(web_server: HttpFixture) -> None:
    url = populate(web_server)
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    added = runner.invoke(app, ["watch", "add", "CLI fixture", url, "--json"])
    assert added.exit_code == 0, added.output
    watch_id = json.loads(added.stdout)["id"]
    listed = runner.invoke(app, ["watch", "list", "--json"])
    assert json.loads(listed.stdout)[0]["id"] == watch_id
    checked = runner.invoke(app, ["watch", "check", watch_id, "--limit", "1", "--json"])
    assert checked.exit_code == 0, checked.output
    result = json.loads(checked.stdout)["results"][0]
    assert result["capped"] is True
    assert result["remaining_candidates"] == 2
    assert json.loads(runner.invoke(app, ["watch", "remove", watch_id, "--json"]).stdout) == {"removed": True}


async def test_youtube_channel_atom_listing_and_incremental_check(
    web_server: HttpFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    youtube_url = "https://www.youtube.com/watch?v=new123"
    web_server.routes["/channel.xml"] = (
        200,
        "application/atom+xml",
        feed_xml("https://www.youtube.com", ["/watch?v=new123"], atom=True),
    )
    original_get = httpx.get
    requested: list[str] = []

    def get(url: str, **kwargs: Any) -> httpx.Response:
        requested.append(url)
        assert url == "https://www.youtube.com/feeds/videos.xml?channel_id=UCfixture"
        return original_get(web_server.url + "/channel.xml", **kwargs)

    monkeypatch.setattr(httpx, "get", get)
    entries = list_channel_videos("https://www.youtube.com/channel/UCfixture")
    assert entries[0].url == youtube_url
    assert entries[0].published == "2026-12-01T00:00:00Z"
    assert entries[0].title == "Entry 0"
    original_save = lib.save_source

    async def save(target: str, **kwargs: Any):
        return await original_save(capture="# Channel video\n\nSaved transcript.", source=target, **kwargs)

    monkeypatch.setattr(lib, "save_source", save)
    lib.init_library()
    watch = lib.watch_add("Channel fixture", "https://www.youtube.com/channel/UCfixture")
    assert watch.kind == "youtube_channel"
    assert (await lib.watch_check(watch.id)).results[0].saved == 1
    assert (await lib.watch_check(watch.id)).results[0].saved == 0
    assert lib.watch_list()[0].seen_urls == [youtube_url]
    assert len(requested) == 3


async def test_unstructured_site_does_not_advance_state(web_server: HttpFixture) -> None:
    web_server.routes["/archive"] = (200, "text/html", b"<html><body>Author archive</body></html>")
    lib.init_library()
    watch = lib.watch_add("Archive fixture", web_server.url + "/archive", author="Fixture author")
    assert watch.kind == "site_author"
    result = (await lib.watch_check(watch.id)).results[0]
    assert result.errors
    assert result.saved == 0
    assert lib.watch_list()[0].last_checked_at is None
    assert LibraryStore(open_backend()).list_item_ids() == []


async def test_global_limit_across_watches(web_server: HttpFixture) -> None:
    url = populate(web_server)
    lib.init_library()
    lib.watch_add("First", url, kind="feed")
    lib.watch_add("Second", url, kind="feed")
    result = await lib.watch_check(limit=1)
    assert result.checked == 2
    assert sum(entry.saved for entry in result.results) == 1
    assert all(entry.capped for entry in result.results)
    assert all(entry.remaining_candidates == 2 for entry in result.results)
