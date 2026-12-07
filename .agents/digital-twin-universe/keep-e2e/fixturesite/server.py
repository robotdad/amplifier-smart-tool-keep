"""Local HTTP fixture site for Keep DTU end-to-end validation."""

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from urllib.parse import urlparse

# Minimal valid 4x4 bright-orange PNG image and 1x1 transparent tracking pixel.
PNG_4X4 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAAEklEQVR4nGP8z8AARMAgGAW4AAArBAEDa4l7eAAAAABJRU5ErkJggg=="
)
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)

STATE = {"lighting_version": 1}


def lighting_html(version: int) -> str:
    extra = (
        "<p>Revision two adds a warm rim light behind the subject for clean silhouette separation.</p>"
        if version > 1
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Studio Bounce Lighting Basics</title>
  <meta name="author" content="Elena Vance">
  <meta property="article:published_time" content="2026-11-15">
</head>
<body>
  <article>
    <h1>Studio Bounce Lighting Basics</h1>
    <p>A soft key light paired with a white foam-core bounce card lifts deep shadows without flattening texture.</p>
    <figure>
      <img src="/images/lighting-diagram.png" alt="Key light and bounce card setup">
      <figcaption>Key light at 45 degrees with bounce fill.</figcaption>
    </figure>
    <p>Move the bounce card closer to the subject to raise fill intensity, or angle it back for dramatic contrast.</p>
    {extra}
    <img src="/images/tracker.png" width="1" height="1" alt="">
  </article>
</body>
</html>
"""


class FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _send(self, code: int, content_type: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/admin/bump-lighting":
            STATE["lighting_version"] += 1
            self._send(200, "application/json", json.dumps(STATE).encode("utf-8"))
            return
        self._send(404, "text/plain", b"not found")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            self._send(200, "text/plain", b"ok\n")
            return
        if path == "/guide/intro.md":
            md = (
                "# Portable Knowledge Workflow\n\n"
                "Store captures as plain Obsidian Markdown files so every machine can sync and search locally.\n\n"
                "![Diagram](/images/lighting-diagram.png)\n"
            )
            self._send(200, "text/markdown; charset=utf-8", md.encode("utf-8"))
            return
        if path == "/guide/intro":
            html = (
                "<html><head><title>Portable Knowledge Workflow</title></head><body><p>HTML fallback.</p></body></html>"
            )
            self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        if path == "/articles/studio-lighting":
            self._send(200, "text/html; charset=utf-8", lighting_html(STATE["lighting_version"]).encode("utf-8"))
            return
        if path == "/articles/color-grading":
            html = """<!doctype html>
<html><head><title>Filmic Color Grading Notes</title><meta name="author" content="Devon Park"></head>
<body><article><h1>Filmic Color Grading Notes</h1>
<p>Split-toning cool shadows against warm skin highlights keeps digital stills grounded and cohesive.</p>
</article></body></html>"""
            self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        if path == "/members/exclusive":
            paywall = """<!doctype html>
<html><head><title>Members Only Deep Dive</title></head>
<body><main><h1>Members Only Deep Dive</h1>
<p>This is a members-only story. Subscribe to continue reading and sign in to access the full article.</p>
</main></body></html>"""
            self._send(200, "text/html; charset=utf-8", paywall.encode("utf-8"))
            return
        if path == "/feed.xml":
            rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Visual Craft Journal</title>
  <link>http://fixturesite:8080/</link>
  <description>Fixture publication feed</description>
  <item>
    <title>Studio Bounce Lighting Basics</title>
    <link>http://fixturesite:8080/articles/studio-lighting</link>
    <pubDate>Sun, 15 Nov 2026 10:00:00 GMT</pubDate>
  </item>
  <item>
    <title>Filmic Color Grading Notes</title>
    <link>http://fixturesite:8080/articles/color-grading</link>
    <pubDate>Tue, 17 Nov 2026 10:00:00 GMT</pubDate>
  </item>
</channel></rss>"""
            self._send(200, "application/rss+xml; charset=utf-8", rss.encode("utf-8"))
            return
        if path == "/images/lighting-diagram.png":
            self._send(200, "image/png", PNG_4X4)
            return
        if path == "/images/tracker.png":
            self._send(200, "image/png", PNG_1X1)
            return
        self._send(404, "text/plain", b"not found")


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), FixtureHandler).serve_forever()
