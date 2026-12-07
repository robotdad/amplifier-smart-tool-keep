"""Pixel-verified visual discovery over saved video references."""

import asyncio
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from pydantic import Field

from keep.index.cache import IndexCache
from keep.intelligence.interface import Intelligence, select_intelligence
from keep.intelligence.tasks import StrictOutput, structured
from keep.media import youtube
from keep.schemas import (
    DEFAULT_INTELLIGENCE_MODELS,
    DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    INTELLIGENCE_MODELS,
    AgentProvider,
    FindFramesResult,
    FrameRecord,
    ImageFormat,
    KeepError,
    ReasoningEffort,
)
from keep.storage.backend import open_backend
from keep.storage.config import load_user_config
from keep.storage.library import LibraryStore, now_iso


class SelectedFrame(StrictOutput):
    candidate_index: int = Field(ge=0)
    timestamp_seconds: float = Field(ge=0)
    caption: str = Field(min_length=1)
    refine_offset_seconds: float = 0.0


class VisualOutput(StrictOutput):
    selected: list[SelectedFrame]
    summary: str
    not_found_reason: str | None = None


def _require_vision(chosen: Intelligence, model: str) -> None:
    listed = next((entry for entry in INTELLIGENCE_MODELS if entry.id == model), None)
    probe = getattr(chosen, "supports_vision", None)
    supported = probe(model) if callable(probe) else getattr(chosen, "vision", None)
    if supported is False or (listed is not None and not listed.vision) or (listed is None and supported is not True):
        raise KeepError(
            "vision-model-required",
            f"Image support is not verified for {model}.",
            "Select a vision=True model from keep list-intelligence-models, or supply intelligence with supports_vision(model)=True.",
        )


async def _extract(source: str | Path, timestamp: float, image_format: ImageFormat) -> bytes:
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        str(timestamp),
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        data, _ = await process.communicate()
    except BaseException:
        if process.returncode is None:
            process.terminate()
        await asyncio.shield(process.wait())
        raise
    if process.returncode or not data:
        raise KeepError(
            "frame-extraction-failed",
            f"ffmpeg could not extract candidate at {timestamp}.",
            "Check the saved duration/media or request a local video copy.",
        )
    return youtube.encode_image(data, image_format)


