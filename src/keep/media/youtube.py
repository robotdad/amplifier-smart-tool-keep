"""Caption-first media capture and targeted, deterministic frame extraction."""

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import hashlib
import html
from io import BytesIO
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

import httpx
from PIL import Image
from yt_dlp import YoutubeDL
from yt_dlp.extractor import gen_extractor_classes
from yt_dlp.networking import Request
from yt_dlp.utils import DownloadError

from keep.acquisition.feeds import FeedEntry, read_feed
from keep.acquisition.web import AcquiredContent
from keep.schemas import (
    AssetRecord,
    ChapterInfo,
    ImageFormat,
    KeepError,
    TranscriptSource,
    YouTubeSearchEntry,
    YouTubeSearchResult,
)


@dataclass
class VttCue:
    start_seconds: float
    end_seconds: float
    text: str


@dataclass
class MediaContent(AcquiredContent):
    video_fields: dict[str, Any] = field(default_factory=dict)
    chapters: list[ChapterInfo] = field(default_factory=list)
    media_metadata: dict[str, Any] = field(default_factory=dict)
    vtt: str | None = None
    warnings: list[str] = field(default_factory=list)


def is_youtube_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def is_media_url(url: str) -> bool:
    if is_youtube_url(url) or Path(urlsplit(url).path).suffix.lower() in {
        ".mp4",
        ".webm",
        ".mov",
        ".m4v",
        ".mp3",
        ".m4a",
        ".ogg",
        ".wav",
    }:
        return True
    return any(extractor.IE_NAME != "generic" and extractor.suitable(url) for extractor in gen_extractor_classes())


def parse_timestamp(value: str | float | int) -> float:
    try:
        parts = str(value).strip().removesuffix("s").split(":")
        if not 1 <= len(parts) <= 3:
            raise ValueError
        numbers = [float(part) for part in parts]
        if any(not math.isfinite(number) or number < 0 for number in numbers):
            raise ValueError
        if len(numbers) > 1 and any(number >= 60 for number in numbers[1:]):
            raise ValueError
        return sum(number * 60**index for index, number in enumerate(reversed(numbers)))
    except (ValueError, TypeError):
        raise KeepError(
            "timestamp-invalid", f"Invalid timestamp: {value}.", "Use HH:MM:SS, MM:SS or seconds."
        ) from None


