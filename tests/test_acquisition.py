"""Loopback HTTP and synthetic caller-capture integration tests."""

from email.message import EmailMessage
from io import BytesIO
import json
from pathlib import Path

from conftest import HttpFixture, png_bytes
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, StreamObject
import pytest

from keep import lib
from keep.acquisition.capture import ingest_capture
from keep.acquisition.feeds import fetch_feed, parse_feed
from keep.acquisition.web import detect_access_wall
from keep.media import youtube
from keep.schemas import KeepError

pytestmark = pytest.mark.usefixtures("hermetic")


def illustrated_html() -> bytes:
    return (
        '<html><head><title>Fallback title</title><meta name="author" content="Fixture Author">'
        '<meta property="article:published_time" content="2026-12-01T00:00:00Z"></head><body><article>'
        "<h1>Practical optics</h1><p>"
        + "A practical guide to lenses, optics, and illumination. "
        * 12
        + '</p><p>See the <a href="/reference">reference link</a>.</p>'
        "<table><tr><th>Lens</th><th>Value</th></tr><tr><td>Wide</td><td>24</td></tr></table>"
        "<pre><code>def example():\n    return 42\n</code></pre>"
        '<p><img src="/picture.png" alt="Diagram"></p><p><img src="/pixel.png" alt="Pixel"></p>'
        '<p><img src="/missing.png" alt="Failed"></p></article></body></html>'
    ).encode()


async def test_md_twin_is_preferred_and_images_are_local(web_server: HttpFixture, hermetic: Path) -> None:
    lib.init_library()
    web_server.routes["/article.md"] = (200, "text/markdown", b"# Native Markdown\n\nOptics ![figure](/picture.png)")
    web_server.routes["/picture.png"] = (200, "image/png", png_bytes())
    result = await lib.save_source(web_server.url + "/article")
    assert result.transport == "md-suffix"
    assert result.title == "Native Markdown"
    assert result.assets_saved == 1
    assert "/article" not in web_server.requests
    saved = lib.get_item(result.item_id)
    assert "](assets/img-01-" in saved.content
    assert (hermetic / f"items/{result.item_id}" / saved.assets[0].local_path).read_bytes() == png_bytes()
    assert saved.assets[0].width == 8
    assert saved.assets[0].height == 6
    assert saved.assets[0].sha256


async def test_html_extraction_preserves_tables_code_links_and_image_failures(
    web_server: HttpFixture, hermetic: Path
) -> None:
    lib.init_library()
    web_server.routes["/article.md"] = (200, "text/html", b"<html>not markdown</html>")
    web_server.routes["/article"] = (200, "text/html", illustrated_html())
    web_server.routes["/picture.png"] = (200, "image/png", png_bytes())
    web_server.routes["/pixel.png"] = (200, "image/png", png_bytes(1, 1))
    result = await lib.save_source(web_server.url + "/article")
    saved = lib.get_item(result.item_id)
    assert result.transport == "html"
    assert result.title == "Practical optics"
    assert saved.frontmatter.author == "Fixture Author"
    assert saved.frontmatter.published is not None
    assert saved.frontmatter.published.startswith("2026-12-01")
    assert "| Lens" in saved.content
    assert "Wide" in saved.content
    assert "```\ndef example():\n    return 42\n```" in saved.content
    assert f"]({web_server.url}/reference)" in saved.content
    assert "](assets/" in saved.content
    assert "pixel.png" not in saved.content
    assert result.assets_saved == 1
    assert result.assets_failed == 1
    failed = next(asset for asset in saved.assets if asset.status == "failed")
    assert failed.original_url == web_server.url + "/missing.png"
    assert failed.error
    assert failed.original_url in saved.content
    assert len(list((hermetic / f"items/{result.item_id}/assets").iterdir())) == 1