async def find_visual_frames(
    item_id: str,
    intent: str,
    image_format: ImageFormat = "jpg",
    max_frames: int | None = None,
    cookies_file: str | Path | None = None,
    library: str | Path | None = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    intelligence: Intelligence | None = None,
) -> FindFramesResult:
    if shutil.which("ffmpeg") is None:
        raise KeepError("missing-ffmpeg", "ffmpeg is not on PATH.", "Install ffmpeg before running keep find-frames.")
    chosen, model = select_intelligence(intelligence, agent_provider, model, DEFAULT_INTELLIGENCE_MODELS)
    _require_vision(chosen, model)
    chosen.preflight()
    if not intent.strip() or image_format not in ("jpg", "png") or (max_frames is not None and max_frames < 1):
        raise KeepError(
            "find-frames-options-invalid",
            "Invalid intent, format or frame limit.",
            "Supply visual intent, jpg/png, and a positive max-frames.",
        )
    store = LibraryStore(open_backend(library))
    marker = store.require_sentinel()
    front, metadata, body = store.read_item(item_id)
    if front.source_type != "video":
        raise KeepError("video-item-required", "Visual frames require a saved video.", "Select a video with keep list.")
    duration = front.duration_seconds
    vtt = store.backend.read_bytes(f"items/{item_id}/{front.captions_vtt}").decode() if front.captions_vtt else ""
    cues = youtube.parse_vtt_cues(vtt)
    words = set(re.findall(r"\w+", intent.casefold()))
    times = [cue.start_seconds for cue in cues if words.intersection(re.findall(r"\w+", cue.text.casefold()))]
    times.extend(
        chapter.start_time
        for chapter in metadata.chapters
        if words.intersection(re.findall(r"\w+", chapter.title.casefold()))
    )
    coarse_count = int(str(load_user_config().get("visual_coarse_candidates", 9)))
    if coarse_count < 2:
        raise KeepError(
            "visual-sampling-invalid",
            "Coarse sampling needs at least two candidates.",
            "Set visual_coarse_candidates >= 2 in per-user config.",
        )
    result = FindFramesResult(
        item_id=item_id,
        intent=intent,
        model=model,
        reasoning_effort=reasoning_effort or DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    )
    with TemporaryDirectory(prefix="keep-visual-") as directory:
        root = Path(directory)
        method = "stream_seek"
        if front.media_file:
            media_path = f"items/{item_id}/{front.media_file}"
            source = store.backend.resolve_local_path(media_path)
            if source is None:
                source = root / Path(front.media_file).name
                source.write_bytes(store.backend.read_bytes(media_path))
            method = "local_media"
        else:
            info = youtube.resolve_media(front.source, cookies_file)
            source = info.get("url")
            duration = duration or info.get("duration")
        if not source or duration is None or not math.isfinite(duration) or duration <= 0:
            raise KeepError(
                "video-duration-required",
                "A seekable source and positive duration are required.",
                "Refresh the video metadata or save a local media copy.",
            )
        # Stay inside the last decodable frame rather than seeking exactly past EOF.
        end = max(0, duration - 0.1)
        times.extend(end * number / (coarse_count - 1) for number in range(coarse_count))
        times = sorted({round(min(end, max(0, timestamp)), 3) for timestamp in times})
        images: list[Path] = []
        for number, timestamp in enumerate(times):
            path = root / f"candidate-{number}.{image_format}"
            path.write_bytes(await _extract(source, timestamp, image_format))
            images.append(path)
        result.inspected_candidates = len(images)
        evidence = {
            "intent": intent,
            "candidates": [
                {"candidate_index": number, "timestamp_seconds": timestamp} for number, timestamp in enumerate(times)
            ],
            "description": body[:8000],
            "chapters": [chapter.model_dump() for chapter in metadata.chapters],
        }
        output = await structured(
            chosen,
            model,
            "Inspect the actual attached candidate images in index order. Select ONLY frames visibly matching intent, "
            "not merely mentioned in text. Ground each caption in pixels. Return selected=[] and not_found_reason "
            "if nothing matches. Optional refine_offset_seconds must stay within 2 seconds.\n" + json.dumps(evidence),
            VisualOutput,
            reasoning_effort,
            images,
        )
        selected = output.selected
        verified: list[tuple[SelectedFrame, Path, float]] = []
        used: set[int] = set()
        for selection in selected:
            number = selection.candidate_index
            if (
                number >= len(images)
                or number in used
                or abs(selection.timestamp_seconds - times[number]) > 0.05
                or not math.isfinite(selection.refine_offset_seconds)
                or abs(selection.refine_offset_seconds) > 2
            ):
                raise KeepError(
                    "invalid-find-frames-output",
                    "The model selected an unverified candidate/timestamp.",
                    "Select only the supplied candidate indices, exact timestamps and small refinement offsets.",
                )
            used.add(number)
            timestamp = min(end, max(0, times[number] + selection.refine_offset_seconds))
            path = images[number]
            if selection.refine_offset_seconds:
                path = root / f"refined-{number}.{image_format}"
                path.write_bytes(await _extract(source, timestamp, image_format))
                refined = await structured(
                    chosen,
                    model,
                    "Inspect this refined image. Select candidate_index=0 ONLY if it visibly matches the intent. "
                    "Use the exact timestamp and no further refinement. Otherwise return selected=[].\n"
                    + json.dumps({"intent": intent, "timestamp_seconds": timestamp}),
                    VisualOutput,
                    reasoning_effort,
                    [path],
                )
                result.inspected_candidates += 1
                if not refined.selected:
                    continue
                selection = refined.selected[0]
                if (
                    len(refined.selected) != 1
                    or selection.candidate_index != 0
                    or abs(selection.timestamp_seconds - timestamp) > 0.05
                    or selection.refine_offset_seconds
                ):
                    raise KeepError(
                        "invalid-find-frames-output",
                        "The refined frame was not verified at its actual timestamp.",
                        "Retry without a refinement.",
                    )
            verified.append((selection, path, timestamp))
        result.summary = output.summary
        if not verified:
            result.not_found_reason = (
                output.not_found_reason or "No matching frame was verified among the inspected candidates."
            )
            return result
        if max_frames is not None:
            verified = verified[:max_frames]
        front, metadata, body = store.read_item(item_id)
        files: dict[str, bytes] = {}
        additions: list[str] = []
        for selection, path, timestamp in verified:
            data = path.read_bytes()
            asset_path = f"assets/moments/visual-{youtube.frame_filename(timestamp)}-{hashlib.sha256(data).hexdigest()[:12]}.{image_format}"
            files[asset_path] = data
            metadata.assets = [asset for asset in metadata.assets if asset.local_path != asset_path]
            metadata.assets.append(
                youtube.image_record(
                    asset_path,
                    data,
                    role="moment_frame",
                    timestamp_seconds=timestamp,
                    extraction_method=method,
                    caption=selection.caption,
                )
            )
            display = youtube.format_timestamp(timestamp)
            link = youtube.moment_link(front.moment_link_template, timestamp)
            additions.extend([f"### [{display}]({link})", "", f"![{display}]({asset_path})", "", selection.caption, ""])
            result.frames.append(
                FrameRecord(
                    local_path=asset_path,
                    timestamp_seconds=timestamp,
                    timestamp_display=display,
                    moment_url=link,
                    image_format=image_format,
                    extraction_method=method,
                    caption=selection.caption,
                )
            )
        section = re.search(r"^## Saved Moments[ \t]*\n.*?(?=^## |\Z)", body, re.MULTILINE | re.DOTALL)
        if section:
            body = body[: section.end()].rstrip() + "\n\n" + "\n".join(additions) + "\n" + body[section.end() :]
        else:
            body = body.rstrip() + "\n\n## Saved Moments\n\n" + "\n".join(additions)
        front.content_hash = hashlib.sha256(body.encode()).hexdigest()
        metadata.content_hash = front.content_hash
        metadata.updated_at = now_iso()
        paths = [
            store.markdown_path(item_id),
            f"items/{item_id}/metadata.json",
            *(f"items/{item_id}/{path}" for path in files),
        ]
        previous = {path: store.backend.read_bytes(path) if store.backend.exists(path) else None for path in paths}
        index = IndexCache(marker.library_id)
        try:
            for asset_path, data in files.items():
                store.backend.write_bytes_atomic(f"items/{item_id}/{asset_path}", data)
            store.write_item_update(front, metadata, body)
            index.sync(store)
        except Exception:
            for path_string, old_data in previous.items():
                if old_data is None:
                    store.backend.delete(path_string)
                else:
                    store.backend.write_bytes_atomic(path_string, old_data)
            index.sync(store)
            raise
    return result
