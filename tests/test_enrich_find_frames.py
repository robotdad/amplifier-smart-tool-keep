"""Grounded enrichment/retrieval and real multicolor-video visual verification."""

import asyncio
import json
from pathlib import Path
import subprocess
from typing import Any

from fake_intelligence import FakeIntelligence, FakeRun
from PIL import Image
import pytest
from typer.testing import CliRunner

from keep import lib
from keep.cli import app
from keep.intelligence import interface
from keep.intelligence.schemas import AgentRequest, AgentResult
from keep.media import youtube
from keep.schemas import AssetRecord, ChapterInfo, ItemFrontmatter, ItemMetadata, KeepError
from keep.storage.backend import LocalStorageBackend, open_backend
from keep.storage.config import save_user_config
from keep.storage.library import LibraryStore, now_iso

pytestmark = pytest.mark.usefixtures("hermetic")
SUMMARY = "The source uses a soft key light. A bounce card fills the shadows."


async def save_notes() -> tuple[str, str]:
    lib.init_library()
    first = await lib.save_source(
        capture="# Lighting\n\nA soft key light and a bounce card fill the shadows.",
        source="https://example.test/lighting",
    )
    second = await lib.save_source(
        capture="# Optics\n\nA lens focuses incoming light.", source="https://example.test/optics"
    )
    return first.item_id, second.item_id


def enrichment(related: list[str] | None = None) -> dict[str, Any]:
    return {"summary": SUMMARY, "tags": ["lighting"], "related_ids": related or [], "cleaned_title": None}


def citation(item_id: str, excerpt: str = "A soft key light", paths: list[str] | None = None) -> dict[str, Any]:
    return {
        "answer": "The saved source uses a soft key light.",
        "citations": [
            {
                "item_id": item_id,
                "excerpt": excerpt,
                "timestamp_links": [],
                "keyframe_paths": paths or [],
            }
        ],
        "gaps": [],
    }


async def test_enrich_vocabulary_verified_links_history_and_preservation() -> None:
    item_id, other_id = await save_notes()
    store = LibraryStore(open_backend())
    front, metadata, body = store.read_item(other_id)
    front.tags = ["lighting"]
    store.write_item_update(front, metadata, body)
    front, metadata, body = store.read_item(item_id)
    metadata.extra = {"original": "keep untouched"}
    metadata.assets = [AssetRecord(local_path="assets/source.txt", role="attachment")]
    store.backend.write_bytes_atomic(f"items/{item_id}/assets/source.txt", b"original bytes")
    store.write_item_update(front, metadata, body)
    before = metadata.model_copy(deep=True)
    intelligence = FakeIntelligence(enrichment([item_id, other_id, "invented", other_id]))
    result = await lib.enrich_item(item_id, intelligence=intelligence)
    saved_front, saved_meta, saved_body = store.read_item(item_id)
    assert result.related == [f"[[{other_id}]]"]
    assert saved_front.tags == ["lighting"]
    assert saved_front.summary == SUMMARY
    assert saved_body == body
    assert saved_meta.extra == before.extra
    assert saved_meta.assets == before.assets
    assert saved_meta.history == before.history
    assert saved_meta.transport == before.transport
    assert saved_meta.collected_at == before.collected_at
    history_before = saved_meta.enrichment_history[0]["before"]
    history_after = saved_meta.enrichment_history[0]["after"]
    assert isinstance(history_before, dict)
    assert isinstance(history_after, dict)
    assert history_before["summary"] is None
    assert history_after["summary"] == SUMMARY
    assert store.backend.read_bytes(f"items/{item_id}/assets/source.txt") == b"original bytes"
    assert '"vocabulary": {"lighting": 1}' in intelligence.requests[0].initial_message
    assert lib.search_library("bounce", tag="lighting").total == 1
    assert intelligence.requests[0].reasoning_effort == "low"


async def test_enrich_bounded_body_and_cleaned_title() -> None:
    item_id, _ = await save_notes()
    store = LibraryStore(open_backend())
    front, meta, body = store.read_item(item_id)
    front.title = "Untitled"
    store.write_item_update(front, meta, body)
    save_user_config({"enrich_body_chars": 10})
    intelligence = FakeIntelligence({**enrichment(), "cleaned_title": "Lighting reference"})
    result = await lib.enrich_item(item_id, intelligence=intelligence)
    assert result.title_updated
    assert store.read_item(item_id)[0].title == "Lighting reference"
    assert '"body_truncated": true' in intelligence.requests[0].initial_message


async def test_enrich_batch_unenriched_limit_and_invalid_tag() -> None:
    item_id, _ = await save_notes()
    await lib.enrich_item(item_id, intelligence=FakeIntelligence(enrichment()))
    result = await lib.enrich_items(unenriched=True, limit=1, intelligence=FakeIntelligence(enrichment()))
    assert len(result.enriched) == 1
    assert result.skipped == 1
    with pytest.raises(KeepError, match="tag slugs"):
        await lib.enrich_item(item_id, intelligence=FakeIntelligence({**enrichment(), "tags": ["NOT A SLUG"]}))