def format_timestamp(seconds: float) -> str:
    total = int(parse_timestamp(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds_int = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds_int:02d}" if hours else f"{minutes:02d}:{seconds_int:02d}"


def _novel_text(previous: str, current: str) -> str:
    old, new = previous.split(), current.split()
    for count in range(min(len(old), len(new)), 0, -1):
        if old[-count:] == new[:count]:
            return " ".join(new[count:])
    return current


def parse_vtt_cues(vtt_text: str) -> list[VttCue]:
    """Retain the timing of new text, removing only adjacent rolling overlap."""
    cues: list[VttCue] = []
    previous = ""
    previous_end = 0.0
    normalized = vtt_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n[ \t]*\n", normalized):
        lines = block.strip().splitlines()
        if not lines or re.match(r"^(WEBVTT|NOTE|STYLE|REGION)(?:\s|$)", lines[0]):
            continue
        timing = next((index for index, line in enumerate(lines) if "-->" in line), None)
        if timing is None:
            continue
        match = re.match(r"(\S+)\s+-->\s+(\S+)", lines[timing])
        if not match:
            continue
        start, end = parse_timestamp(match[1]), parse_timestamp(match[2])
        if end < start:
            raise KeepError("vtt-invalid", "Caption ends before it starts.", "Supply valid WebVTT captions.")
        cleaned: list[str] = []
        previous_line = ""
        for line in lines[timing + 1 :]:
            line = " ".join(html.unescape(re.sub(r"<[^>]+>", "", line)).split())
            cleaned.append(_novel_text(previous_line, line))
            previous_line = line
        text = " ".join(part for part in cleaned if part)
        novel = _novel_text(previous, text) if start <= previous_end else text
        if novel:
            cues.append(VttCue(start, end, novel))
        elif cues and text:
            cues[-1].end_seconds = max(cues[-1].end_seconds, end)
        previous = text
        previous_end = end
    return cues


def vtt_to_clean_text(vtt_text: str) -> str:
    return " ".join(cue.text for cue in parse_vtt_cues(vtt_text))


def search_vtt_cues(vtt_text: str, query: str, context_lines: int = 2) -> list[tuple[float, str]]:
    cues = parse_vtt_cues(vtt_text)
    tokens = re.findall(r"\w+", query.casefold())
    if not tokens or context_lines < 0:
        raise KeepError(
            "caption-query-invalid", "Empty query or negative context.", "Supply words and nonnegative context."
        )
    result: list[tuple[float, str]] = []
    for index, cue in enumerate(cues):
        # Include enough subsequent cues for a phrase split across caption boundaries.
        window = " ".join(entry.text for entry in cues[index : index + len(tokens)])
        normalized = re.findall(r"\w+", window.casefold())
        own = re.findall(r"\w+", cue.text.casefold())
        phrase_match = any(normalized[offset : offset + len(tokens)] == tokens for offset in range(len(own)))
        token_match = set(tokens).issubset(set(own))
        if phrase_match or token_match:
            context = "\n".join(entry.text for entry in cues[max(0, index - context_lines) : index + context_lines + 1])
            result.append((cue.start_seconds, context))
    return result


def _redact_url(url: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", ""))


def _classify_media_error(exc: Exception, stage: str, auth_mode: str) -> KeepError:
    """Inspect transport evidence but never retain exception text or request URLs."""
    pending = [exc]
    seen: set[int] = set()
    http_status = None
    retry_after = None
    auth_failure = False
    while pending:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        text = str(current).lower().replace("\u2019", "'")
        auth_failure |= any(
            marker in text
            for marker in (
                "sign in",
                "sign-in",
                "login required",
                "not a bot",
                "bot check",
                "bot-check",
                "cookies have expired",
                "cookies are no longer valid",
                "cookie expired",
                "cookies expired",
                "cookies rejected",
                "cookies-invalid",
                "authentication required",
            )
        )
        response = getattr(current, "response", None)
        if http_status is None:
            for source in (current, response):
                status = (
                    getattr(source, "status", None)
                    or getattr(source, "code", None)
                    or getattr(source, "status_code", None)
                )
                if isinstance(status, int) and 100 <= status <= 599:
                    http_status = status
                    break
            if http_status is None and (match := re.search(r"http error (\d{3})", text)):
                http_status = int(match[1])
        headers = getattr(response, "headers", None)
        if headers is None:
            headers = getattr(current, "headers", None)
        if headers is not None and retry_after is None:
            value = next((value for key, value in headers.items() if key.lower() == "retry-after"), None)
            if isinstance(value, str):
                try:
                    if re.fullmatch(r"\d+(?:\.\d+)?", value.strip()):
                        retry_after = float(value)
                    else:
                        date = parsedate_to_datetime(value)
                        retry_after = max(0.0, (date - datetime.now(UTC)).total_seconds())
                except (ValueError, TypeError, OverflowError):
                    pass
        exc_info = getattr(current, "exc_info", None)
        for cause in (
            current.__cause__,
            current.__context__,
            getattr(current, "cause", None),
            exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) > 1 else None,
        ):
            if isinstance(cause, Exception):
                pending.append(cause)
    auth_failure |= http_status in (401, 403)
    retryable = http_status == 429 or (not auth_failure and http_status in (500, 502, 503, 504))
    details = {
        "stage": stage,
        "http_status": http_status,
        "retry_after_seconds": retry_after,
        "retryable": retryable,
        "auth_mode": auth_mode,
    }
    import_tip = (
        "Run keep auth youtube --import-cookies with a fresh export from an incognito/private window; "
        "close that window without logging out to avoid cookie rotation."
    )
    if http_status == 429:
        message = f"Media {stage} request returned HTTP 429 (rate limited)."
        remedy = f"Server Retry-After: {retry_after:g} seconds. " if retry_after is not None else ""
        remedy += "Wait before retrying. "
        if auth_mode == "anonymous":
            remedy += import_tip + " "
        remedy += "If you already have a complete transcript, use --transcript-file PATH."
    elif auth_failure:
        message = (
            f"Media {stage} authentication failed: cookies were rejected or expired; no anonymous fallback was attempted."
            if auth_mode != "anonymous"
            else f"Media {stage} requires authentication or encountered a sign-in/bot check."
        )
        remedy = (
            import_tip + " Or re-sign in via keep auth https://www.youtube.com and use --transport browser-profile."
        )
    else:
        message = f"Media {stage} request failed" + (f" with HTTP {http_status}." if http_status else ".")
        remedy = "Check network access and yt-dlp/ffmpeg availability; verify the URL and selected cookie source."
    code = (
        "media-auth-required"
        if auth_failure and http_status != 429
        else {
            "metadata": "media-fetch-failed",
            "download": "media-download-failed",
        }.get(stage, "media-resource-failed")
    )
    return KeepError(code, message, remedy, details)


class _QuietMediaLogger:
    """yt-dlp messages may include signed URLs or cookie material."""

    def debug(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


def _options(cookies_file: str | Path | None = None) -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
        "logger": _QuietMediaLogger(),
    }
    if cookies_file is not None:
        from keep.media.cookies import parse_cookie_input

        cookies = Path(cookies_file).expanduser()
        if not cookies.is_file():
            raise KeepError(
                "cookies-file-missing", "The supplied cookies file is missing.", "Supply a Netscape cookies file."
            )
        try:
            raw_cookies = cookies.read_text(encoding="utf-8")
            if not re.match(r"#(?: Netscape)? HTTP Cookie File", raw_cookies):
                raise ValueError
            # yt-dlp's malformed-row warning bypasses its logger and includes cookie values.
            parse_cookie_input(raw_cookies)
        except (OSError, UnicodeError, ValueError):
            raise KeepError(
                "cookies-invalid",
                "The selected cookie file is not readable Netscape cookies.txt.",
                "Re-import via keep auth youtube --import-cookies with a fresh export.",
            ) from None
        options["cookiefile"] = str(cookies)
    return options


def resolve_media(url: str, cookies_file: str | Path | None = None, auth_mode: str = "anonymous") -> dict[str, Any]:
    try:
        with YoutubeDL({**_options(cookies_file), "skip_download": True, "format": "bestvideo/best"}) as downloader:
            info = downloader.extract_info(url, download=False)
        if not info or info.get("_type") == "playlist":
            raise KeepError(
                "media-invalid", "Expected one media item.", "Supply a video URL, not a channel or playlist."
            )
        return info
    except KeepError:
        raise
    except Exception as error:
        raise _classify_media_error(error, "metadata", auth_mode) from None


def read_resource(
    url: str,
    cookies_file: str | Path | None = None,
    headers: dict | None = None,
    auth_mode: str = "anonymous",
    stage: str = "captions",
    max_retries: int = 2,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> bytes:
    for attempt in range(max(0, max_retries) + 1):
        try:
            with (
                YoutubeDL(_options(cookies_file)) as downloader,
                downloader.urlopen(Request(url, headers=headers or {})) as response,
            ):
                return response.read()
        except KeepError:
            raise
        except Exception as error:
            classified = _classify_media_error(error, stage, auth_mode)
            if classified.details["http_status"] != 429 or attempt >= max_retries:
                raise classified from None
            sleep_fn(min(classified.details["retry_after_seconds"] or float(2**attempt), 10.0))
    raise AssertionError("Unreachable bounded resource retry")


def encode_image(data: bytes, image_format: ImageFormat) -> bytes:
    if image_format not in ("jpg", "png"):
        raise KeepError("image-format-invalid", "Unsupported image format.", "Use jpg or png.")
    output = BytesIO()
    with Image.open(BytesIO(data)) as image:
        image.convert("RGB").save(output, format="JPEG" if image_format == "jpg" else "PNG", quality=90)
    return output.getvalue()


def image_record(path: str, data: bytes, **kwargs: Any) -> AssetRecord:
    with Image.open(BytesIO(data)) as image:
        width, height = image.size
        content_type = "image/png" if image.format == "PNG" else "image/jpeg"
    return AssetRecord(
        local_path=path,
        sha256=hashlib.sha256(data).hexdigest(),
        byte_size=len(data),
        content_type=content_type,
        width=width,
        height=height,
        **kwargs,
    )


def extract_frame_ffmpeg(
    media_source: str | Path, timestamp_seconds: float, output_format: ImageFormat = "jpg"
) -> bytes:
    if shutil.which("ffmpeg") is None:
        raise KeepError("missing-ffmpeg", "ffmpeg is not on PATH.", "Install ffmpeg and retry keep frames.")
    timestamp = parse_timestamp(timestamp_seconds)
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                str(timestamp),
                "-i",
                str(media_source),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "pipe:1",
            ],
            capture_output=True,
            check=True,
        )
        if not result.stdout:
            # An offset clamped to duration lies just past the last decodable
            # frame. Read only the tail to recover that final frame.
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-sseof",
                    "-1",
                    "-i",
                    str(media_source),
                    "-vf",
                    "reverse",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "png",
                    "pipe:1",
                ],
                capture_output=True,
                check=True,
            )
            if not result.stdout:
                raise ValueError
        return encode_image(result.stdout, output_format)
    except (subprocess.CalledProcessError, OSError, ValueError):
        raise KeepError(
            "frame-extraction-failed",
            "ffmpeg could not extract a frame.",
            "Check the media and timestamp; try --keep-video.",
        ) from None