@pytest.mark.parametrize(
    ("body", "status", "path"),
    [
        ("Forbidden", 403, "/article.html"),
        ("Unauthorized", 401, "/article.html"),
        ("Rate limited", 429, "/article.html"),
        ("<h1>Subscribe to continue reading</h1><p>Intro only</p>", 200, "/article.html"),
        ("<article>Members-only story</article>", 200, "/article.html"),
        ("<div class='cf-turnstile'>Challenge</div>", 200, "/article.html"),
        ('<div class="paywall">Stub</div>', 200, "/article.html"),
        ("<form><input type='password'></form>", 200, "/article.html"),
        ("<h1>Please sign in</h1>", 200, "/login"),
    ],
)
async def test_access_walls_never_save_stubs(
    web_server: HttpFixture, hermetic: Path, body: str, status: int, path: str
) -> None:
    lib.init_library()
    web_server.routes[path] = (status, "text/html", body.encode())
    with pytest.raises(KeepError) as failure:
        await lib.save_source(web_server.url + path)
    assert failure.value.code == "access-blocked"
    assert "keep auth" in failure.value.remedy
    assert "browser bridge" in failure.value.remedy
    assert "caller-supplied capture" in failure.value.remedy
    assert list((hermetic / "items").iterdir()) == []


async def test_login_redirect_is_loud(web_server: HttpFixture, hermetic: Path) -> None:
    lib.init_library()
    web_server.routes["/article.html"] = (302, "text/html", (web_server.url + "/login").encode())
    web_server.routes["/login"] = (200, "text/html", b"<h1>Sign in</h1>")
    with pytest.raises(KeepError, match="sign-in"):
        await lib.save_source(web_server.url + "/article.html")
    assert list((hermetic / "items").iterdir()) == []


async def test_duplicate_does_not_refetch_and_refresh_unchanged(web_server: HttpFixture, hermetic: Path) -> None:
    lib.init_library()
    web_server.routes["/article.md"] = (200, "text/plain", b"# Native\n\nOriginal source")
    first = await lib.save_source(web_server.url + "/article?utm_source=fixture")
    original = (hermetic / first.markdown_path).read_bytes()
    requests_before = len(web_server.requests)
    duplicate = await lib.save_source(web_server.url + "/article")
    assert duplicate.status == "already_saved"
    assert len(web_server.requests) == requests_before
    unchanged = await lib.save_source(web_server.url + "/article", refresh=True)
    assert unchanged.status == "unchanged"
    assert (hermetic / first.markdown_path).read_bytes() == original
    web_server.routes["/article.md"] = (200, "text/plain", b"# Native\n\nUpdated source")
    changed = await lib.save_source(web_server.url + "/article", refresh=True)
    assert changed.status == "refreshed"
    assert changed.prior_snapshot is not None
    assert (hermetic / changed.prior_snapshot).read_bytes() == original


@pytest.mark.parametrize("kind", ["html", "md", "txt"])
async def test_local_captures_normalize(kind: str, tmp_path: Path) -> None:
    lib.init_library()
    path = tmp_path / f"capture.{kind}"
    path.write_text(
        "<article><h1>Local source</h1><p>" + "Optics reference. " * 20 + "</p></article>"
        if kind == "html"
        else "# Local source\n\nOptics reference."
    )
    result = await lib.save_source(
        from_file=path, source="https://example.test/source", title="Override", author="Fixture Author"
    )
    assert result.title == "Override"
    assert result.transport == "capture"
    assert lib.get_item(result.item_id).frontmatter.author == "Fixture Author"
    assert "Optics reference" in lib.get_item(result.item_id).content


async def test_mhtml_extracts_embedded_image_without_http(tmp_path: Path, hermetic: Path) -> None:
    lib.init_library()
    message = EmailMessage()
    message.make_related()
    html = EmailMessage()
    html.set_content(
        "<html><head><title>Embedded source</title></head><body><article><h1>Embedded source</h1><p>"
        + "Reference content with diagram. " * 12
        + '</p><img src="https://example.invalid/embedded.png"></article></body></html>',
        subtype="html",
    )
    html["Content-Location"] = "https://example.invalid/post"
    image = EmailMessage()
    image.set_content(png_bytes(), maintype="image", subtype="png")
    image["Content-Location"] = "https://example.invalid/embedded.png"
    message.attach(html)
    message.attach(image)
    path = tmp_path / "capture.mhtml"
    path.write_bytes(message.as_bytes())
    result = await lib.save_source(from_file=path, source="https://example.invalid/post")
    saved = lib.get_item(result.item_id)
    assert result.assets_saved == 1
    assert result.assets_failed == 0
    assert "](assets/" in saved.content
    assert (hermetic / f"items/{result.item_id}" / saved.assets[0].local_path).read_bytes() == png_bytes()


def pdf_bytes() -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    )
                }
            )
        }
    )
    content = StreamObject()
    content.set_data(b"BT /F1 12 Tf 72 720 Td (A valid PDF optics reference.) Tj ET")
    page[NameObject("/Contents")] = content
    writer.add_metadata({"/Title": "PDF reference"})
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


