"""Hermetic media integration: real video, real frames and mocked service metadata."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from email.message import Message
from email.utils import format_datetime
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
from typing import Any
from urllib.error import HTTPError

from conftest import HttpFixture, png_bytes
import httpx
from PIL import Image
import pytest
from typer.testing import CliRunner
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError, ExtractorError

from keep import lib
from keep.cli import app
from keep.index.cache import IndexCache
from keep.media import youtube
from keep.media.cookies import import_youtube_cookies
from keep.schemas import ImageFormat, KeepError
from keep.storage.backend import LocalStorageBackend, open_backend
from keep.storage.library import LibraryStore

pytestmark = pytest.mark.usefixtures("hermetic")
URL = "https://www.youtube.com/watch?v=fixture123"
VTT = """WEBVTT
Kind: captions
Language: en

NOTE ignored
Not transcript.

STYLE
::cue { color: red; }

REGION
id:ignored

one
00:00:00.000 --> 00:00:02.000 align:start
<c>Red &amp; warm.</c>

two
00:00:02.000 --> 00:00:04.000
Red &amp; warm.
<00:00:02.100><b>Green setup.</b>

three
00:00:04.000 --> 00:00:06.000
Green setup.
Blue finish.
"""


@pytest.fixture
def tiny_video(tmp_path: Path) -> Path:
    """Produce actual red/green/blue frames plus audio for download/conversion tests."""
    path = tmp_path / "colors.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x48:r=10:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=64x48:r=10:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=64x48:r=10:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=6",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "3:a",
            "-c:v",
            "mpeg4",
            "-q:v",
            "2",
            "-c:a",
            "aac",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture
def video_info(tiny_video: Path, web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    web_server.routes["/source.vtt"] = (200, "text/vtt", VTT.encode())
    web_server.routes["/auto.vtt"] = (200, "text/vtt", b"WEBVTT\n\n00:00.000 --> 00:01.000\nAuto only.\n")
    web_server.routes["/thumbnail.png"] = (200, "image/png", png_bytes(64, 48))
    info: dict[str, Any] = {
        "id": "fixture123",
        "title": "Color tutorial",
        "uploader": "Fixture Studio",
        "channel": "Fixture Channel",
        "channel_id": "UCfixture",
        "upload_date": "20261201",
        "duration": 6.0,
        "description": "A color workflow.",
        "url": str(tiny_video),
        "thumbnail": web_server.url + "/thumbnail.png",
        "thumbnails": [
            {"url": web_server.url + "/bad.png", "width": 8, "height": 6},
            {"url": web_server.url + "/thumbnail.png", "width": 64, "height": 48},
        ],
        "subtitles": {"en": [{"ext": "vtt", "url": web_server.url + "/source.vtt"}]},
        "automatic_captions": {"en": [{"ext": "vtt", "url": web_server.url + "/auto.vtt"}]},
        "chapters": [
            {"title": "Red", "start_time": 0.0, "end_time": 2.0},
            {"title": "Green", "start_time": 2.0, "end_time": 4.0},
            {"title": "Blue", "start_time": 4.0, "end_time": 6.0},
        ],
    }

    def extract(downloader: YoutubeDL, url: str, download: bool = True) -> dict[str, Any]:
        if download:
            output = Path(downloader.params["outtmpl"]["default"])
            is_audio = downloader.params.get("format") == "bestaudio/best"
            path = Path(str(output).replace("%(ext)s", "mp3" if is_audio else "mp4"))
            if is_audio:
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(tiny_video), "-vn", str(path)], check=True)
            else:
                path.write_bytes(tiny_video.read_bytes())
        return deepcopy(info)

    monkeypatch.setattr(YoutubeDL, "extract_info", extract)
    lib.init_library()
    return info


def assert_color(data: bytes, component: int, image_format: str) -> None:
    with Image.open(BytesIO(data)) as image:
        assert image.format == ("JPEG" if image_format == "jpg" else "PNG")
        assert image.size == (64, 48)
        pixel = image.convert("RGB").getpixel((32, 24))
    assert isinstance(pixel, tuple)
    assert pixel[component] > 100
    assert all(value < 30 for index, value in enumerate(pixel) if index != component)


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://youtu.be/fixture123",
        "https://music.youtube.com/watch?v=x",
        "https://m.youtube.com/watch?v=x",
        "https://www.youtube.com/shorts/x",
    ],
)
def test_youtube_url_detection(url: str) -> None:
    assert youtube.is_youtube_url(url)
    assert youtube.is_media_url(url)


@pytest.mark.parametrize("url", ["https://youtube.com.invalid/x", "https://notyoutube.com", "https://example.test"])
def test_not_youtube_url(url: str) -> None:
    assert not youtube.is_youtube_url(url)


@pytest.mark.parametrize(
    ("value", "expected"), [("01:02:03.5", 3723.5), ("02:03", 123), ("3.5", 3.5), (4, 4), (1.2, 1.2)]
)
def test_timestamps(value: str | float, expected: float) -> None:
    assert youtube.parse_timestamp(value) == expected
    assert youtube.format_timestamp(expected) == (
        "01:02:03" if expected > 3600 else "02:03" if expected == 123 else f"00:{int(expected):02d}"
    )


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "1:99", "1:2:3:4", "bad"])
def test_bad_timestamps_are_loud(value: str) -> None:
    with pytest.raises(KeepError) as failure:
        youtube.parse_timestamp(value)
    assert failure.value.code == "timestamp-invalid"


def test_vtt_preserves_cues_clean_text_and_phrase_context() -> None:
    cues = youtube.parse_vtt_cues(VTT)
    assert [(cue.start_seconds, cue.end_seconds, cue.text) for cue in cues] == [
        (0, 2, "Red & warm."),
        (2, 4, "Green setup."),
        (4, 6, "Blue finish."),
    ]
    assert youtube.vtt_to_clean_text(VTT) == "Red & warm. Green setup. Blue finish."
    assert youtube.search_vtt_cues(VTT, "GREEN SETUP") == [(2.0, "Red & warm.\nGreen setup.\nBlue finish.")]
    assert youtube.search_vtt_cues(VTT, "setup green", context_lines=0) == [(2.0, "Green setup.")]
    assert youtube.search_vtt_cues(VTT, "absent") == []
    assert youtube.search_vtt_cues(VTT, "warm green")[0][0] == 0


@pytest.mark.parametrize("image_format", ["jpg", "png"])
def test_real_frame_extraction(tiny_video: Path, image_format: ImageFormat) -> None:
    for timestamp, component in [(0, 0), (2, 1), (4, 2)]:
        assert_color(youtube.extract_frame_ffmpeg(tiny_video, timestamp, image_format), component, image_format)


@pytest.mark.parametrize("image_format", ["jpg", "png"])
async def test_caption_first_save_all_chapters_and_metadata(
    hermetic: Path,
    video_info: dict,
    web_server: HttpFixture,
    image_format: ImageFormat,
) -> None:
    saved = await lib.save_source(URL, image_format=image_format)
    item_dir = hermetic / "items" / saved.item_id
    front, metadata, body = LibraryStore(open_backend()).read_item(saved.item_id)
    assert front.author == "Fixture Studio"
    assert front.published == "2026-12-01"
    assert front.model_extra == {"uploader": "Fixture Studio", "upload_date": "2026-12-01"}
    assert front.video_id == "fixture123"
    assert front.channel_id == "UCfixture"
    assert front.duration_seconds == 6
    assert front.transcript_source == "manual"
    assert (item_dir / "source.vtt").read_text() == VTT
    assert metadata.extra["description"] == "A color workflow."
    assert metadata.extra["title"] == "Color tutorial"
    assert front.chapters_count == 3
    assert body.startswith(f"![Title Card](assets/title-card.{image_format})")
    assert "Red & warm. Green setup. Blue finish." in body
    assert "/auto.vtt" not in web_server.requests
    assert "/bad.png" not in web_server.requests
    assert not list(item_dir.rglob("*.mp4"))
    assert saved.media_file is None
    frames = [asset for asset in metadata.assets if asset.role == "chapter_keyframe"]
    assert len(frames) == 3
    assert [asset.timestamp_seconds for asset in frames] == [0, 2, 4]
    for index, asset in enumerate(frames):
        assert asset.extraction_method == "stream_seek"
        assert f"&t={index * 2}s" in body
        assert asset.local_path in body
        assert_color((item_dir / asset.local_path).read_bytes(), index, image_format)
    assert lib.search_library("Green").total == 1


async def test_no_captions_auto_preference_and_all_chapters_no_cap(video_info: dict) -> None:
    video_info["subtitles"] = {}
    saved = await lib.save_source(URL, include_chapters=False)
    assert lib.get_item(saved.item_id).frontmatter.transcript_source == "auto"
    video_info["automatic_captions"] = {}
    video_info["chapters"] = []
    saved = await lib.save_source(URL, refresh=True)
    assert lib.get_item(saved.item_id).frontmatter.transcript_source == "none"
    assert any("--keep-audio" in warning and "--keep-video" in warning for warning in saved.warnings)
    assert saved.media_file is None


async def test_manual_caption_language_priority(video_info: dict) -> None:
    video_info["subtitles"] = {"fr": video_info["subtitles"]["en"]}
    saved = await lib.save_source(URL, languages=["en", "fr"], include_chapters=False)
    assert lib.get_item(saved.item_id).frontmatter.transcript_source == "manual"


@pytest.mark.parametrize("retroactive", [False, True])
def test_keep_video_cli_and_offline_frames_preserve_user_state(
    hermetic: Path,
    video_info: dict,
    monkeypatch: pytest.MonkeyPatch,
    retroactive: bool,
) -> None:
    runner = CliRunner()
    args = ["save", URL, "--json"] + ([] if retroactive else ["--keep-video"])
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    saved = json.loads(result.stdout)
    store = LibraryStore(open_backend())
    front, metadata, body = store.read_item(saved["item_id"])
    front.tags, front.summary, front.related = ["optics"], "User summary", ["[[other]]"]
    metadata.enrichment_history = [{"preserved": True}]
    store.write_item_update(front, metadata, body + "\n## Notes\n\nUser note.\n")
    moment = lib.extract_frames(front.id, at=2.0)
    original = (hermetic / "items" / front.id / moment.frames[0].local_path).read_bytes()
    if retroactive:
        result = runner.invoke(app, ["save", front.id, "--keep-video", "--json"])
        assert result.exit_code == 0, result.output
    front, metadata, body = store.read_item(front.id)
    assert front.tags == ["optics"]
    assert front.summary == "User summary"
    assert front.related == ["[[other]]"]
    assert metadata.enrichment_history == [{"preserved": True}]
    assert "User note." in body
    assert "## Saved Moments" in body
    assert front.media_file == "assets/media/source.mp4"
    assert (hermetic / "items" / front.id / front.media_file).is_file()
    assert (hermetic / "items" / front.id / moment.frames[0].local_path).read_bytes() == original
    assert any(asset.role == "video" for asset in metadata.assets)
    if not retroactive:
        assert all(
            asset.extraction_method == "local_media" for asset in metadata.assets if asset.role == "chapter_keyframe"
        )

    def no_network(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("Offline frames must not use the network or yt-dlp.")

    monkeypatch.setattr(YoutubeDL, "extract_info", no_network)
    monkeypatch.setattr(YoutubeDL, "urlopen", no_network)
    offline = runner.invoke(app, ["frames", front.id, "--at", "00:04", "--format", "png", "--json"])
    assert offline.exit_code == 0, offline.output
    frame = json.loads(offline.stdout)["frames"][0]
    assert frame["extraction_method"] == "local_media"
    assert_color((hermetic / "items" / front.id / frame["local_path"]).read_bytes(), 2, "png")


async def test_retroactive_url_audio_and_video_preserve_history(video_info: dict) -> None:
    initial = await lib.save_source(URL)
    video_info["description"] = "New description."
    refreshed = await lib.save_source(URL, refresh=True)
    assert refreshed.status == "refreshed"
    store = LibraryStore(open_backend())
    old_history = store.read_item(initial.item_id)[1].history
    audio = await lib.save_source("https://youtu.be/fixture123?t=2", keep_audio=True)
    assert audio.media_file
    assert audio.media_file.endswith(".mp3")
    video = await lib.save_source(URL, keep_video=True)
    assert video.media_file
    assert video.media_file.endswith(".mp4")
    assert store.read_item(initial.item_id)[1].history == old_history
    assert {asset.role for asset in store.read_item(initial.item_id)[1].assets} >= {"audio", "video"}


@pytest.mark.parametrize("image_format", ["jpg", "png"])
@pytest.mark.parametrize(
    "selector", [["--at", "00:02"], ["--range", "00:00-00:04", "--every", "2s"], ["--matching", "green setup"]]
)
def test_frames_cli_selectors_and_real_pixels(
    hermetic: Path,
    video_info: dict,
    image_format: ImageFormat,
    selector: list[str],
) -> None:
    runner = CliRunner()
    saved = json.loads(runner.invoke(app, ["save", URL, "--json"]).stdout)
    result = runner.invoke(app, ["frames", saved["item_id"], *selector, "--format", image_format, "--json"])
    assert result.exit_code == 0, result.output
    frames = json.loads(result.stdout)["frames"]
    assert len(frames) == (3 if "--range" in selector else 1)
    for frame in frames:
        component = int(frame["timestamp_seconds"] / 2)
        assert_color(
            (hermetic / "items" / saved["item_id"] / frame["local_path"]).read_bytes(), component, image_format
        )
    assert lib.get_item(saved["item_id"]).content.count("## Saved Moments") == 1


async def test_frames_reuse_force_missing_ffmpeg_and_empty_match(
    video_info: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = await lib.save_source(URL)
    first = lib.extract_frames(saved.item_id, at=2.0).frames[0]
    assert not first.reused
    assert lib.extract_frames(saved.item_id, at=2.9).frames[0].reused
    forced = lib.extract_frames(saved.item_id, at=2.0, force=True).frames[0]
    assert not forced.reused
    assert lib.extract_frames(saved.item_id, matching="not present").frames == []
    monkeypatch.setattr(youtube.shutil, "which", lambda name: None)
    assert lib.extract_frames(saved.item_id, at=2.0).frames[0].reused
    with pytest.raises(KeepError) as failure:
        lib.extract_frames(saved.item_id, at=4.0)
    assert failure.value.code == "missing-ffmpeg"


async def test_storyboard_fallback_and_no_chapter_cap(
    video_info: dict, web_server: HttpFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheet = BytesIO()
    with Image.new("RGB", (192, 48)) as image:
        for index, color in enumerate(["red", "green", "blue"]):
            image.paste(color, (index * 64, 0, index * 64 + 64, 48))
        image.save(sheet, format="PNG")
    web_server.routes["/storyboard.png"] = (200, "image/png", sheet.getvalue())
    video_info["formats"] = [
        {
            "protocol": "mhtml",
            "rows": 1,
            "columns": 3,
            "fragments": [{"url": web_server.url + "/storyboard.png", "duration": 6}],
        }
    ]
    video_info["chapters"] = [{"title": f"Chapter {index}", "start_time": float(index % 6)} for index in range(31)]
    monkeypatch.setattr(youtube.shutil, "which", lambda name: None)
    saved = await lib.save_source(URL, image_format="png")
    item = lib.get_item(saved.item_id)
    assets = [asset for asset in item.assets if asset.role == "chapter_keyframe"]
    assert len(assets) == 31
    assert all(asset.extraction_method == "storyboard" and asset.width == 64 for asset in assets)
    assert not saved.warnings


async def test_frame_update_rolls_back_on_write_failure(
    video_info: dict,
    hermetic: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = await lib.save_source(URL)
    before = LibraryStore(open_backend()).read_item(saved.item_id)
    original_write = LocalStorageBackend.write_bytes_atomic
    failed = False

    def write(backend: LocalStorageBackend, path: str, data: bytes) -> None:
        nonlocal failed
        if path.endswith(".md") and not failed:
            failed = True
            raise KeepError("fixture-write-failed", "Fixture update failed.", "Retry.")
        original_write(backend, path, data)

    monkeypatch.setattr(LocalStorageBackend, "write_bytes_atomic", write)
    with pytest.raises(KeepError) as failure:
        lib.extract_frames(saved.item_id, matching="green setup")
    assert failure.value.code == "fixture-write-failed"
    assert LibraryStore(open_backend()).read_item(saved.item_id) == before
    assert not list((hermetic / "items" / saved.item_id).glob("assets/moments/*"))
    assert lib.get_item(saved.item_id).content == before[2]


@pytest.mark.parametrize("audio_only", [False, True])
def test_real_ytdlp_download_from_local_http(
    tiny_video: Path,
    web_server: HttpFixture,
    tmp_path: Path,
    audio_only: bool,
) -> None:
    web_server.routes["/video.mp4"] = (200, "video/mp4", tiny_video.read_bytes())
    path, content_type = youtube.download_media_file(web_server.url + "/video.mp4", audio_only, tmp_path / "download")
    assert path.suffix == (".mp3" if audio_only else ".mp4")
    assert path.stat().st_size > 0
    assert content_type == ("audio/mpeg" if audio_only else "video/mp4")


def mock_ytdlp_search(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def extract(downloader: YoutubeDL, url: str, download: bool = True) -> dict:
        assert not download
        calls.append(url)
        return {"entries": [{"id": "result123", "title": "Result", "uploader": "Fixture Channel", "duration": 12}]}

    monkeypatch.setattr(YoutubeDL, "extract_info", extract)
    return calls


def test_youtube_search_zero_config_cli_and_forced_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = mock_ytdlp_search(monkeypatch)
    result = CliRunner().invoke(app, ["yt-search", "color workflow", "--max-results", "3", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["backend"] == "ytdlp"
    assert calls == ["ytsearch3:color workflow"]
    with pytest.raises(KeepError) as failure:
        lib.youtube_search("color", force_backend="api")
    assert failure.value.code == "youtube-api-key-required"


def test_youtube_api_rich_filters_handle_and_pagination(monkeypatch: pytest.MonkeyPatch) -> None:
    original_client = httpx.Client
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/channels"):
            assert request.url.params["forHandle"] == "@fixture"
            return httpx.Response(200, json={"items": [{"id": "UCfixture"}]})
        page = request.url.params["pageToken"]
        assert dict(request.url.params) == {
            "key": "fixture",
            "part": "snippet",
            "q": "colors",
            "type": "video",
            "order": "date",
            "maxResults": "2" if page == "start" else "1",
            "videoDuration": "short",
            "publishedAfter": "2026-01-01T00:00:00Z",
            "publishedBefore": "2026-12-01T00:00:00Z",
            "channelId": "UCfixture",
            "regionCode": "US",
            "videoDefinition": "high",
            "videoCaption": "closedCaption",
            "pageToken": page,
        }
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": {"videoId": "result123"},
                        "snippet": {
                            "title": "Color &amp; light",
                            "channelTitle": "Fixture",
                            "channelId": "UCfixture",
                            "publishedAt": "2026-01-01T00:00:00Z",
                        },
                    }
                ],
                "nextPageToken": "next" if page == "start" else "last",
            },
        )

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(handler)))
    result = lib.youtube_search(
        "colors",
        max_results=2,
        order="date",
        duration="short",
        published_after="2026-01-01T00:00:00Z",
        published_before="2026-12-01T00:00:00Z",
        channel_id="@fixture",
        region_code="US",
        hd_only=True,
        video_caption="closedCaption",
        page_token="start",
        api_key="fixture",
    )
    assert result.backend == "api"
    assert result.entries[0].title == "Color & light"
    assert result.next_page_token == "last"
    assert len(requests) == 3


@pytest.mark.parametrize("reason", ["quotaExceeded", "dailyLimitExceeded"])
def test_quota_degrades_with_explicit_filter_report(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    mock_ytdlp_search(monkeypatch)
    original_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"errors": [{"reason": reason}]}})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(handler)))
    result = lib.youtube_search("colors", order="date", duration="short", api_key="fixture")
    assert result.backend == "ytdlp_fallback"
    assert result.quota_exhausted
    assert result.degraded_filters == ["order", "duration"]
    assert len(result.entries) == 1


@pytest.mark.parametrize("command", ["frames", "yt-search", "watch"])
@pytest.mark.parametrize("flag", ["-h", "--help", "--version", "-V"])
def test_phase2_help(command: str, flag: str) -> None:
    result = CliRunner().invoke(app, [command, flag])
    assert result.exit_code == 0, result.output
    if flag == "--help":
        assert result.stdout.strip() == lib.skill(command)


def test_rolling_caption_duplicates_and_gaps() -> None:
    vtt = """WEBVTT

