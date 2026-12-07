"""Exact frame selectors with local-media priority and reusable moment assets."""

from collections.abc import Sequence
import hashlib
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from keep.index.cache import IndexCache
from keep.media import youtube
from keep.schemas import FrameRecord, FramesResult, ImageFormat, KeepError
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, now_iso


def _timestamps(
    at: Sequence[str | float | int] | str | float | int | None,
    time_range: str | tuple[str | float, str | float] | None,
    every_seconds: str | float | None,
    matching: str | None,
    vtt: str | None,
) -> list[tuple[float, str | None]]:
    selected: list[tuple[float, str | None]] = []
    if at is not None:
        values = str(at).split(",") if isinstance(at, (str, float, int)) else at
        selected.extend((youtube.parse_timestamp(value), None) for value in values)
    if time_range is not None:
        values = time_range.split("-") if isinstance(time_range, str) else time_range
        if len(values) != 2 or every_seconds is None:
            raise KeepError(
                "frame-range-invalid", "A range needs start-end and interval.", "Use --range 00:00-01:00 --every 5s."
            )
        start, end = (youtube.parse_timestamp(value) for value in values)
        interval = youtube.parse_timestamp(every_seconds)
        if interval <= 0 or end < start:
            raise KeepError(
                "frame-range-invalid", "Invalid range or zero interval.", "Use ascending times and a positive interval."
            )
        count = int((end - start) / interval) + 1
        selected.extend((start + index * interval, None) for index in range(count))
    elif every_seconds is not None:
        raise KeepError("frame-range-required", "An interval needs a range.", "Pass --range start-end.")
    if matching is not None:
        if vtt is None:
            raise KeepError("captions-unavailable", "No saved captions for matching.", "Use --at or --range instead.")
        selected.extend(youtube.search_vtt_cues(vtt, matching))
    if at is None and time_range is None and matching is None:
        raise KeepError(
            "frame-selector-required", "No frame selector supplied.", "Use --at, --range with --every, or --matching."
        )
    unique: dict[float, str | None] = {}
    for timestamp, context in selected:
        unique[timestamp] = context or unique.get(timestamp)
    return list(unique.items())