async def test_valid_pdf_capture(tmp_path: Path) -> None:
    lib.init_library()
    path = tmp_path / "reference.pdf"
    path.write_bytes(pdf_bytes())
    result = await lib.save_source(path)
    assert result.source_type == "pdf"
    assert result.title == "PDF reference"
    assert "A valid PDF optics reference." in lib.get_item(result.item_id).content


@pytest.mark.parametrize(("kind", "data"), [("pdf", b"invalid"), ("mhtml", b"no mime"), ("md", b"")])
async def test_invalid_capture_fails_without_item(kind: str, data: bytes, hermetic: Path) -> None:
    lib.init_library()
    with pytest.raises(KeepError):
        await lib.save_source(capture=data, format=kind)
    assert list((hermetic / "items").iterdir()) == []


async def test_raw_capture_and_title_recovery() -> None:
    content = await ingest_capture(
        "<html><title>Recovered title</title><body><article><p>"
        + "Reference text. " * 20
        + "</p></article></body></html>",
        source="https://example.test/recovered",
        format="html",
    )
    assert content.title == "Recovered title"
    assert detect_access_wall("<article>Complete reference</article>", 200, "https://example.test/post") is None


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (
            b'<rss version="2.0"><channel><title>Feed</title><item><title>RSS source</title><link>https://example.test/post</link><author>Fixture Author</author><pubDate>Mon, 01 Dec 2025 00:00:00 GMT</pubDate><description>Body</description></item></channel></rss>',
            "RSS source",
        ),
        (
            b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Feed</title><entry><title>Atom source</title><link href="https://example.test/post"/><author><name>Fixture Author</name></author><updated>2026-12-01T00:00:00Z</updated><content type="html">Body</content></entry></feed>',
            "Atom source",
        ),
        (
            json.dumps(
                {
                    "version": "https://jsonfeed.org/version/1.1",
                    "items": [
                        {
                            "url": "https://example.test/post",
                            "title": "JSON source",
                            "authors": [{"name": "Fixture Author"}],
                            "date_published": "2026-12-01",
                            "content_html": "<p>Body</p>",
                        }
                    ],
                }
            ).encode(),
            "JSON source",
        ),
    ],
)
def test_structured_feeds(data: bytes, expected: str) -> None:
    entries = parse_feed(data)
    assert len(entries) == 1
    assert entries[0].title == expected
    assert entries[0].url == "https://example.test/post"
    assert entries[0].author == "Fixture Author"
    assert entries[0].published
    assert entries[0].content_html


async def test_private_feed_url_is_supported(web_server: HttpFixture) -> None:
    web_server.routes["/private"] = (
        200,
        "application/feed+json",
        json.dumps({"items": [{"url": "https://example.test/post", "title": "Member source"}]}).encode(),
    )
    entries = await fetch_feed(web_server.url + "/private?token=fixture")
    assert entries[0].title == "Member source"
    assert "/private?token=fixture" in web_server.requests


async def test_native_media_hook_routes_to_media_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    def acquire(url: str, **kwargs: object) -> youtube.MediaContent:
        return youtube.MediaContent(
            "## Transcript\n\nFixture transcript.", "Fixture video", url, "yt-dlp", source_type="video"
        )

    monkeypatch.setattr(youtube, "acquire_media", acquire)
    lib.init_library()
    saved = await lib.save_source("https://youtube.com/watch?v=fixture")
    assert saved.transport == "yt-dlp"
    assert saved.source_type == "video"


async def test_raw_captures_without_url_have_distinct_content_identity() -> None:
    lib.init_library()
    first = await lib.save_source(capture="# First\n\nFirst reference")
    second = await lib.save_source(capture=b"# Second\n\nSecond reference")
    duplicate = await lib.save_source(capture="# First\n\nFirst reference")
    assert second.status == "saved"
    assert second.item_id != first.item_id
    assert duplicate.status == "already_saved"
    assert lib.list_items().total == 2