async def test_enrich_rolls_back_paired_files_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    item_id, _ = await save_notes()
    store = LibraryStore(open_backend())
    paths = [store.markdown_path(item_id), f"items/{item_id}/metadata.json"]
    previous = {path: store.backend.read_bytes(path) for path in paths}
    original = LocalStorageBackend.write_bytes_atomic
    failed = False

    def fail_once(self: LocalStorageBackend, path: str, data: bytes) -> None:
        nonlocal failed
        if path == paths[0] and not failed:
            failed = True
            raise KeepError("fixture-write", "Synthetic write failure.", "Retry.")
        original(self, path, data)

    monkeypatch.setattr(LocalStorageBackend, "write_bytes_atomic", fail_once)
    with pytest.raises(KeepError, match="Synthetic"):
        await lib.enrich_item(item_id, intelligence=FakeIntelligence(enrichment()))
    assert {path: store.backend.read_bytes(path) for path in paths} == previous


async def test_save_enrich_injected_and_missing_provider_preserve_saved_result(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lib.init_library()
    configured = await lib.save_source(
        capture="# Soft key\n\nA soft key light.", enrich=True, intelligence=FakeIntelligence(enrichment())
    )
    assert configured.status == "saved"
    assert configured.enriched
    assert configured.enrichment_skipped_reason is None
    monkeypatch.setattr(interface, "installed", lambda provider: False)
    unconfigured = await lib.save_source(capture="# Hard light\n\nA hard light.", enrich=True)
    assert unconfigured.status == "saved"
    assert not unconfigured.enriched
    assert unconfigured.enrichment_skipped_reason
    assert lib.get_item(unconfigured.item_id).content
    diagnostic = capsys.readouterr().err
    assert "OPENAI_API_KEY" in diagnostic
    assert f"keep enrich {unconfigured.item_id}" in diagnostic
    with pytest.raises(KeepError, match="none is installed"):
        await lib.enrich_item(unconfigured.item_id)


def test_cli_save_enrich_configured_and_unconfigured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib.init_library()
    capture_path = tmp_path / "note.md"
    capture_path.write_text("# Lighting\n\nA soft key light.")
    intelligence = FakeIntelligence(enrichment())
    monkeypatch.setattr(interface, "resolve_agent_provider", lambda provider: "amplifier-agent")
    monkeypatch.setattr(interface, "resolve_intelligence", lambda provider, model: intelligence)
    result = CliRunner().invoke(app, ["save", str(capture_path), "--enrich", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["enriched"] is True
    monkeypatch.setattr(interface, "resolve_intelligence", lambda provider, model: missing())

    def missing() -> Any:
        raise KeepError("no-provider", "No provider.", "Set OPENAI_API_KEY.")

    result = CliRunner().invoke(app, ["save", str(capture_path), "--enrich", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["enriched"] is False
    assert "keep enrich" in result.stderr


async def test_find_repairs_hallucinated_id_exactly_once_and_returns_authoritative_fields() -> None:
    item_id, _ = await save_notes()
    intelligence = FakeIntelligence(citation("invented-item"), citation(item_id))
    result = await lib.find_in_library("lighting", intelligence=intelligence)
    assert len(intelligence.requests) == 2
    assert "invented-item" in intelligence.requests[1].initial_message
    verified = result.citations[0]
    assert verified.item_id == item_id
    assert verified.title == "Lighting"
    assert verified.markdown_path == f"items/{item_id}/{item_id}.md"
    assert verified.source == "https://example.test/lighting"
    assert not result.gaps


@pytest.mark.parametrize(
    "bad",
    [
        "not JSON",
        {
            "answer": "invented",
            "citations": [{"item_id": "missing", "excerpt": "", "timestamp_links": [], "keyframe_paths": []}],
            "gaps": [],
        },
    ],
)
async def test_find_malformed_or_hallucinated_twice_is_loud(bad: Any) -> None:
    await save_notes()
    intelligence = FakeIntelligence(bad, bad)
    with pytest.raises(KeepError) as failure:
        await lib.find_in_library("lighting", intelligence=intelligence)
    assert failure.value.code == "invalid-find-output"
    assert len(intelligence.requests) == 2


async def test_find_hallucinated_asset_and_quote_are_rejected() -> None:
    item_id, _ = await save_notes()
    for bad in (citation(item_id, paths=["assets/invented.png"]), citation(item_id, excerpt="This quote is invented.")):
        intelligence = FakeIntelligence(bad, bad)
        with pytest.raises(KeepError) as failure:
            await lib.find_in_library("lighting", intelligence=intelligence)
        assert failure.value.code == "invalid-find-output"
        assert len(intelligence.requests) == 2


async def test_find_negative_gap_drops_unsubstantiated_memory_answer() -> None:
    await save_notes()
    result = await lib.find_in_library(
        "orbital mechanics",
        intelligence=FakeIntelligence(
            {
                "answer": "An unsupported training-memory answer.",
                "citations": [],
                "gaps": ["There is nothing saved about orbital mechanics."],
            }
        ),
    )
    assert result.citations == []
    assert result.gaps
    assert "training-memory" not in result.answer


async def test_find_metadata_filters_scope_citations_and_local_context() -> None:
    item_id, other_id = await save_notes()
    intelligence = FakeIntelligence(citation(other_id, "A lens focuses incoming light."), citation(item_id))
    result = await lib.find_in_library("lighting", site="example.test", source_type="note", intelligence=intelligence)
    assert result.citations
    filtered = FakeIntelligence({"answer": "", "citations": [], "gaps": ["No saved evidence."]})
    result = await lib.find_in_library("lighting", source_type="video", intelligence=filtered)
    assert not result.citations
    assert '"get_item_slice": []' in filtered.requests[0].initial_message


@pytest.fixture
def multicolor_video(tmp_path: Path) -> Path:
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
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "mpeg4",
            "-q:v",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture
def saved_video(multicolor_video: Path) -> str:
    lib.init_library()
    store = LibraryStore(open_backend())
    item_id = "2026-12-01-color-video"
    now = now_iso()
    front = ItemFrontmatter(
        id=item_id,
        title="Color video",
        source="https://www.youtube.com/watch?v=fixture",
        source_type="video",
        collected=now,
        content_hash="fixture",
        duration_seconds=6,
        captions_vtt="source.vtt",
        media_file="assets/media/video.mp4",
        moment_link_template="https://www.youtube.com/watch?v=fixture&t={seconds}",
    )
    metadata = ItemMetadata(
        id=item_id,
        canonical_url=front.source,
        original_url=front.source,
        transport="yt-dlp",
        content_hash="fixture",
        collected_at=now,
        updated_at=now,
        chapters=[ChapterInfo(index=0, title="Green setup", start_time=2.2, end_time=4.0)],
        extra={"description": "A lighting reference with color cards."},
    )
    store.save_item(
        front,
        metadata,
        "A red setup. A green setup. A blue finish.\n\n## My Notes\n\nKeep this note.",
        {
            "source.vtt": b"WEBVTT\n\n00:00:02.200 --> 00:00:04.000\nGreen setup.\n",
            "assets/media/video.mp4": multicolor_video.read_bytes(),
        },
    )
    return item_id


def pixel_selector(request: AgentRequest) -> dict[str, Any]:
    selected = []
    for number, path in enumerate(request.images):
        assert path.is_file()
        assert path.read_bytes()
        with Image.open(path) as image:
            pixel = image.convert("RGB").getpixel((10, 10))
            assert isinstance(pixel, tuple)
            red, green, blue = pixel
        if green > red * 2 and green > blue * 2:
            context = json.loads(request.initial_message[request.initial_message.index('{"intent"') :])
            timestamp = context["candidates"][number]["timestamp_seconds"]
            selected.append(
                {
                    "candidate_index": number,
                    "timestamp_seconds": timestamp,
                    "caption": "A solid green color card fills the frame.",
                    "refine_offset_seconds": 0.0,
                }
            )
            break
    return {
        "selected": selected,
        "summary": "Inspected actual color cards.",
        "not_found_reason": None if selected else "No green card.",
    }


@pytest.mark.parametrize("image_format", ["jpg", "png"])
async def test_real_ffmpeg_pixel_inspection_saves_only_matching_frames(
    saved_video: str, image_format: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Saved local media must be reused offline")

    monkeypatch.setattr(youtube, "resolve_media", no_network)
    intelligence = FakeIntelligence(pixel_selector)
    result = await lib.find_visual_frames(
        saved_video, "green setup", image_format=image_format, max_frames=1, intelligence=intelligence
    )
    assert result.inspected_candidates >= 9
    assert len(result.frames) == 1
    frame = result.frames[0]
    assert 2 <= frame.timestamp_seconds < 4
    assert frame.local_path.endswith("." + image_format)
    store = LibraryStore(open_backend())
    assert store.backend.exists(f"items/{saved_video}/{frame.local_path}")
    front, metadata, body = store.read_item(saved_video)
    assert "## Saved Moments" in body
    assert "solid green color card" in body
    assert "Keep this note." in body
    assert "&t=" in body
    assert metadata.assets[-1].caption == frame.caption
    assert front.media_file == "assets/media/video.mp4"
    assert store.backend.exists(f"items/{saved_video}/source.vtt")
    assert lib.search_library("green", has_images=True).total == 1
    assert all(not image.exists() for image in intelligence.requests[0].images)
    find = await lib.find_in_library(
        "green setup",
        intelligence=FakeIntelligence(
            {
                "answer": "The saved video shows a green card.",
                "gaps": [],
                "citations": [
                    {
                        "item_id": saved_video,
                        "excerpt": "A green setup.",
                        "timestamp_links": [frame.moment_url],
                        "keyframe_paths": [frame.local_path],
                    }
                ],
            }
        ),
    )
    assert find.citations[0].keyframe_paths == [frame.local_path]


async def test_visual_no_match_saves_nothing(saved_video: str) -> None:
    store = LibraryStore(open_backend())
    before = store.read_item(saved_video)
    intelligence = FakeIntelligence(
        {"selected": [], "summary": "Only color cards were inspected.", "not_found_reason": "No node graph is visible."}
    )
    result = await lib.find_visual_frames(saved_video, "node graph", intelligence=intelligence)
    assert result.frames == []
    assert result.inspected_candidates >= 9
    assert result.not_found_reason
    assert store.read_item(saved_video) == before
    assert not store.backend.exists(f"items/{saved_video}/assets/moments")


async def test_visual_text_only_and_missing_ffmpeg_refuse_before_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    intelligence = FakeIntelligence()
    intelligence.vision = False
    with pytest.raises(KeepError) as failure:
        await lib.find_visual_frames("not-read", "graph", model="custom/text-only", intelligence=intelligence)
    assert failure.value.code == "vision-model-required"
    assert not intelligence.requests
    monkeypatch.setattr(lib.find_frames.shutil, "which", lambda command: None)
    with pytest.raises(KeepError) as failure:
        await lib.find_visual_frames("not-read", "graph", intelligence=intelligence)
    assert failure.value.code == "missing-ffmpeg"


async def test_visual_refinement_is_inspected_again(saved_video: str) -> None:
    def select_refine(request: AgentRequest) -> dict[str, Any]:
        output = pixel_selector(request)
        output["selected"][0]["refine_offset_seconds"] = 0.1
        return output

    def refined(request: AgentRequest) -> dict[str, Any]:
        context = json.loads(request.initial_message[request.initial_message.index('{"intent"') :])
        assert len(request.images) == 1
        with Image.open(request.images[0]) as image:
            pixel = image.convert("RGB").getpixel((10, 10))
            assert isinstance(pixel, tuple)
            red, green, blue = pixel
        assert green > red
        assert green > blue
        return {
            "selected": [
                {
                    "candidate_index": 0,
                    "timestamp_seconds": context["timestamp_seconds"],
                    "caption": "Verified refined green card.",
                    "refine_offset_seconds": 0.0,
                }
            ],
            "summary": "Refined",
            "not_found_reason": None,
        }

    intelligence = FakeIntelligence(select_refine, refined)
    result = await lib.find_visual_frames(saved_video, "green", intelligence=intelligence)
    assert len(intelligence.requests) == 2
    assert result.frames[0].caption == "Verified refined green card."


async def test_visual_invented_candidate_refused(saved_video: str) -> None:
    with pytest.raises(KeepError, match="unverified candidate"):
        await lib.find_visual_frames(
            saved_video,
            "graph",
            intelligence=FakeIntelligence(
                {
                    "selected": [
                        {
                            "candidate_index": 999,
                            "timestamp_seconds": 1.0,
                            "caption": "Invented",
                            "refine_offset_seconds": 0.0,
                        }
                    ],
                    "summary": "",
                    "not_found_reason": None,
                }
            ),
        )


async def test_interrupted_intelligence_run_is_cancelled() -> None:
    item_id, _ = await save_notes()
    started = asyncio.Event()
    run = FakeRun({})

    async def blocked() -> AgentResult:
        started.set()
        await asyncio.Event().wait()
        return AgentResult()

    run.result = blocked
    intelligence = FakeIntelligence()

    async def start(request: AgentRequest) -> FakeRun:
        return run

    intelligence.start = start
    task = asyncio.create_task(lib.enrich_item(item_id, intelligence=intelligence))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert run.cancelled


@pytest.mark.parametrize("verb", ["enrich", "fetch", "find", "find-frames"])
def test_dedicated_cli_without_provider_fails(verb: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(interface, "installed", lambda provider: False)
    arguments = {
        "enrich": ["missing"],
        "fetch": ["--site", "https://example.test"],
        "find": ["lighting"],
        "find-frames": ["missing", "--intent", "node graph"],
    }
    result = CliRunner().invoke(app, [verb, *arguments[verb], "--json"])
    assert result.exit_code == 1
    assert not result.stdout
    assert "agent provider" in result.stderr