def storyboard_frame(
    info: dict[str, Any],
    timestamp: float,
    image_format: ImageFormat,
    cookies_file: str | Path | None,
    auth_mode: str = "anonymous",
) -> bytes:
    formats = [
        entry for entry in info.get("formats", []) if entry.get("protocol") == "mhtml" and entry.get("fragments")
    ]
    if not formats:
        raise KeepError(
            "storyboard-unavailable",
            "No storyboard fallback is available.",
            "Install ffmpeg or request a local video copy.",
        )
    storyboard = formats[-1]
    rows, columns = int(storyboard.get("rows", 1)), int(storyboard.get("columns", 1))
    elapsed = 0.0
    for fragment in storyboard["fragments"]:
        duration = float(fragment.get("duration") or info.get("duration") or 1)
        if timestamp < elapsed + duration or fragment is storyboard["fragments"][-1]:
            data = read_resource(fragment["url"], cookies_file, info.get("http_headers"), auth_mode, "storyboard")
            with Image.open(BytesIO(data)) as image:
                cell = min(rows * columns - 1, int(max(0, timestamp - elapsed) / duration * rows * columns))
                width, height = image.width // columns, image.height // rows
                x, y = cell % columns * width, cell // columns * height
                output = BytesIO()
                image.crop((x, y, x + width, y + height)).save(output, format="PNG")
            return encode_image(output.getvalue(), image_format)
        elapsed += duration
    raise KeepError("storyboard-unavailable", "No matching storyboard.", "Install ffmpeg.")


