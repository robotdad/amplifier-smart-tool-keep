"""Hermetic media integration: real video, real frames and mocked service metadata."""

from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import subprocess
from typing import Any

from conftest import HttpFixture, png_bytes
import httpx
from PIL import Image
import pytest
from typer.testing import CliRunner
from yt_dlp import YoutubeDL

from keep import lib
from keep.cli import app
from keep.index.cache import IndexCache
from keep.media import youtube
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