def extract_frames(
    item_id: str,
    at: Sequence[str | float | int] | str | float | int | None = None,
    time_range: str | tuple[str | float, str | float] | None = None,
    every_seconds: str | float | None = None,
    matching: str | None = None,
    image_format: ImageFormat = "jpg",
    force: bool = False,
    cookies_file: str | Path | None = None,
    library: str | Path | None = None,
) -> FramesResult:
    if image_format not in ("jpg", "png"):
        raise KeepError("image-format-invalid", "Unsupported image format.", "Use jpg or png.")
    store = LibraryStore(open_backend(library))
    marker = store.require_sentinel()
    front, metadata, body = store.read_item(item_id)
    if front.source_type != "video":
        raise KeepError("video-item-required", "Frames require a saved video.", "Select a video item from keep list.")
    vtt = (
        store.backend.read_bytes(f"items/{item_id}/{front.captions_vtt}").decode("utf-8")
        if front.captions_vtt
        else None
    )
    selected = _timestamps(at, time_range, every_seconds, matching, vtt)
    if any(front.duration_seconds is not None and timestamp > front.duration_seconds for timestamp, _ in selected):
        raise KeepError(
            "timestamp-out-of-range",
            "A timestamp exceeds the media duration.",
            "Use a timestamp within the saved duration.",
        )
    result = FramesResult(item_id=item_id)
    files: dict[str, bytes] = {}
    with TemporaryDirectory(prefix="keep-local-media-") as directory:
        source: str | Path | None = None
        method = "stream_seek"
        for timestamp, context in selected:
            reusable = (
                next(
                    (
                        asset
                        for asset in metadata.assets
                        if asset.role == "moment_frame"
                        and asset.status == "saved"
                        and asset.timestamp_seconds is not None
                        and abs(asset.timestamp_seconds - timestamp) <= 1.0
                        and asset.local_path.endswith(f".{image_format}")
                        and (asset.local_path in files or store.backend.exists(f"items/{item_id}/{asset.local_path}"))
                    ),
                    None,
                )
                if not force
                else None
            )
            if reusable is not None:
                actual_time = reusable.timestamp_seconds
                assert actual_time is not None
                result.frames.append(
                    FrameRecord(
                        local_path=reusable.local_path,
                        timestamp_seconds=actual_time,
                        timestamp_display=youtube.format_timestamp(actual_time),
                        moment_url=youtube.moment_link(front.moment_link_template, actual_time),
                        image_format=image_format,
                        extraction_method=reusable.extraction_method or "stream_seek",
                        caption=reusable.caption,
                        transcript_context=context,
                        reused=True,
                    )
                )
                continue
            if source is None:
                if shutil.which("ffmpeg") is None:
                    raise KeepError("missing-ffmpeg", "ffmpeg is not on PATH.", "Install ffmpeg and retry keep frames.")
                if front.media_file:
                    media_path = f"items/{item_id}/{front.media_file}"
                    source = store.backend.resolve_local_path(media_path)
                    if source is None:
                        source = Path(directory) / Path(front.media_file).name
                        source.write_bytes(store.backend.read_bytes(media_path))
                    method = "local_media"
                else:
                    source = youtube.resolve_media(front.source, cookies_file).get("url")
                    if not source:
                        raise KeepError(
                            "media-stream-unavailable", "No seekable stream was resolved.", "Request --keep-video."
                        )
            data = youtube.extract_frame_ffmpeg(source, timestamp, image_format)
            path = f"assets/moments/at-{youtube.frame_filename(timestamp)}.{image_format}"
            files[path] = data
            metadata.assets = [asset for asset in metadata.assets if asset.local_path != path]
            metadata.assets.append(
                youtube.image_record(
                    path,
                    data,
                    role="moment_frame",
                    timestamp_seconds=timestamp,
                    extraction_method=method,
                    caption=context,
                )
            )
            result.frames.append(
                FrameRecord(
                    local_path=path,
                    timestamp_seconds=timestamp,
                    timestamp_display=youtube.format_timestamp(timestamp),
                    moment_url=youtube.moment_link(front.moment_link_template, timestamp),
                    image_format=image_format,
                    extraction_method=method,
                    transcript_context=context,
                )
            )
    if files:
        moments = ["## Saved Moments", ""]
        for asset in metadata.assets:
            if asset.role != "moment_frame" or asset.status != "saved" or asset.timestamp_seconds is None:
                continue
            display = youtube.format_timestamp(asset.timestamp_seconds)
            link = youtube.moment_link(front.moment_link_template, asset.timestamp_seconds)
            moments += [f"### [{display}]({link})", "", f"![{display}]({asset.local_path})", ""]
            if asset.caption:
                moments += [asset.caption, ""]
        # Keep the generated section bounded; do not consume subsequent user sections.
        section = "\n".join(moments)
        pattern = re.compile(r"^## Saved Moments[ \t]*\n.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
        body = (
            pattern.sub(lambda match: section + "\n", body)
            if pattern.search(body)
            else body.rstrip() + "\n\n" + section
        )
        front.content_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        metadata.content_hash = front.content_hash
        metadata.updated_at = now_iso()
        index = IndexCache(marker.library_id)
        paths = [
            store.markdown_path(item_id),
            f"items/{item_id}/metadata.json",
            *(f"items/{item_id}/{path}" for path in files),
        ]
        previous = {path: store.backend.read_bytes(path) if store.backend.exists(path) else None for path in paths}
        try:
            for path, data in files.items():
                store.backend.write_bytes_atomic(f"items/{item_id}/{path}", data)
            store.write_item_update(front, metadata, body)
            index.sync(store)
        except Exception:
            for path, data in previous.items():
                if data is None:
                    store.backend.delete(path)
                else:
                    store.backend.write_bytes_atomic(path, data)
            index.sync(store)
            raise
    return result