def download_media_file(
    url: str, audio_only: bool, output_dir: Path, cookies_file: Path | None = None, auth_mode: str = "anonymous"
) -> tuple[Path, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    options = {
        **_options(cookies_file),
        "outtmpl": str(output_dir / "source.%(ext)s"),
        "format": "bestaudio/best" if audio_only else "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}]
        if audio_only
        else [{"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}],
    }
    try:
        with YoutubeDL(options) as downloader:
            downloader.extract_info(url, download=True)
    except KeepError:
        raise
    except Exception as error:
        raise _classify_media_error(error, "download", auth_mode) from None
    paths = [path for path in output_dir.iterdir() if path.suffix in ((".mp3", ".m4a") if audio_only else (".mp4",))]
    if not paths:
        raise KeepError("media-download-failed", "No downloaded media was produced.", "Check yt-dlp and ffmpeg.")
    path = paths[0]
    return path, ("audio/mp4" if path.suffix == ".m4a" else "audio/mpeg") if audio_only else "video/mp4"


def media_assets(
    url: str, keep_video: bool, keep_audio: bool, cookies_file: str | Path | None, auth_mode: str = "anonymous"
) -> tuple[dict[str, bytes], list[AssetRecord], str | None]:
    assets: dict[str, bytes] = {}
    records: list[AssetRecord] = []
    media_file = None
    for audio_only in ([False] if keep_video else []) + ([True] if keep_audio else []):
        with TemporaryDirectory(prefix="keep-download-") as directory:
            path, content_type = download_media_file(
                url, audio_only, Path(directory), Path(cookies_file) if cookies_file else None, auth_mode
            )
            relative = f"assets/media/{path.name}"
            data = path.read_bytes()
        assets[relative] = data
        records.append(
            AssetRecord(
                local_path=relative,
                role="audio" if audio_only else "video",
                original_url=_redact_url(url),
                content_type=content_type,
                sha256=hashlib.sha256(data).hexdigest(),
                byte_size=len(data),
            )
        )
        if not audio_only or media_file is None:
            media_file = relative
    return assets, records, media_file


def moment_link(template: str | None, timestamp: float) -> str:
    return template.format(seconds=f"{timestamp:g}") if template else ""


def frame_filename(timestamp: float) -> str:
    minutes, seconds = divmod(timestamp, 60)
    return f"{int(minutes):02d}m{seconds:06.3f}s".replace(".000s", "s")


def acquire_media(
    url: str,
    image_format: ImageFormat = "jpg",
    chapter_offset: float = 0.0,
    include_chapters: bool = True,
    keep_video: bool = False,
    keep_audio: bool = False,
    cookies_file: str | Path | None = None,
    languages: list[str] | None = None,
    auth_mode: str = "anonymous",
    transcript_file: str | Path | None = None,
) -> MediaContent:
    if image_format not in ("jpg", "png"):
        raise KeepError("image-format-invalid", "Unsupported image format.", "Use jpg or png.")
    if not math.isfinite(chapter_offset):
        raise KeepError("chapter-offset-invalid", "Chapter offset must be finite.", "Use an offset in seconds.")
    supplied = None
    supplied_hash = None
    if transcript_file is not None:
        try:
            raw = Path(transcript_file).expanduser().read_bytes()
            supplied = raw.decode("utf-8")
            if not supplied.strip():
                raise ValueError
            supplied_hash = hashlib.sha256(raw).hexdigest()
        except (OSError, UnicodeError, ValueError):
            raise KeepError(
                "transcript-file-invalid",
                "The supplied transcript is missing, empty or unreadable.",
                "Pass a non-empty UTF-8 transcript file with the media URL.",
            ) from None
    info = resolve_media(url, cookies_file, auth_mode)
    video_id = str(info.get("id") or "")
    template = (
        f"https://www.youtube.com/watch?v={video_id}&t={{seconds}}s"
        if is_youtube_url(url)
        else _redact_url(url) + "#t={seconds}"
    )
    uploaded = info.get("upload_date") or info.get("release_date")
    published = datetime.strptime(uploaded, "%Y%m%d").date().isoformat() if uploaded else None
    content = MediaContent(
        "",
        info.get("title") or video_id or _redact_url(url),
        url,
        "yt-dlp",
        source_type="video",
        author=info.get("uploader") or info.get("channel"),
        published=published,
    )
    transcript_source: TranscriptSource = "none"
    supplied_format = None
    if supplied is not None:
        transcript_source = "supplied"
        genuine_vtt = False
        if supplied.lstrip().startswith("WEBVTT"):
            with suppress(KeepError):
                genuine_vtt = bool(parse_vtt_cues(supplied))
        supplied_format = "webvtt" if genuine_vtt else "text"
        if genuine_vtt:
            content.vtt = supplied
    for collection, source_kind in (
        () if supplied is not None else (("subtitles", "manual"), ("automatic_captions", "auto"))
    ):
        for language in languages or ["en"]:
            tracks = info.get(collection, {}).get(language, [])
            track = next((entry for entry in tracks if entry.get("ext") == "vtt"), None)
            if track:
                content.vtt = read_resource(
                    track["url"], cookies_file, info.get("http_headers"), auth_mode, "captions"
                ).decode("utf-8")
                transcript_source = "manual" if source_kind == "manual" else "auto"
                break
        if content.vtt is not None:
            break
    if content.vtt is None and supplied is None:
        content.warnings.append(
            "No captions available. Use --keep-audio or --keep-video for an optional local copy and caller-supplied speech-to-text."
        )
    content.assets, content.asset_records, media_file = media_assets(
        url, keep_video, keep_audio, cookies_file, auth_mode
    )
    content.video_fields = {
        "video_id": video_id,
        "channel_id": info.get("channel_id"),
        "duration_seconds": info.get("duration"),
        "transcript_source": transcript_source,
        "captions_vtt": "source.vtt" if content.vtt is not None else None,
        "moment_link_template": template,
        "chapters_count": len(info.get("chapters") or []),
        "media_file": media_file,
        "uploader": info.get("uploader") or info.get("channel"),
        "upload_date": published,
    }
    content.media_metadata = {
        **content.video_fields,
        "title": content.title,
        "channel": info.get("channel"),
        "description": info.get("description") or "",
        "thumbnail": _redact_url(info["thumbnail"]) if info.get("thumbnail") else None,
        "auth_mode": auth_mode,
    }
    if supplied is not None:
        content.media_metadata.update(
            {
                "supplied_transcript_format": supplied_format,
                "supplied_transcript_sha256": supplied_hash,
            }
        )
    thumbnails = sorted(
        info.get("thumbnails") or [],
        key=lambda entry: ((entry.get("width") or 0) * (entry.get("height") or 0), entry.get("preference") or 0),
        reverse=True,
    )
    thumbnail_urls = list(
        dict.fromkeys([entry["url"] for entry in thumbnails] + ([info["thumbnail"]] if info.get("thumbnail") else []))
    )
    lines: list[str] = []
    for thumbnail in thumbnail_urls:
        try:
            data = encode_image(
                read_resource(thumbnail, cookies_file, info.get("http_headers"), auth_mode, "thumbnail"), image_format
            )
            path = f"assets/title-card.{image_format}"
            content.assets[path] = data
            content.asset_records.append(
                image_record(
                    path, data, role="title_card", original_url=_redact_url(thumbnail), extraction_method="thumbnail"
                )
            )
            lines = [f"![Title Card]({path})", ""]
            break
        except KeepError as error:
            if error.code == "media-auth-required":
                raise
        except (OSError, ValueError):
            continue
    if not lines:
        content.warnings.append("No title card could be downloaded.")
        content.asset_records.append(
            AssetRecord(
                local_path="",
                role="title_card",
                status="failed",
                error="No downloadable thumbnail.",
                original_url=_redact_url(info["thumbnail"]) if info.get("thumbnail") else None,
            )
        )
    if info.get("description"):
        lines += ["## Description", "", info["description"], ""]
    chapters = info.get("chapters") or []
    if chapters:
        lines += ["## Chapters", ""]
    # A downloaded local copy is used before even considering stream seeking.
    with TemporaryDirectory(prefix="keep-frames-") as directory:
        local_source = None
        if media_file and media_file.endswith(".mp4"):
            local_source = Path(directory) / "source.mp4"
            local_source.write_bytes(content.assets[media_file])
        for index, entry in enumerate(chapters, 1):
            chapter = ChapterInfo(
                index=index,
                title=entry.get("title") or f"Chapter {index}",
                start_time=entry["start_time"],
                end_time=entry.get("end_time"),
            )
            content.chapters.append(chapter)
            timestamp = max(0.0, chapter.start_time + chapter_offset)
            if info.get("duration") is not None:
                timestamp = min(float(info["duration"]), timestamp)
            lines += [
                f"### [{format_timestamp(chapter.start_time)} - {chapter.title}]({moment_link(template, chapter.start_time)})",
                "",
            ]
            if not include_chapters:
                continue
            method = "local_media" if local_source else "stream_seek"
            try:
                try:
                    data = extract_frame_ffmpeg(local_source or info.get("url") or url, timestamp, image_format)
                except KeepError:
                    if local_source:
                        raise
                    data = storyboard_frame(info, timestamp, image_format, cookies_file, auth_mode)
                    method = "storyboard"
                path = f"assets/chapters/ch-{index:02d}-{frame_filename(timestamp)}.{image_format}"
                chapter.keyframe_path = path
                content.assets[path] = data
                content.asset_records.append(
                    image_record(
                        path,
                        data,
                        role="chapter_keyframe",
                        timestamp_seconds=timestamp,
                        caption=chapter.title,
                        extraction_method=method,
                    )
                )
                lines += [f"![{chapter.title}]({path})", ""]
            except KeepError as error:
                if error.code == "media-auth-required":
                    raise
                content.warnings.append(f"Chapter {index}: {error}")
                content.asset_records.append(
                    AssetRecord(
                        local_path="",
                        role="chapter_keyframe",
                        timestamp_seconds=timestamp,
                        status="failed",
                        error=str(error),
                    )
                )
    lines += [
        "## Transcript",
        "",
        vtt_to_clean_text(content.vtt)
        if content.vtt
        else supplied
        if supplied is not None
        else "No captions were available. Request --keep-audio or --keep-video for optional speech-to-text.",
        "",
    ]
    content.body = "\n".join(lines)
    return content


def _ytdlp_search(query: str, max_results: int) -> list[YouTubeSearchEntry]:
    try:
        with YoutubeDL({**_options(), "extract_flat": True, "skip_download": True}) as downloader:
            info = downloader.extract_info(f"ytsearch{max_results}:{query}", download=False)
        return [
            YouTubeSearchEntry(
                video_id=entry["id"],
                title=entry.get("title") or entry["id"],
                url=f"https://www.youtube.com/watch?v={entry['id']}",
                channel=entry.get("uploader") or entry.get("channel") or "",
                channel_id=entry.get("channel_id"),
                published_at=entry.get("upload_date"),
                duration_seconds=entry.get("duration"),
            )
            for entry in (info or {}).get("entries", [])
            if entry
        ]
    except DownloadError:
        raise KeepError("youtube-search-failed", "YouTube search failed.", "Check network access and yt-dlp.") from None


def youtube_search(
    query: str,
    max_results: int = 10,
    order: str = "relevance",
    duration: str | None = None,
    published_after: str | None = None,
    published_before: str | None = None,
    channel_id: str | None = None,
    region_code: str | None = None,
    hd_only: bool = False,
    video_caption: str | None = None,
    resource_type: str = "video",
    page_token: str | None = None,
    api_key: str | None = None,
    force_backend: str | None = None,
) -> YouTubeSearchResult:
    if max_results < 1 or not query.strip():
        raise KeepError(
            "youtube-search-invalid",
            "Search needs a query and positive result count.",
            "Provide query and max_results >= 1.",
        )
    if force_backend not in (None, "api", "ytdlp") or resource_type not in ("video", "channel", "playlist"):
        raise KeepError(
            "youtube-search-invalid",
            "Unsupported backend or resource type.",
            "Use api/ytdlp and video/channel/playlist.",
        )
    if order not in ("relevance", "date", "viewCount", "rating", "title", "videoCount"):
        raise KeepError(
            "youtube-search-invalid",
            "Unsupported search order.",
            "Use relevance, date, viewCount, rating, title or videoCount.",
        )
    if duration not in (None, "any", "short", "medium", "long") or video_caption not in (
        None,
        "any",
        "closedCaption",
        "none",
    ):
        raise KeepError(
            "youtube-search-invalid", "Unsupported duration or caption filter.", "Use YouTube Data API filter values."
        )
    filters = {
        "order": order if order != "relevance" else None,
        "duration": duration if duration != "any" else None,
        "published_after": published_after,
        "published_before": published_before,
        "channel_id": channel_id,
        "region_code": region_code,
        "hd_only": hd_only,
        "video_caption": video_caption if video_caption != "any" else None,
        "resource_type": resource_type if resource_type != "video" else None,
        "page_token": page_token,
    }
    rich = [name for name, value in filters.items() if value]
    key = api_key or os.environ.get("YOUTUBE_API_KEY")
    if force_backend == "api" and not key:
        raise KeepError(
            "youtube-api-key-required", "YouTube Data API requires a key.", "Set YOUTUBE_API_KEY or pass api_key."
        )
    if force_backend == "ytdlp" or not key or (not rich and force_backend != "api"):
        return YouTubeSearchResult(
            query=query, backend="ytdlp", entries=_ytdlp_search(query, max_results), degraded_filters=rich
        )
    params: dict[str, str | int] = {
        "key": key,
        "part": "snippet",
        "q": query,
        "type": resource_type,
        "order": order,
        "maxResults": min(max_results, 50),
    }
    for name, value in (
        ("videoDuration", duration),
        ("publishedAfter", published_after),
        ("publishedBefore", published_before),
        ("channelId", channel_id),
        ("regionCode", region_code),
        ("videoDefinition", "high" if hd_only else None),
        ("videoCaption", video_caption),
        ("pageToken", page_token),
    ):
        if value:
            params[name] = value
    try:
        with httpx.Client(timeout=30) as client:
            if channel_id and channel_id.startswith("@"):
                response = client.get(
                    "https://www.googleapis.com/youtube/v3/channels",
                    params={"key": key, "part": "id", "forHandle": channel_id},
                )
                _check_api_response(response)
                channels = response.json().get("items", [])
                if not channels:
                    raise KeepError("youtube-channel-not-found", "No channel matches that handle.", "Check @handle.")
                params["channelId"] = channels[0]["id"]
            entries: list[YouTubeSearchEntry] = []
            next_page = None
            while len(entries) < max_results:
                params["maxResults"] = min(max_results - len(entries), 50)
                response = client.get("https://www.googleapis.com/youtube/v3/search", params=params)
                _check_api_response(response)
                payload = response.json()
                for entry in payload.get("items", []):
                    identity = entry["id"]
                    identifier = (
                        identity.get(f"{resource_type}Id")
                        or identity.get("videoId")
                        or identity.get("channelId")
                        or identity.get("playlistId")
                    )
                    snippet = entry["snippet"]
                    prefix = {"video": "watch?v=", "channel": "channel/", "playlist": "playlist?list="}[resource_type]
                    entries.append(
                        YouTubeSearchEntry(
                            video_id=identifier,
                            title=html.unescape(snippet["title"]),
                            url=f"https://www.youtube.com/{prefix}{identifier}",
                            channel=snippet.get("channelTitle", ""),
                            channel_id=snippet.get("channelId"),
                            published_at=snippet.get("publishedAt"),
                            resource_type=resource_type,
                        )
                    )
                next_page = payload.get("nextPageToken")
                if not next_page or not payload.get("items"):
                    break
                params["pageToken"] = next_page
            return YouTubeSearchResult(
                query=query, backend="api", entries=entries[:max_results], next_page_token=next_page
            )
    except KeepError as error:
        if error.code != "youtube-quota-exhausted":
            raise
        return YouTubeSearchResult(
            query=query,
            backend="ytdlp_fallback",
            entries=_ytdlp_search(query, max_results),
            quota_exhausted=True,
            degraded_filters=rich,
        )
    except httpx.HTTPError:
        raise KeepError(
            "youtube-api-failed", "YouTube Data API request failed.", "Check network and API key permissions."
        ) from None


def _check_api_response(response: httpx.Response) -> None:
    if response.status_code == 403:
        reasons = [entry.get("reason") for entry in response.json().get("error", {}).get("errors", [])]
        if any(reason in ("quotaExceeded", "dailyLimitExceeded") for reason in reasons):
            raise KeepError("youtube-quota-exhausted", "YouTube API quota exhausted.", "Using zero-quota search.")
    response.raise_for_status()


def list_channel_videos(url: str) -> list[FeedEntry]:
    parsed = urlsplit(url)
    channel_id = parse_qs(parsed.query).get("channel_id", [None])[0]
    if parsed.path.startswith("/channel/"):
        channel_id = parsed.path.split("/")[2]
    if channel_id:
        try:
            return read_feed(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}")
        except KeepError:
            pass
    try:
        with YoutubeDL({**_options(), "extract_flat": True, "skip_download": True}) as downloader:
            info = downloader.extract_info(
                url.rstrip("/") + ("/videos" if not parsed.path.endswith("/videos") else ""), download=False
            )
        return [
            FeedEntry(
                url=f"https://www.youtube.com/watch?v={entry['id']}",
                title=entry.get("title") or entry["id"],
                published=entry.get("upload_date") or entry.get("release_date"),
            )
            for entry in (info or {}).get("entries", [])
            if entry
        ]
    except DownloadError:
        raise KeepError(
            "youtube-channel-failed", "Channel listing failed.", "Check the channel URL and network."
        ) from None