@pytest.mark.parametrize("kind", ["html", "md"])
@pytest.mark.parametrize("with_source", [False, True])
async def test_local_capture_images_stay_offline(kind: str, with_source: bool, tmp_path: Path) -> None:
    lib.init_library()
    (tmp_path / "figure.png").write_bytes(png_bytes())
    path = tmp_path / f"offline.{kind}"
    path.write_text(
        "<article><h1>Offline</h1><p>" + "Optics reference. " * 20 + '</p><img src="figure.png"></article>'
        if kind == "html"
        else "# Offline\n\n![Figure](figure.png)"
    )
    result = await lib.save_source(path, source="https://example.test/offline" if with_source else None)
    assert result.assets_saved == 1
    assert result.assets_failed == 0
    assert "](assets/" in lib.get_item(result.item_id).content


async def test_url_target_can_be_paired_with_file(tmp_path: Path) -> None:
    lib.init_library()
    path = tmp_path / "note.md"
    path.write_text("# Supplied capture\n\nOptics reference")
    result = await lib.save_source("https://example.test/capture", from_file=path)
    assert result.source == "https://example.test/capture"


async def test_markdown_code_examples_do_not_trigger_image_downloads(web_server: HttpFixture) -> None:
    lib.init_library()
    result = await lib.save_source(
        capture=f"# Code example\n\n```markdown\n![Example]({web_server.url}/example.png)\n```",
        source=web_server.url + "/source",
    )
    assert result.assets_saved == result.assets_failed == 0
    assert web_server.requests == []
    assert "![Example]" in lib.get_item(result.item_id).content


async def test_html_returned_as_plain_text_is_not_a_markdown_twin(web_server: HttpFixture) -> None:
    lib.init_library()
    web_server.routes["/article.md"] = (200, "text/plain", b"<article>Wrong channel</article>")
    web_server.routes["/article"] = (
        200,
        "text/html",
        b"<article><h1>Correct channel</h1><p>" + b"Optics reference. " * 20 + b"</p></article>",
    )
    result = await lib.save_source(web_server.url + "/article")
    assert result.transport == "html"
    assert result.title == "Correct channel"


async def test_unavailable_md_representation_falls_back_to_public_html(web_server: HttpFixture) -> None:
    lib.init_library()
    web_server.routes["/article.md"] = (403, "text/plain", b"No markdown representation")
    web_server.routes["/article"] = (
        200,
        "text/html",
        b"<article><h1>Public source</h1><p>" + b"Optics reference. " * 20 + b"</p></article>",
    )
    result = await lib.save_source(web_server.url + "/article")
    assert result.transport == "html"


@pytest.mark.parametrize("reference", ["figure.png", "cid:figure"])
async def test_mhtml_image_order_and_cid_aliases(reference: str) -> None:
    lib.init_library()
    message = EmailMessage()
    message.make_related()
    image = EmailMessage()
    image.set_content(png_bytes(), maintype="image", subtype="png")
    image["Content-Location"] = "figure.png"
    image["Content-ID"] = "<figure>"
    html = EmailMessage()
    html.set_content(
        "<html><body><article><h1>Member capture</h1><p>"
        + "Full optics reference. " * 20
        + f'</p><img src="{reference}"></article></body></html>',
        subtype="html",
    )
    html["Content-Location"] = "https://example.invalid/post"
    message.attach(image)
    message.attach(html)
    result = await lib.save_source(capture=message.as_bytes(), format="mhtml")
    assert result.source == "https://example.invalid/post"
    assert result.assets_saved == 1
    assert result.assets_failed == 0
    assert "](assets/" in lib.get_item(result.item_id).content


async def test_html_figure_images_are_preserved_and_localized(web_server: HttpFixture) -> None:
    lib.init_library()
    web_server.routes["/images/diagram.png"] = (200, "image/png", png_bytes())
    web_server.routes["/images/tracker.png"] = (200, "image/png", png_bytes(1, 1))
    web_server.routes["/articles/lighting"] = (
        200,
        "text/html",
        (
            b"<html><head><title>Figure Lighting</title></head><body><article>"
            b"<h1>Figure Lighting</h1>"
            b"<p>A soft key light paired with a bounce card keeps shadows gentle and readable.</p>"
            b'<figure><img src="/images/diagram.png" alt="Lighting diagram">'
            b"<figcaption>Key light at 45 degrees.</figcaption></figure>"
            b'<img src="/images/tracker.png" width="1" height="1" alt="">'
            b"</article></body></html>"
        ),
    )
    result = await lib.save_source(web_server.url + "/articles/lighting")
    saved = lib.get_item(result.item_id)
    assert result.assets_saved == 1
    assert result.assets_failed == 0
    assert "![Lighting diagram](assets/" in saved.content
    assert "tracker.png" not in saved.content
