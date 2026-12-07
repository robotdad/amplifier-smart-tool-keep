"""Repeatable retrieval baseline and optional live/simulated smart evaluations."""

import argparse
import asyncio
from collections.abc import AsyncIterator
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image

from keep import lib
from keep.intelligence.interface import Intelligence
from keep.intelligence.schemas import AgentEvent, AgentRequest, AgentResult, Steering
from keep.schemas import ItemFrontmatter, ItemMetadata
from keep.storage.backend import open_backend
from keep.storage.library import LibraryStore, now_iso

ROOT = Path(__file__).resolve().parent


class FixtureRun:
    """Scripted result used only for explicit offline harness qualification."""

    session_id: str | None = None

    def __init__(self, output: dict[str, Any]) -> None:
        self.output = output

    async def events(self) -> AsyncIterator[AgentEvent]:
        yield AgentEvent(kind="terminal")

    async def result(self) -> AgentResult:
        return AgentResult(output=self.output)

    async def cancel(self) -> None:
        pass

    async def steer(self, message: str) -> None:
        pass


class FixtureIntelligence:
    """A deterministic harness double, never a measure of model quality."""

    implementation = "offline-scripted-fixture-not-a-model"
    steering: Steering = "restart"
    vision = True

    def preflight(self) -> None:
        pass

    async def start(self, request: AgentRequest) -> FixtureRun:
        schema = request.output_schema or {}
        if "summary" in schema.get("properties", {}) and not request.images:
            return FixtureRun(
                {
                    "summary": "A soft key light creates gentle shadows. A white bounce card fills the unlit side.",
                    "tags": ["lighting"],
                    "cleaned_title": None,
                    "related_ids": [],
                }
            )
        if request.images:
            selected: list[dict[str, Any]] = []
            context = json.loads(request.initial_message[request.initial_message.index('{"intent"') :])
            if "green" in context["intent"]:
                for number, path in enumerate(request.images):
                    with Image.open(path) as image:
                        pixel = image.convert("RGB").getpixel((10, 10))
                    assert isinstance(pixel, tuple)
                    red, green, blue = pixel
                    if green > red * 2 and green > blue * 2:
                        selected.append(
                            {
                                "candidate_index": number,
                                "timestamp_seconds": context["candidates"][number]["timestamp_seconds"],
                                "caption": "A solid green color card.",
                                "refine_offset_seconds": 0.0,
                            }
                        )
                        break
            return FixtureRun(
                {
                    "selected": selected,
                    "summary": "Inspected color cards.",
                    "not_found_reason": None if selected else "No matching visual subject.",
                }
            )
        context = json.loads(request.initial_message[request.initial_message.index('{"query"') :])
        query = context["query"].casefold()
        term = next((term for term in ("bounce", "lens", "drainage") if term in query), None)
        citations: list[dict[str, Any]] = []
        if term:
            for item in context["get_item_slice"]:
                if term in item["content"].casefold():
                    citations.append(
                        {
                            "item_id": item["frontmatter"]["id"],
                            "excerpt": item["content"].strip(),
                            "timestamp_links": [],
                            "keyframe_paths": [],
                        }
                    )
                    break
        return FixtureRun(
            {
                "answer": "See saved evidence." if citations else "",
                "citations": citations,
                "gaps": [] if citations else ["The library has no evidence for this topic."],
            }
        )


def build_video(directory: Path, library: Path) -> str:
    """Generate actual unspoken color cards; no copyrighted or remote fixture data."""
    video = directory / "colors.mp4"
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
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    item_id = "2026-01-01-color-cards"
    now = now_iso()
    front = ItemFrontmatter(
        id=item_id,
        title="Unspoken color cards",
        source="https://example.test/color-cards",
        source_type="video",
        collected=now,
        content_hash="fixture",
        duration_seconds=6,
        media_file="assets/media/video.mp4",
        moment_link_template="https://example.test/color-cards?v=fixture&t={seconds}",
    )
    meta = ItemMetadata(
        id=item_id,
        canonical_url=front.source,
        original_url=front.source,
        transport="local",
        content_hash="fixture",
        collected_at=now,
        updated_at=now,
    )
    LibraryStore(open_backend(library)).save_item(
        front, meta, "A silent color-card reference.", {"assets/media/video.mp4": video.read_bytes()}
    )
    return item_id