00:00.000 --> 00:01.000
Repeated line.
Repeated line.

00:00.500 --> 00:02.000
Repeated line.

00:04.000 --> 00:05.000
Repeated line.
"""
    cues = youtube.parse_vtt_cues(vtt)
    assert [(cue.start_seconds, cue.end_seconds, cue.text) for cue in cues] == [
        (0, 2, "Repeated line."),
        (4, 5, "Repeated line."),
    ]


async def test_initial_audio_and_chapter_offset(video_info: dict) -> None:
    saved = await lib.save_source(URL, keep_audio=True, chapter_offset=-3.0)
    assert saved.media_file == "assets/media/source.mp3"
    item = lib.get_item(saved.item_id)
    assert [asset.timestamp_seconds for asset in item.assets if asset.role == "chapter_keyframe"] == [0, 0, 1]
    assert any(asset.role == "audio" for asset in item.assets)


async def test_chapter_offset_clamps_to_final_frame(video_info: dict, hermetic: Path) -> None:
    saved = await lib.save_source(URL, chapter_offset=100, image_format="png")
    item = lib.get_item(saved.item_id)
    assets = [asset for asset in item.assets if asset.role == "chapter_keyframe"]
    assert len(assets) == 3
    assert not saved.warnings
    assert all(asset.timestamp_seconds == 6 for asset in assets)
    for asset in assets:
        assert_color((hermetic / "items" / saved.item_id / asset.local_path).read_bytes(), 2, "png")


async def test_frame_cache_failure_rolls_back_durable_files(
    video_info: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = await lib.save_source(URL)
    store = LibraryStore(open_backend())
    before = store.read_item(saved.item_id)
    original_sync = IndexCache.sync
    failed = False

    def sync(index: IndexCache, store: LibraryStore, full_rebuild: bool = False):
        nonlocal failed
        result = original_sync(index, store, full_rebuild)
        if not failed:
            failed = True
            raise KeepError("fixture-cache-failed", "Fixture cache failure.", "Retry.")
        return result

    monkeypatch.setattr(IndexCache, "sync", sync)
    with pytest.raises(KeepError) as failure:
        lib.extract_frames(saved.item_id, at=2)
    assert failure.value.code == "fixture-cache-failed"
    assert store.read_item(saved.item_id) == before
    assert lib.get_item(saved.item_id).content == before[2]


@pytest.mark.parametrize(
    "selection",
    [
        {},
        {"time_range": "00:00-00:04"},
        {"time_range": "00:00-00:04", "every_seconds": 0},
        {"time_range": "00:04-00:00", "every_seconds": 1},
        {"at": 100},
        {"every_seconds": 2},
    ],
)
async def test_invalid_frame_selectors_do_not_write(video_info: dict, selection: dict) -> None:
    saved = await lib.save_source(URL, include_chapters=False)
    store = LibraryStore(open_backend())
    before = store.read_item(saved.item_id)
    with pytest.raises(KeepError):
        lib.extract_frames(saved.item_id, **selection)
    assert store.read_item(saved.item_id) == before


def test_channel_flat_listing_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def extract(downloader: YoutubeDL, url: str, download: bool = True) -> dict:
        calls.append(url)
        assert downloader.params["extract_flat"]
        assert not download
        return {"entries": [{"id": "fixture123", "title": "Channel video", "upload_date": "20261201"}]}

    monkeypatch.setattr(YoutubeDL, "extract_info", extract)
    entries = youtube.list_channel_videos("https://www.youtube.com/@fixture")
    assert calls == ["https://www.youtube.com/@fixture/videos"]
    assert entries[0].title == "Channel video"
    assert entries[0].url == URL
    assert entries[0].published


@pytest.mark.parametrize("resource_type", ["channel", "playlist"])
def test_api_nonvideo_resources(monkeypatch: pytest.MonkeyPatch, resource_type: str) -> None:
    original_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["type"] == resource_type
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": {f"{resource_type}Id": "resource123"},
                        "snippet": {"title": "Resource fixture"},
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(handler)))
    result = lib.youtube_search("fixture", resource_type=resource_type, api_key="fixture")
    assert result.backend == "api"
    assert result.entries[0].resource_type == resource_type


def test_api_nonquota_failure_is_not_silently_degraded(monkeypatch: pytest.MonkeyPatch) -> None:
    original_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"errors": [{"reason": "accessNotConfigured"}]}})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(handler)))
    with pytest.raises(KeepError) as failure:
        lib.youtube_search("fixture", force_backend="api", api_key="fixture")
    assert failure.value.code == "youtube-api-failed"


def media_http_error(status: int = 429, retry_after: str | None = "30") -> HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(
        "https://media.example.test/captions?signature=fixture-signed-secret#private",
        status,
        "fixture-cookie-secret",
        headers,
        None,
    )


@pytest.mark.parametrize(("retry_after", "expected_sleeps"), [("30", [10.0, 10.0]), (None, [1.0, 2.0])])
def test_caption_429_bounded_retry_and_secret_safe_details(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    retry_after: str | None,
    expected_sleeps: list[float],
) -> None:
    calls = []
    sleeps: list[float] = []

    def fail(downloader: YoutubeDL, request: Any) -> Any:
        calls.append(request.url)
        raise media_http_error(retry_after=retry_after)

    monkeypatch.setattr(YoutubeDL, "urlopen", fail)
    with pytest.raises(KeepError) as failure:
        youtube.read_resource(
            "https://media.example.test/captions?signature=fixture-signed-secret",
            auth_mode="anonymous",
            sleep_fn=sleeps.append,
        )
    assert len(calls) == 3
    assert sleeps == expected_sleeps
    error = failure.value
    assert error.details == {
        "stage": "captions",
        "http_status": 429,
        "retry_after_seconds": 30.0 if retry_after else None,
        "retryable": True,
        "auth_mode": "anonymous",
    }
    assert "HTTP 429" in str(error)
    assert "--transcript-file" in error.remedy
    assert "incognito" in error.remedy
    assert "without logging out" in error.remedy
    assert "keep auth youtube --import-cookies" in error.remedy
    output = str(error) + repr(error.details) + str(capsys.readouterr())
    assert "fixture-cookie-secret" not in output
    assert "fixture-signed-secret" not in output
    assert "signature=" not in output


def test_resource_429_eventual_success_and_retry_bound_override(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    sleeps: list[float] = []

    def read(downloader: YoutubeDL, request: Any) -> BytesIO:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise media_http_error(retry_after="2")
        return BytesIO(b"complete captions")

    monkeypatch.setattr(YoutubeDL, "urlopen", read)
    assert youtube.read_resource(URL, sleep_fn=sleeps.append) == b"complete captions"
    assert sleeps == [2, 2]
    calls = 0
    with pytest.raises(KeepError):
        youtube.read_resource(URL, max_retries=0, sleep_fn=sleeps.append)
    assert calls == 1


def test_error_classification_uses_headers_not_message_and_nested_causes() -> None:
    cause = media_http_error()
    wrapped = DownloadError("HTTP Error 429 fixture-cookie-secret", exc_info=(HTTPError, cause, None))
    error = youtube._classify_media_error(wrapped, "captions", "saved_cookies")
    assert error.details["retry_after_seconds"] == 30
    assert error.details["auth_mode"] == "saved_cookies"
    extractor = ExtractorError("request failed", cause=cause)
    assert youtube._classify_media_error(extractor, "metadata", "cookies_file").details["http_status"] == 429
    plain = Exception("HTTP Error 429; Retry-After: 30 https://media.test/?private=fixture-cookie-secret")
    assert youtube._classify_media_error(plain, "captions", "anonymous").details["retry_after_seconds"] is None
    caused = Exception("wrapper")
    caused.__cause__ = cause
    assert youtube._classify_media_error(caused, "download", "env_cookies").details["stage"] == "download"
    assert youtube._redact_url("https://media.test/file?signature=secret#private") == "https://media.test/file"


@pytest.mark.parametrize("retry_after", ["date", "past", "invalid"])
def test_retry_after_http_dates_and_invalid_headers(retry_after: str) -> None:
    header = {
        "date": format_datetime(datetime.now(UTC) + timedelta(seconds=60), usegmt=True),
        "past": format_datetime(datetime.now(UTC) - timedelta(seconds=60), usegmt=True),
        "invalid": "not-a-date",
    }[retry_after]
    details = youtube._classify_media_error(media_http_error(retry_after=header), "captions", "anonymous").details
    if retry_after == "date":
        assert 58 <= details["retry_after_seconds"] <= 60
    else:
        assert details["retry_after_seconds"] == (0 if retry_after == "past" else None)


@pytest.mark.parametrize("status", [401, 403])
def test_cookie_rejection_has_no_retry_or_anonymous_fallback(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    path = import_youtube_cookies(raw="SID=fixture-cookie-secret")
    calls = []
    sleeps = []

    def fail(downloader: YoutubeDL, request: Any) -> Any:
        calls.append(downloader.params["cookiefile"])
        raise media_http_error(status)

    monkeypatch.setattr(YoutubeDL, "urlopen", fail)
    with pytest.raises(KeepError) as failure:
        youtube.read_resource(URL, path, auth_mode="saved_cookies", sleep_fn=sleeps.append)
    assert calls == [str(path)]
    assert not sleeps
    assert failure.value.code == "media-auth-required"
    assert failure.value.details["retryable"] is False
    assert "rejected or expired" in str(failure.value)
    assert "no anonymous fallback" in str(failure.value)
    assert "keep auth https://www.youtube.com" in failure.value.remedy
    assert "fixture-cookie-secret" not in str(failure.value)


@pytest.mark.parametrize(
    "marker", ["Sign in to confirm you're not a bot", "YouTube cookies are no longer valid", "Cookies have expired"]
)
def test_signin_and_expired_cookie_markers(marker: str) -> None:
    error = youtube._classify_media_error(Exception(marker), "metadata", "cookies_file")
    assert error.code == "media-auth-required"
    assert error.details["retryable"] is False


def test_ytdlp_metadata_error_logger_never_emits_raw_secrets(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(downloader: YoutubeDL, url: str, download: bool = True) -> Any:
        downloader.report_error("HTTP Error 403; SID=fixture-cookie-secret https://media.test/?signature=secret")

    monkeypatch.setattr(YoutubeDL, "extract_info", fail)
    with pytest.raises(KeepError) as failure:
        youtube.resolve_media(URL, auth_mode="cookies_file")
    assert failure.value.details["stage"] == "metadata"
    assert failure.value.details["http_status"] == 403
    assert capsys.readouterr() == ("", "")
    assert "fixture-cookie-secret" not in str(failure.value)
    assert "signature=" not in str(failure.value)


@pytest.mark.parametrize("genuine_vtt", [False, True])
def test_transcript_file_cli_video_with_honest_provenance(
    video_info: dict,
    tmp_path: Path,
    hermetic: Path,
    web_server: HttpFixture,
    genuine_vtt: bool,
) -> None:
    supplied = VTT if genuine_vtt else "00:00:01 Opening\r\n\r\n## Workflow\r\nAll supplied text, unchanged.\r\n"
    path = tmp_path / ("captions.vtt" if genuine_vtt else "transcript.md")
    path.write_bytes(supplied.encode("utf-8"))
    video_info["thumbnail"] += "?signature=fixture-signed-secret"
    video_info["thumbnails"] = [{"url": video_info["thumbnail"], "width": 64, "height": 48}]
    result = CliRunner().invoke(app, ["save", URL, "--transcript-file", str(path), "--json"])
    assert result.exit_code == 0, result.output
    item_id = json.loads(result.stdout)["item_id"]
    front, metadata, body = LibraryStore(open_backend()).read_item(item_id)
    item_dir = hermetic / "items" / item_id
    assert front.source_type == "video"
    assert front.transcript_source == "supplied"
    assert front.video_id == "fixture123"
    assert front.author == "Fixture Studio"
    assert front.published == "2026-12-01"
    assert front.chapters_count == 3
    assert len(metadata.chapters) == 3
    assert (item_dir / "assets/title-card.jpg").is_file()
    assert front.captions_vtt == ("source.vtt" if genuine_vtt else None)
    assert (item_dir / "source.vtt").is_file() == genuine_vtt
    if genuine_vtt:
        assert (item_dir / "source.vtt").read_text() == VTT
        assert youtube.vtt_to_clean_text(VTT) in body
    else:
        assert body.split("## Transcript\n\n", 1)[1] == supplied + "\n"
    assert metadata.extra["supplied_transcript_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert metadata.extra["supplied_transcript_format"] == ("webvtt" if genuine_vtt else "text")
    assert metadata.extra["auth_mode"] == "anonymous"
    assert "fixture-signed-secret" not in metadata.model_dump_json()
    assert "/source.vtt" not in web_server.requests
    assert "/auto.vtt" not in web_server.requests


@pytest.mark.parametrize(
    "text",
    ["WEBVTT\n\nNot actually timecoded.\n", "WEBVTT\n\nbad --> bad\nText\n", "# Complete Markdown\n\nAll text.\n"],
)
def test_supplied_non_vtt_never_fabricates_vtt(video_info: dict, tmp_path: Path, text: str) -> None:
    path = tmp_path / "transcript.txt"
    path.write_text(text)
    content = youtube.acquire_media(URL, transcript_file=path, include_chapters=False)
    assert content.vtt is None
    assert content.video_fields["captions_vtt"] is None
    assert text in content.body


@pytest.mark.parametrize("kind", ["missing", "empty", "whitespace", "directory", "binary"])
def test_invalid_transcript_files_fail_before_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    path = tmp_path / "transcript"
    if kind == "directory":
        path.mkdir()
    elif kind != "missing":
        path.write_bytes({"empty": b"", "whitespace": b" \n", "binary": b"\xff"}[kind])
    monkeypatch.setattr(
        youtube, "resolve_media", lambda *args: pytest.fail("Invalid transcript must fail before network")
    )
    with pytest.raises(KeepError) as failure:
        youtube.acquire_media(URL, transcript_file=path)
    assert failure.value.code == "transcript-file-invalid"


@pytest.mark.parametrize(
    "options",
    [
        {"from_file": "capture.txt"},
        {"capture": "Captured text"},
        {"target": "https://example.test/article"},
        {"target": "local-file.md"},
    ],
)
async def test_transcript_flag_invalid_combinations(hermetic: Path, options: dict) -> None:
    lib.init_library()
    arguments: dict[str, Any] = {"target": URL, "transcript_file": "transcript.txt", **options}
    with pytest.raises(KeepError) as failure:
        await lib.save_source(**arguments)
    assert failure.value.code == "transcript-file-invalid"
    assert not list((hermetic / "items").iterdir())


@pytest.mark.parametrize("refresh", [False, True])
def test_caption_failure_cli_diagnostics_preserve_existing_note(
    video_info: dict,
    hermetic: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    refresh: bool,
) -> None:
    runner = CliRunner()
    capture = tmp_path / "capture.md"
    capture.write_text("# Original note\n\nComplete transcript.\n")
    if refresh:
        initial = runner.invoke(app, ["save", URL, "--from-file", str(capture), "--json"])
        assert initial.exit_code == 0, initial.output
        assert "plain note" in initial.stderr
        assert "--transcript-file" in initial.stderr
    before = {path.relative_to(hermetic): path.read_bytes() for path in hermetic.rglob("*") if path.is_file()}
    calls = []
    sleeps = []
    original_read = youtube.read_resource

    def paced(*args: Any, **kwargs: Any) -> bytes:
        return original_read(*args, **kwargs, sleep_fn=sleeps.append)

    def fail(downloader: YoutubeDL, request: Any) -> Any:
        calls.append(request.url)
        raise media_http_error()

    monkeypatch.setattr(youtube, "read_resource", paced)
    monkeypatch.setattr(YoutubeDL, "urlopen", fail)
    result = runner.invoke(app, ["save", URL, "--json"] + (["--refresh"] if refresh else []))
    assert result.exit_code == 1
    assert not result.stdout
    assert "stage=captions" in result.stderr
    assert "http_status=429" in result.stderr
    assert "retry_after_seconds=30" in result.stderr
    assert "auth_mode=anonymous" in result.stderr
    assert "fixture-cookie-secret" not in result.stderr
    assert "fixture-signed-secret" not in result.stderr
    assert len(calls) == 3
    assert sleeps == [10, 10]
    after = {path.relative_to(hermetic): path.read_bytes() for path in hermetic.rglob("*") if path.is_file()}
    assert before == after


@pytest.mark.parametrize("action", ["initial", "refresh", "video", "audio"])
async def test_saved_cookies_auto_used_by_all_media_save_paths(
    video_info: dict,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    saved = None
    if action != "initial":
        saved = await lib.save_source(URL, include_chapters=False)
    path = import_youtube_cookies(raw="SID=fixture-cookie-secret")
    original_extract = YoutubeDL.extract_info
    cookie_files = []

    def extract(downloader: YoutubeDL, url: str, download: bool = True) -> Any:
        cookie_files.append(downloader.params.get("cookiefile"))
        return original_extract(downloader, url, download)

    monkeypatch.setattr(YoutubeDL, "extract_info", extract)
    video_info["description"] = "Updated."
    result = await lib.save_source(
        saved.item_id if saved else URL,
        include_chapters=False,
        refresh=action == "refresh",
        keep_video=action == "video",
        keep_audio=action == "audio",
    )
    assert cookie_files == [str(path)]
    metadata = LibraryStore(open_backend()).read_item(result.item_id)[1]
    assert metadata.extra["auth_mode"] == "saved_cookies"
    assert "fixture-cookie-secret" not in metadata.model_dump_json()


@pytest.mark.parametrize("initial_kind", ["md", "html"])
async def test_real_media_pipeline_upgrades_note_with_identical_transcript_body(
    video_info: dict,
    tmp_path: Path,
    initial_kind: str,
) -> None:
    video_info["thumbnails"] = []
    video_info["thumbnail"] = None
    expected = youtube.acquire_media(URL, include_chapters=False)
    capture = tmp_path / ("import." + initial_kind)
    capture.write_text(
        expected.body if initial_kind == "md" else "<article><h1>Imported transcript</h1><p>Caller text.</p></article>"
    )
    saved = await lib.save_source(URL, from_file=capture)
    assert saved.source_type == "note"
    assert any("plain note" in warning for warning in saved.warnings)
    store = LibraryStore(open_backend())
    old = store.read_item(saved.item_id)
    result = await lib.save_source(URL, refresh=True, include_chapters=False)
    front, metadata, body = store.read_item(saved.item_id)
    assert result.status == "refreshed"
    assert result.item_id == saved.item_id
    assert front.source_type == "video"
    assert front.transcript_source == "manual"
    assert front.video_id == "fixture123"
    assert len(metadata.history) == 1
    if initial_kind == "md":
        assert old[1].content_hash == metadata.content_hash
        assert old[2] == body


@pytest.mark.parametrize(
    ("transport", "explicit", "expected_mode"),
    [
        ("direct", False, "anonymous"),
        ("direct", True, "cookies_file"),
        ("auto", True, "cookies_file"),
    ],
)
async def test_media_save_explicit_cookie_and_anonymous_overrides(
    video_info: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    transport: str,
    explicit: bool,
    expected_mode: str,
) -> None:
    saved = import_youtube_cookies(raw="SID=saved-secret")
    selected = tmp_path / "explicit.txt"
    selected.write_bytes(saved.read_bytes())
    original = YoutubeDL.extract_info
    seen = []

    def extract(downloader: YoutubeDL, url: str, download: bool = True) -> Any:
        seen.append(downloader.params.get("cookiefile"))
        return original(downloader, url, download)

    monkeypatch.setattr(YoutubeDL, "extract_info", extract)
    result = await lib.save_source(
        URL, transport=transport, cookies_file=selected if explicit else None, include_chapters=False
    )
    assert seen == [str(selected) if explicit else None]
    assert LibraryStore(open_backend()).read_item(result.item_id)[1].extra["auth_mode"] == expected_mode


async def test_signed_media_source_query_never_enters_generated_metadata(video_info: dict) -> None:
    url = "https://media.example.test/source.mp4?signature=fixture-signed-secret#private"
    result = await lib.save_source(url, include_chapters=False)
    front, metadata, body = LibraryStore(open_backend()).read_item(result.item_id)
    assert front.source == "https://media.example.test/source.mp4"
    assert "fixture-signed-secret" not in front.model_dump_json() + metadata.model_dump_json() + body
    assert metadata.extra["moment_link_template"] == "https://media.example.test/source.mp4#t={seconds}"


@pytest.mark.parametrize(
    "raw",
    [
        "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\tinvalid\tSID\tfixture-private-cookie\n",
        "# Netscape HTTP Cookie File\n.youtube.com\tFALSE\t/\tTRUE\t0\tSID\tfixture-private-cookie\n",
        "cookie: SID=fixture-private-cookie\n",
    ],
)
def test_malformed_explicit_cookie_file_never_triggers_ytdlp_secret_warning(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    raw: str,
) -> None:
    path = tmp_path / "cookies.txt"
    path.write_text(raw)
    with pytest.raises(KeepError) as failure:
        youtube.resolve_media(URL, path, "cookies_file")
    assert failure.value.code == "cookies-invalid"
    assert "fixture-private-cookie" not in str(failure.value)
    assert capsys.readouterr() == ("", "")


def test_networking_http_error_headers_and_download_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from yt_dlp.networking.common import Response
    from yt_dlp.networking.exceptions import HTTPError as YtdlpHTTPError

    def fail(downloader: YoutubeDL, url: str, download: bool = True) -> Any:
        raise YtdlpHTTPError(Response(BytesIO(), URL, {"Retry-After": "12"}, status=429))

    monkeypatch.setattr(YoutubeDL, "extract_info", fail)
    with pytest.raises(KeepError) as failure:
        youtube.download_media_file(URL, False, tmp_path, auth_mode="env_cookies")
    assert failure.value.details == {
        "stage": "download",
        "http_status": 429,
        "retry_after_seconds": 12,
        "retryable": True,
        "auth_mode": "env_cookies",
    }
