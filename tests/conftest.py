"""Hermetic fixtures for Phase 1 integration tests."""

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from typing import NamedTuple

from PIL import Image
import pytest


@pytest.fixture
def hermetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for variable, directory in (
        ("KEEP_CONFIG_DIR", "config"),
        ("KEEP_CACHE_DIR", "cache"),
        ("KEEP_STATE_DIR", "state"),
        ("KEEP_LIBRARY", "library"),
    ):
        monkeypatch.setenv(variable, str(tmp_path / directory))
    for variable in (
        "KEEP_STORAGE_USERNAME",
        "KEEP_STORAGE_PASSWORD",
        "KEEP_STORAGE_DOMAIN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "YOUTUBE_API_KEY",
        "KEEP_YOUTUBE_COOKIES_FILE",
        "AMPLIFIER_BROWSER_BRIDGE_HUB_URL",
        "AMPLIFIER_BROWSER_BRIDGE_TOKEN",
        "KEEP_BROWSER_CDP_URL",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    return tmp_path / "library"


def png_bytes(width: int = 8, height: int = 6) -> bytes:
    stream = BytesIO()
    Image.new("RGB", (width, height), "blue").save(stream, format="PNG")
    return stream.getvalue()


class HttpFixture(NamedTuple):
    url: str
    routes: dict[str, tuple[int, str, bytes]]
    requests: list[str]


@pytest.fixture
def web_server() -> Iterator[HttpFixture]:
    routes: dict[str, tuple[int, str, bytes]] = {}
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            path = self.path.split("?")[0]
            status, content_type, body = routes.get(path, (404, "text/plain", b"not found"))
            self.send_response(status)
            if status == 302:
                self.send_header("Location", body.decode())
                body = b""
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield HttpFixture(f"http://127.0.0.1:{server.server_port}", routes, requests)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