async def evaluate(
    smart: bool = False, intelligence: Intelligence | None = None, model: str | None = None
) -> dict[str, Any]:
    qrels = json.loads((ROOT / "qrels.json").read_text())
    cases: list[dict[str, Any]] = []
    with TemporaryDirectory(prefix="keep-eval-") as temporary:
        directory = Path(temporary)
        library = directory / "library"
        variables = {
            "KEEP_CACHE_DIR": str(directory / "cache"),
            "KEEP_STATE_DIR": str(directory / "state"),
            "KEEP_CONFIG_DIR": str(directory / "config"),
        }
        previous = {name: os.environ.get(name) for name in variables}
        os.environ.update(variables)
        try:
            lib.init_library(library)
            ids = {}
            for path in sorted((ROOT / "fixtures").glob("*.md")):
                saved = await lib.save_source(
                    from_file=path, library=library, source=f"https://example.test/{path.stem}"
                )
                ids[path.stem] = saved.item_id
            for case in qrels["retrieval"]:
                found = lib.search_library(case["query"], library=library)
                expected = {ids[name] for name in case["expected"]}
                actual = {hit.item_id for hit in found.hits}
                cases.append(
                    {
                        "capability": "search",
                        "query": case["query"],
                        "negative": case["negative"],
                        "passed": actual == expected,
                        "expected": sorted(expected),
                        "actual": sorted(actual),
                    }
                )
            if smart:
                item_id = ids[qrels["enrichment"]["fixture"]]
                store = LibraryStore(open_backend(library))
                before = store.read_item(item_id)
                enriched = await lib.enrich_item(item_id, library=library, model=model, intelligence=intelligence)
                after = store.read_item(item_id)
                sentences = len([part for part in re.split(r"(?<=[.!?])\s+", enriched.summary) if part.strip()])
                preferred = qrels["enrichment"]["preferred_tags"]
                cases.append(
                    {
                        "capability": "enrich",
                        "passed": qrels["enrichment"]["sentences_min"]
                        <= sentences
                        <= qrels["enrichment"]["sentences_max"]
                        and bool(set(preferred).intersection(enriched.tags))
                        and before[2] == after[2]
                        and before[1].assets == after[1].assets
                        and before[1].transport == after[1].transport,
                        "sentences": sentences,
                        "tags": enriched.tags,
                        "summary": enriched.summary,
                    }
                )
                for case in qrels["retrieval"]:
                    result = await lib.find_in_library(
                        case["question"], library=library, model=model, intelligence=intelligence
                    )
                    actual = {citation.item_id for citation in result.citations}
                    expected = {ids[name] for name in case["expected"]}
                    cases.append(
                        {
                            "capability": "find",
                            "query": case["question"],
                            "negative": case["negative"],
                            "passed": actual == expected and (not case["negative"] or bool(result.gaps)),
                            "expected": sorted(expected),
                            "actual": sorted(actual),
                            "gaps": result.gaps,
                        }
                    )
                video_id = build_video(directory, library)
                for case in qrels["visual"]:
                    result = await lib.find_visual_frames(
                        video_id, case["intent"], library=library, model=model, max_frames=1, intelligence=intelligence
                    )
                    matched = False
                    for frame in result.frames:
                        path = library / "items" / video_id / frame.local_path
                        with Image.open(path) as image:
                            pixel = image.convert("RGB").getpixel((10, 10))
                        assert isinstance(pixel, tuple)
                        red, green, blue = pixel
                        matched = green > red * 2 and green > blue * 2
                    passed = (not result.frames and bool(result.not_found_reason)) if case["negative"] else matched
                    cases.append(
                        {
                            "capability": "find-frames",
                            "intent": case["intent"],
                            "passed": passed,
                            "negative": case["negative"],
                            "inspected_candidates": result.inspected_candidates,
                            "not_found_reason": result.not_found_reason,
                        }
                    )
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    return {
        "mode": "offline-scripted-harness"
        if intelligence is not None
        else "live-smart"
        if smart
        else "deterministic-baseline",
        "model": model,
        "passed": sum(case["passed"] for case in cases),
        "total": len(cases),
        "cases": cases,
        "human_review_required": [
            "Summary usefulness and tag quality",
            "Visual/aesthetic relevance beyond synthetic color checks",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--smart", action="store_true", help="Make real configured provider calls; ffmpeg required.")
    group.add_argument(
        "--offline-fixture", action="store_true", help="Scripted Intelligence wiring checks, not model quality."
    )
    parser.add_argument("--model", help="Exact provider/model from provider discovery for live calls.")
    args = parser.parse_args()
    report = asyncio.run(
        evaluate(
            args.smart or args.offline_fixture, FixtureIntelligence() if args.offline_fixture else None, args.model
        )
    )
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
