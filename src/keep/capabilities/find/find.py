"""Read-only library synthesis with deterministic citation contract verification."""

import json
from pathlib import Path, PurePosixPath
import re

from keep.index.cache import IndexCache, read_slice
from keep.intelligence.interface import Intelligence
from keep.intelligence.tasks import StrictOutput, prepare, structured
from keep.media.youtube import moment_link
from keep.schemas import (
    DEFAULT_INTELLIGENCE_REASONING_EFFORT,
    AgentProvider,
    FindCitation,
    FindResult,
    KeepError,
    ReasoningEffort,
)
from keep.storage.backend import open_backend
from keep.storage.config import load_user_config
from keep.storage.library import LibraryStore


class CitationOutput(StrictOutput):
    item_id: str
    excerpt: str
    timestamp_links: list[str]
    keyframe_paths: list[str]


class FindOutput(StrictOutput):
    answer: str
    citations: list[CitationOutput]
    gaps: list[str]


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _verify(output: FindOutput, store: LibraryStore, allowed_ids: set[str]) -> list[FindCitation]:
    citations: list[FindCitation] = []
    problems: list[str] = []
    for entry in output.citations:
        if entry.item_id not in allowed_ids:
            problems.append(f"unverified item_id {entry.item_id}")
            continue
        front, metadata, body = store.read_item(entry.item_id)
        if not entry.excerpt.strip() or _normalize(entry.excerpt) not in _normalize(body):
            problems.append(f"unverified excerpt for {entry.item_id}")
        saved_paths = {
            asset.local_path
            for asset in metadata.assets
            if asset.status == "saved" and asset.role in ("chapter_keyframe", "moment_frame", "title_card")
        }
        for path in entry.keyframe_paths:
            parsed = PurePosixPath(path)
            if (
                path not in saved_paths
                or parsed.is_absolute()
                or ".." in parsed.parts
                or not store.backend.exists(f"items/{entry.item_id}/{path}")
            ):
                problems.append(
                    f"unverified keyframe_path {path} for {entry.item_id} "
                    f"(valid keyframe_paths: {sorted(saved_paths)}; do not cite inline article images or prefix with items/)"
                )
        for link in entry.timestamp_links:
            match = re.search(r"[?&]t=(\d+(?:\.\d+)?)s?$", link)
            timestamp = float(match[1]) if match else -1
            if (
                timestamp < 0
                or not front.moment_link_template
                or link != moment_link(front.moment_link_template, timestamp)
                or (front.duration_seconds is not None and timestamp > front.duration_seconds)
            ):
                problems.append(f"unverified timestamp link for {entry.item_id}")
        citations.append(
            FindCitation(
                item_id=front.id,
                title=front.title,
                source=front.source,
                markdown_path=store.markdown_path(front.id),
                excerpt=entry.excerpt,
                timestamp_links=entry.timestamp_links,
                keyframe_paths=entry.keyframe_paths,
            )
        )
    if problems:
        raise KeepError(
            "invalid-find-output",
            "; ".join(problems),
            "Use only the provided saved evidence and verified asset inventory.",
        )
    return citations


async def find_in_library(
    query: str,
    tag: str | None = None,
    author: str | None = None,
    site: str | None = None,
    source_type: str | None = None,
    since: str | None = None,
    until: str | None = None,
    library: str | Path | None = None,
    agent_provider: AgentProvider | None = None,
    model: str | None = None,
    reasoning_effort: ReasoningEffort | None = None,
    intelligence: Intelligence | None = None,
) -> FindResult:
    chosen, model = prepare(intelligence, agent_provider, model)
    store = LibraryStore(open_backend(library))
    index = IndexCache(store.require_sentinel().library_id)
    index.sync(store)
    config = load_user_config()
    item_limit = int(str(config.get("find_context_items", 20)))
    slice_chars = int(str(config.get("find_slice_chars", 8000)))
    if item_limit < 1 or slice_chars < 1 or not query.strip():
        raise KeepError(
            "find-options-invalid",
            "Find needs a query and positive context bounds.",
            "Pass a question; set find_context_items/find_slice_chars to positive counts.",
        )
    raw_words = re.findall(r"\w+", query)
    stop_words = {
        "a",
        "about",
        "all",
        "an",
        "and",
        "any",
        "are",
        "did",
        "do",
        "does",
        "find",
        "for",
        "from",
        "get",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "saved",
        "show",
        "that",
        "the",
        "to",
        "was",
        "we",
        "were",
        "what",
        "where",
        "which",
        "who",
        "with",
    }
    words = [word for word in raw_words if word.lower() not in stop_words] or raw_words
    fts = " OR ".join(f'"{word}"' for word in words) or None
    hits = index.search(
        store,
        query=fts,
        limit=item_limit,
        tag=tag,
        author=author,
        site=site,
        source_type=source_type,
        since=since,
        until=until,
    )
    summaries = index.search(
        store, limit=item_limit, tag=tag, author=author, site=site, source_type=source_type, since=since, until=until
    )
    ids = list(dict.fromkeys([hit.item_id for hit in hits.hits] + [hit.item_id for hit in summaries.hits]))[:item_limit]
    slices = [read_slice(store, item_id, limit=slice_chars).model_dump(mode="json") for item_id in ids]
    context = {
        "query": query,
        "search_local_index": hits.model_dump(mode="json"),
        "list_items_summary": summaries.model_dump(mode="json"),
        "get_item_slice": slices,
        "context_capped": summaries.total > len(ids),
    }
    prompt = (
        "Answer ONLY from this read-only local library context. No web search or training-memory facts. "
        "Always submit JSON with all three required top-level fields: answer (string), citations (list), and gaps (list). "
        "Each citation needs item_id, verbatim body excerpt, timestamp_links (list), and keyframe_paths (list). "
        "For keyframe_paths, ONLY include exact asset local_path values (never prefixed with items/<id>/) whose role is "
        "chapter_keyframe, moment_frame, or title_card; NEVER put inline article images in keyframe_paths, and use "
        "keyframe_paths=[] and timestamp_links=[] for non-video articles. "
        "The context is bounded: report uncovered topics and truncated coverage in gaps. "
        "If no saved evidence supports the query, return citations=[] and an explicit gap; do not invent an answer.\n"
        + json.dumps(context)
    )
    problem = ""
    for attempt in range(2):
        try:
            output = await structured(chosen, model, prompt + problem, FindOutput, reasoning_effort)
            citations = _verify(output, store, set(ids))
            gaps = output.gaps
            answer = output.answer
            if not citations:
                gaps = gaps or ["No supporting saved evidence was found for this query."]
                answer = "No supporting saved evidence was found."
            return FindResult(
                query=query,
                answer=answer,
                citations=citations,
                gaps=gaps,
                model=model,
                reasoning_effort=reasoning_effort or DEFAULT_INTELLIGENCE_REASONING_EFFORT,
            )
        except KeepError as error:
            if error.code not in ("invalid-find-output", "invalid-intelligence-output"):
                raise
            if attempt:
                raise KeepError(
                    "invalid-find-output",
                    str(error),
                    "The single contract-repair retry failed. Select another model or inspect the saved evidence.",
                ) from None
            problem = "\nOne contract repair is allowed. Correct these problems: " + str(error)
    raise AssertionError("Unreachable")
